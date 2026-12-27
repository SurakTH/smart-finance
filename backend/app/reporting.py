"""Read-only, workspace-scoped finance reports. All amounts are integer satang."""
import calendar
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
from sqlalchemy import select, func, case
from fastapi import HTTPException
from .models import Entry, Account, Line, EntryRevision
from .ledger import account_balances, get_scoped

def active_entry(wid):
    # Reversal journals retain the original kind; their audit role excludes them
    # and superseded originals from business reports, never from account balances.
    return ~select(EntryRevision.id).where(EntryRevision.workspace_id==wid,
        (EntryRevision.original_id==Entry.id)|(EntryRevision.reversal_id==Entry.id)).correlate(Entry).exists()

KINDS = {'opening','income','expense','transfer','card_payment'}

def today():
    return datetime.now(ZoneInfo('Asia/Bangkok')).date()

def month_bounds(month):
    try:
        if len(month)!=7: raise ValueError()
        start=date.fromisoformat(month+'-01')
        if not 2<=start.year<=9998: raise ValueError()
        end=date(start.year,start.month,calendar.monthrange(start.year,start.month)[1])
        return start,end
    except (ValueError,TypeError): raise HTTPException(422,'เดือนต้องอยู่ในรูป YYYY-MM และเป็นเดือนที่ถูกต้อง')

def entry_details(db,wid,entries):
    values={e.id:{k:getattr(e,k) for k in ('id','kind','description','amount','occurred_on')}|{'accounts':[],'category':None} for e in entries}
    if values:
        rows=db.execute(select(Line,Account).join(Account,(Line.account_id==Account.id)&(Line.workspace_id==Account.workspace_id)).where(Line.workspace_id==wid,Line.entry_id.in_(values)))
        for line,account in rows:
            if account.kind in ('asset','liability'):
                values[line.entry_id]['accounts'].append({'id':account.id,'name':account.name,'direction':'in' if line.signed_amount>0 else 'out'})
            elif account.kind in ('income','expense'):
                values[line.entry_id]['category']={'id':account.id,'name':account.name}
    for row in values.values(): row['accounts'].sort(key=lambda a:(a['direction']!='out',a['name'],a['id']))
    return list(values.values())

def transaction_conditions(db,wid,start=None,end=None,kind=None,account_id=None,category_id=None,q='',account_ids=None,category_ids=None):
    if start and end and start>end: raise HTTPException(422,'วันเริ่มต้นต้องไม่เกินวันสิ้นสุด')
    if kind and kind not in KINDS: raise HTTPException(422,'ประเภทรายการไม่ถูกต้อง')
    conditions=[active_entry(wid),Entry.workspace_id==wid]
    if start: conditions.append(Entry.occurred_on>=start.isoformat())
    if end: conditions.append(Entry.occurred_on<=end.isoformat())
    if kind: conditions.append(Entry.kind==kind)
    if q.strip(): conditions.append(func.lower(Entry.description).contains(q.strip().lower(),autoescape=True))
    acc_filter = list(dict.fromkeys([*(account_ids or []), *([account_id] if account_id else [])]))
    cat_filter = list(dict.fromkeys([*(category_ids or []), *([category_id] if category_id else [])]))
    for ids,allowed in [(acc_filter,('asset','liability')),(cat_filter,('income','expense'))]:
        if ids:
            found = db.scalars(select(Account).where(Account.workspace_id==wid, Account.id.in_(ids))).all()
            if len(found) != len(ids): raise HTTPException(404,'ไม่พบข้อมูล')
            if any(account.kind not in allowed for account in found): raise HTTPException(422,'ชนิดตัวกรองบัญชีไม่ถูกต้อง')
            conditions.append(select(Line.id).where(Line.workspace_id==wid,Line.entry_id==Entry.id,Line.account_id.in_(ids)).correlate(Entry).exists())
    return conditions


def transaction_report(db,wid,start=None,end=None,kind=None,account_id=None,category_id=None,q='',page=1,page_size=30):
    conditions=transaction_conditions(db,wid,start,end,kind,account_id,category_id,q)
    count,income,expense=db.execute(select(func.count(Entry.id),func.coalesce(func.sum(case((Entry.kind=='income',Entry.amount),else_=0)),0),func.coalesce(func.sum(case((Entry.kind=='expense',Entry.amount),else_=0)),0)).where(*conditions)).one()
    rows=db.scalars(select(Entry).where(*conditions).order_by(Entry.occurred_on.desc(),Entry.created_at.desc(),Entry.id).offset((page-1)*page_size).limit(page_size)).all()
    return {'items':entry_details(db,wid,rows),'total':count,'income':int(income),'expense':int(expense),'page':page,'page_size':page_size,'start':start.isoformat() if start else None,'end':end.isoformat() if end else None}

def period_summary(db,wid,start,end,account_id=None,category_id=None,account_ids=None,category_ids=None):
    conditions=[active_entry(wid),Entry.workspace_id==wid,Entry.occurred_on>=start.isoformat(),Entry.occurred_on<=end.isoformat()]
    acc_filter = list(dict.fromkeys([*(account_ids or []), *([account_id] if account_id else [])]))
    cat_filter = list(dict.fromkeys([*(category_ids or []), *([category_id] if category_id else [])]))
    for ids in (acc_filter,cat_filter):
        if ids: conditions.append(select(Line.id).where(Line.workspace_id==wid,Line.entry_id==Entry.id,Line.account_id.in_(ids)).correlate(Entry).exists())
    total,income,expense=db.execute(select(func.count(Entry.id),func.coalesce(func.sum(case((Entry.kind=='income',Entry.amount),else_=0)),0),func.coalesce(func.sum(case((Entry.kind=='expense',Entry.amount),else_=0)),0)).where(*conditions)).one()
    daily=[{'day':d,'income':int(i or 0),'expense':int(e or 0)} for d,i,e in db.execute(select(Entry.occurred_on,func.sum(case((Entry.kind=='income',Entry.amount),else_=0)),func.sum(case((Entry.kind=='expense',Entry.amount),else_=0))).where(*conditions).group_by(Entry.occurred_on).order_by(Entry.occurred_on))]
    grouped=db.execute(select(Account.id,Account.name,func.sum(Entry.amount),func.count(Entry.id)).join(Line,(Line.account_id==Account.id)&(Line.workspace_id==Account.workspace_id)).join(Entry,(Entry.id==Line.entry_id)&(Entry.workspace_id==Line.workspace_id)).where(*conditions,Entry.kind=='expense',Account.kind=='expense').group_by(Account.id,Account.name).order_by(func.sum(Entry.amount).desc(),Account.name)).all()
    categories=[{'id':aid,'name':n,'amount':int(amount),'count':count} for aid,n,amount,count in grouped]
    wallet_rows=db.execute(select(Account.id,Account.name,func.sum(Entry.amount),func.count(Entry.id)).join(Line,(Line.account_id==Account.id)&(Line.workspace_id==Account.workspace_id)).join(Entry,(Entry.id==Line.entry_id)&(Entry.workspace_id==Line.workspace_id)).where(*conditions,Entry.kind=='expense',Account.kind.in_(('asset','liability'))).group_by(Account.id,Account.name).order_by(func.sum(Entry.amount).desc(),Account.name)).all()
    wallets=[{'id':aid,'name':n,'expense':int(amount),'count':count} for aid,n,amount,count in wallet_rows]
    return {'start':start.isoformat(),'end':end.isoformat(),'income':int(income),'expense':int(expense),'net':int(income-expense),'count':total,'daily':daily,'categories':categories,'spending_accounts':wallets}

def monthly_report(db,wid,month):
    start,end=month_bounds(month)
    current=period_summary(db,wid,start,end)
    previous_end=start-timedelta(days=1)
    previous=period_summary(db,wid,previous_end.replace(day=1),previous_end)
    balances=account_balances(db,wid)
    return dict(current,month=month,previous=previous,balances=balances,net_worth=sum(a['balance'] for a in balances if a['kind']=='asset')-sum(a['balance'] for a in balances if a['kind']=='liability'),recent=transaction_report(db,wid,start,end,page_size=5)['items'])

def insights_report(db, wid, start, end, account_id=None, category_id=None, account_ids=None, category_ids=None):
    """Bounded aggregate report; no pagination sample or model-generated figures."""
    days = (end-start).days+1
    if not 1 <= days <= 366 or start.toordinal() <= days:
        raise HTTPException(422, 'เลือกช่วงวันเรียงตามลำดับ ไม่เกิน 366 วัน และมีช่วงก่อนหน้าให้เทียบ')
    conditions = transaction_conditions(db,wid,start,end,account_id=account_id,category_id=category_id,account_ids=account_ids,category_ids=category_ids)
    current = period_summary(db,wid,start,end,account_id,category_id,account_ids=account_ids,category_ids=category_ids)
    previous_end = start-timedelta(days=1)
    previous = period_summary(db,wid,start-timedelta(days=days),previous_end,account_id,category_id,account_ids=account_ids,category_ids=category_ids)
    expense_count = db.scalar(select(func.count(Entry.id)).where(*conditions,Entry.kind=='expense'))
    largest = db.scalars(select(Entry).where(*conditions,Entry.kind=='expense').order_by(Entry.amount.desc(),Entry.occurred_on.desc(),Entry.id).limit(5)).all()
    weekdays = [{'weekday':i,'expense':0,'days':0} for i in range(7)]
    monthly = {}
    for i in range(days):
        day=start+timedelta(days=i)
        weekdays[day.weekday()]['days']+=1
        monthly.setdefault(day.strftime('%Y-%m'),{'month':day.strftime('%Y-%m'),'income':0,'expense':0})
    for row in current['daily']:
        day=date.fromisoformat(row['day'])
        weekdays[day.weekday()]['expense']+=row['expense']
        monthly[row['day'][:7]]['income']+=row['income']
        monthly[row['day'][:7]]['expense']+=row['expense']
    return dict(current,previous=previous,days=days,expense_count=expense_count,
        average_daily=round(current['expense']/days),
        average_transaction=round(current['expense']/expense_count) if expense_count else 0,
        active_days=sum(row['expense']>0 for row in current['daily']),
        weekdays=weekdays,monthly=list(monthly.values()),largest=entry_details(db,wid,largest))
