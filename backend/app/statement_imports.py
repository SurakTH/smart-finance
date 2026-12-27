"""Bounded CSV/XLSX/PDF ingestion. Preview never posts; explicit confirmation is atomic."""
import hashlib
import json
import re
from collections import Counter
from datetime import date
from decimal import Decimal, InvalidOperation
from uuid import uuid4
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import case, delete, func, select
from sqlalchemy.orm import Session
from .db import get_db
from .ledger import get_scoped, post
from .models import Account, Entry, Line, Membership, StatementImport, StatementRow, Workspace, now
from .schemas import TransactionInput
from .security import workspace_member
from .reporting import active_entry
from .statement_parsers import ALIASES, MAX_CSV_BYTES, MAX_ROWS, parse_upload

router=APIRouter(prefix='/workspaces/{wid}/imports')
MAX_BYTES=MAX_CSV_BYTES
MAX_PENDING_IMPORTS = 20
KINDS={'expense':'expense','รายจ่าย':'expense','debit':'expense','withdrawal':'expense','income':'income','รายรับ':'income','credit':'income','deposit':'income'}


def fail(detail):raise HTTPException(422,detail)


async def read(file,encoding,sheet='',header_row=None,pdf_password=''):
    parsed=await parse_upload(file,encoding=encoding,sheet=sheet,header_row=header_row,pdf_password=pdf_password)
    return parsed


def suggested(headers):
    normalized={h.casefold():h for h in headers}
    return {key:next((normalized[a] for a in aliases if a in normalized),'') for key,aliases in ALIASES.items()}


_MONTH_NAMES: dict[str, int] = {
    'ม.ค.': 1, 'มค': 1, 'มกราคม': 1, 'jan': 1, 'january': 1,
    'ก.พ.': 2, 'กพ': 2, 'กุมภาพันธ์': 2, 'feb': 2, 'february': 2,
    'มี.ค.': 3, 'มีค': 3, 'มีนาคม': 3, 'mar': 3, 'march': 3,
    'เม.ย.': 4, 'เมย': 4, 'เมษายน': 4, 'apr': 4, 'april': 4,
    'พ.ค.': 5, 'พค': 5, 'พฤษภาคม': 5, 'may': 5,
    'มิ.ย.': 6, 'มิย': 6, 'มิถุนายน': 6, 'jun': 6, 'june': 6,
    'ก.ค.': 7, 'กค': 7, 'กรกฎาคม': 7, 'jul': 7, 'july': 7,
    'ส.ค.': 8, 'สค': 8, 'สิงหาคม': 8, 'aug': 8, 'august': 8,
    'ก.ย.': 9, 'กย': 9, 'กันยายน': 9, 'sep': 9, 'sept': 9, 'september': 9,
    'ต.ค.': 10, 'ตค': 10, 'ตุลาคม': 10, 'oct': 10, 'october': 10,
    'พ.ย.': 11, 'พย': 11, 'พฤศจิกายน': 11, 'nov': 11, 'november': 11,
    'ธ.ค.': 12, 'ธค': 12, 'ธันวาคม': 12, 'dec': 12, 'december': 12,
}


def amount(value):
    raw = value.strip()
    negative = False
    if raw.startswith('(') and raw.endswith(')'):
        negative = True
        raw = raw[1:-1].strip()
    raw = raw.replace('\u2212', '-').replace('\u2013', '-').replace('\u2014', '-')
    raw = re.sub(r'^(?:thb|บาท)\s*', '', raw, flags=re.IGNORECASE).strip()
    raw = re.sub(r'\s*(?:thb|บาท)$', '', raw, flags=re.IGNORECASE).strip()
    raw = raw.replace(',','').replace('฿','').strip()
    if not raw or raw=='-':return None
    if not re.fullmatch(r'[+-]?\d+(?:\.\d{1,2})?',raw):raise ValueError('จำนวนเงินต้องเป็นบาทและมีทศนิยมไม่เกิน 2 ตำแหน่ง')
    try:result=Decimal(raw)*100
    except InvalidOperation:raise ValueError('จำนวนเงินไม่ถูกต้อง') from None
    n=int(result)
    if negative and n > 0:
        n = -n
    if abs(n)>100_000_000_000:raise ValueError('จำนวนเงินเกินขอบเขต')
    return n


def day(value,mode):
    value=value.strip()
    value=re.sub(r'T\d{1,2}:\d{2}(?::\d{2})?(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?$','',value,flags=re.IGNORECASE).strip()
    value=re.sub(r'\s+\d{1,2}:\d{2}(?::\d{2})?(?:\s*(?:AM|PM|น\.))?$','',value,flags=re.IGNORECASE).strip()
    if re.fullmatch(r'\d{4}[-/]\d{2}[-/]\d{2}',value):
        y,m,d=map(int,re.split(r'[-/]',value))
    elif re.fullmatch(r'\d{1,2}/\d{1,2}/\d{2,4}',value):
        d,m,y=map(int,value.split('/'))
        if 0<=y<=99:
            y=(2500+y) if y>=40 else (2000+y)
    elif (named:=re.fullmatch(r'(\d{1,2})[\s\-/]*([^\d\s\-/]+)[\s\-/]*(\d{2,4})',value)):
        d_raw,m_raw,y_raw=named.groups()
        month=_MONTH_NAMES.get(m_raw.strip().casefold())
        if not month:
            raise ValueError('ไม่รู้จักชื่อเดือน')
        d,m,y=int(d_raw),month,int(y_raw)
        if 0<=y<=99:
            y=(2500+y) if y>=40 else (2000+y)
    elif mode=='iso':
        parts=re.split(r'[-/]',value);y,m,d=map(int,parts)
    else:
        d,m,y=map(int,re.split(r'[/\-.]',value))
        if 0<=y<=99:
            y=(2500+y) if y>=40 else (2000+y)
    if y>=2400:y-=543
    if not 1900<=y<=2200:raise ValueError('ปีต้องเป็น 4 หลัก (ค.ศ. หรือ พ.ศ.)')
    return date(y,m,d).isoformat()


def normalized(rows,mapping,date_format,categories,header_row=1):
    out=[];occurrences=Counter()
    for index,row in enumerate(rows):
        item={'index':index,'line':header_row+1+index,'description':'','error':None,'category_id':None}
        try:
            get=lambda key:row.get(mapping.get(key,''),'').strip()
            item['description']=get('description')
            item['occurred_on']=occurred=day(get('date'),date_format)
            if not item['description'] or len(item['description'])>300:raise ValueError('รายละเอียดต้องมี 1–300 ตัวอักษร')
            if mapping.get('debit') or mapping.get('credit'):
                debit=amount(get('debit')) or 0;credit=amount(get('credit')) or 0
                if debit<0 or credit<0 or bool(debit)==bool(credit):raise ValueError('ต้องมีเงินเข้าหรือเงินออกเพียงด้านเดียวและมากกว่า 0')
                kind='expense' if debit else 'income';value=debit or credit
            else:
                value=amount(get('amount'))
                if not value:raise ValueError('จำนวนเงินต้องไม่เป็นศูนย์หรือว่าง')
                supplied=get('kind').casefold()
                if supplied and supplied not in KINDS:raise ValueError('รองรับเฉพาะรายรับ/รายจ่าย โอนเงินและจ่ายบัตรให้ตรวจแยก')
                kind=KINDS.get(supplied,'expense' if value<0 else 'income')
                value=abs(value)
            signature=json.dumps([occurred,kind,value,item['description']],ensure_ascii=False)
            occurrences[signature]+=1
            reference=get('reference')
            if len(reference)>200:raise ValueError('รหัสอ้างอิงยาวเกินไป')
            fingerprint=hashlib.sha256(('reference:'+reference if reference else f'{signature}:{occurrences[signature]}').encode()).hexdigest()
            matches=[c for c in categories if c.name==get('category') and c.kind==kind]
            item.update(kind=kind,amount=value,digest=fingerprint,category_id=matches[0].id if len(matches)==1 else None)
        except (ValueError,TypeError):
            item['error']='ตรวจวันที่ จำนวนเงิน รายละเอียด และประเภทของแถวนี้ (รองรับรายรับ/รายจ่ายเท่านั้น)'
        balance_column = mapping.get('balance')
        if balance_column and item.get('occurred_on'):
            try:
                item['balance'] = amount(row[balance_column])
            except ValueError:
                item['balance_error'] = 'อ่านยอดคงเหลือไม่ได้'
        out.append(item)
    return out


def duplicate(db,wid,account_id,item):
    if item.get('error'):return 'invalid'
    if db.scalar(select(StatementRow.id).where(StatementRow.workspace_id==wid,StatementRow.account_id==account_id,StatementRow.digest==item['digest']).limit(1)):return 'imported'
    match=db.scalar(select(Entry.id).join(Line,(Line.entry_id==Entry.id)&(Line.workspace_id==Entry.workspace_id)).where(Entry.workspace_id==wid,active_entry(wid),Line.account_id==account_id,Entry.occurred_on==item['occurred_on'],Entry.amount==item['amount'],Entry.kind==item['kind'],Entry.description==item['description']).limit(1))
    return 'possible' if match else 'new'


def duplicates_batch(db, wid: str, account_id: str, items: list[dict]) -> list[str]:
    """Batch duplicate check in 2 set-based SQL queries instead of up to 1,000 per-row queries."""
    valid = [item for item in items if not item.get('error')]
    if not valid:
        return ['invalid' for _ in items]
    digests = {item['digest'] for item in valid if item.get('digest')}
    imported_digests = (
        set(
            db.scalars(
                select(StatementRow.digest).where(
                    StatementRow.workspace_id == wid,
                    StatementRow.account_id == account_id,
                    StatementRow.digest.in_(digests),
                )
            ).all()
        )
        if digests
        else set()
    )
    dates = [item['occurred_on'] for item in valid if item.get('occurred_on')]
    possible_keys: set[tuple[str, int, str, str]] = set()
    if dates:
        min_date, max_date = min(dates), max(dates)
        entry_rows = db.execute(
            select(Entry.occurred_on, Entry.amount, Entry.kind, Entry.description)
            .join(Line, (Line.entry_id == Entry.id) & (Line.workspace_id == Entry.workspace_id))
            .where(
                Entry.workspace_id == wid,
                active_entry(wid),
                Line.account_id == account_id,
                Entry.occurred_on >= min_date,
                Entry.occurred_on <= max_date,
            )
        ).all()
        possible_keys = {(r[0], r[1], r[2], r[3]) for r in entry_rows}
    out: list[str] = []
    for item in items:
        if item.get('error'):
            out.append('invalid')
        elif item.get('digest') in imported_digests:
            out.append('imported')
        elif (item.get('occurred_on'), item.get('amount'), item.get('kind'), item.get('description')) in possible_keys:
            out.append('possible')
        else:
            out.append('new')
    return out


@router.post('/columns')
async def columns(
    wid:str,
    file:UploadFile=File(...),
    encoding:str=Form('utf-8-sig'),
    sheet:str=Form(''),
    header_row:int|None=Form(None),
    pdf_password:str=Form(''),
    member:Membership=Depends(workspace_member),
):
    parsed=await read(file,encoding,sheet=sheet,header_row=header_row,pdf_password=pdf_password)
    headers,rows=parsed.headers,parsed.rows
    fields=suggested(headers)
    first=rows[0].get(fields.get('date',''),'').strip()
    return {
        'columns':headers,
        'suggested':fields,
        'count':len(rows),
        'date_format':'iso' if re.match(r'^\d{4}-',first) else 'dmy',
        'file_type':parsed.file_type,
        'sheets':parsed.sheets,
        'selected_sheet':parsed.selected_sheet,
        'header_row':parsed.header_row,
        'sample_rows':rows[:3],
    }


@router.post('/preview')
async def preview(
    wid:str,
    file:UploadFile=File(...),
    account_id:str=Form(...),
    mapping:str=Form('{}'),
    date_format:str=Form('iso'),
    encoding:str=Form('utf-8-sig'),
    sheet:str=Form(''),
    header_row:int|None=Form(None),
    pdf_password:str=Form(''),
    member:Membership=Depends(workspace_member),
    db:Session=Depends(get_db,scope='function'),
):
    account=get_scoped(db,Account,wid,account_id)
    if account.kind!='asset':fail('เลือกรายการบัญชีเงินสำหรับ statement นี้')
    parsed=await read(file,encoding,sheet=sheet,header_row=header_row,pdf_password=pdf_password)
    headers,raw=parsed.headers,parsed.rows
    try:fields=json.loads(mapping)
    except ValueError:fail('การเลือกคอลัมน์ไม่ถูกต้อง')
    if not isinstance(fields,dict) or any(k not in ALIASES or not isinstance(v,str) or (v and v not in headers) for k,v in fields.items()):fail('เลือกคอลัมน์จากไฟล์นี้เท่านั้น')
    fields={**suggested(headers),**fields}
    if not fields.get('date') or not fields.get('description') or not (fields.get('amount') or fields.get('debit') or fields.get('credit')):fail('เลือกคอลัมน์วันที่ รายละเอียด และจำนวนเงิน หรือเงินเข้า/เงินออก')
    if date_format not in ('iso','dmy'):fail('รูปแบบวันที่ไม่ถูกต้อง')
    categories=db.scalars(select(Account).where(Account.workspace_id==wid,Account.kind.in_(['income','expense']))).all()
    rows=normalized(raw,fields,date_format,categories,header_row=parsed.header_row)
    fingerprints=Counter(r['digest'] for r in rows if not r.get('error'))
    for r in rows:
        if not r.get('error') and fingerprints[r['digest']]>1:r['error']='รหัสอ้างอิงซ้ำในไฟล์ กรุณาตรวจแถวนี้'
    for item, status in zip(rows, duplicates_batch(db, wid, account.id, rows)):
        item['duplicate'] = status
    import_rows = [{key: value for key, value in item.items() if key not in ('balance', 'balance_error')}
                   for item in rows]
    # Keep unconfirmed preview batches bounded per (workspace, user) so shared members never evict each other.
    stale_ids = db.scalars(
        select(StatementImport.id)
        .where(
            StatementImport.workspace_id == wid,
            StatementImport.user_id == member.user_id,
            StatementImport.confirmed_digest.is_(None),
        )
        .order_by(StatementImport.created_at.desc(), StatementImport.id.desc())
        .offset(MAX_PENDING_IMPORTS - 1)
    ).all()
    if stale_ids:
        db.execute(delete(StatementImport).where(StatementImport.id.in_(stale_ids)))
    batch=StatementImport(workspace_id=wid,user_id=member.user_id,account_id=account.id,rows=import_rows)
    db.add(batch);db.flush()
    return {'id':batch.id,'rows':rows,'account_id':account.id,'expires_at':batch.created_at+86400}


@router.get('/reconciliation')
def reconciliation(
    wid: str, account_id: str, start: date, end: date,
    member: Membership = Depends(workspace_member),
    db: Session = Depends(get_db, scope='function'),
):
    if start > end:
        fail('วันเริ่มต้นต้องไม่เกินวันสิ้นสุด')
    account = get_scoped(db, Account, wid, account_id)
    if account.kind != 'asset':
        fail('เลือกบัญชีเงินสำหรับกระทบยอด')
    before_period = Entry.occurred_on < start.isoformat()
    amount_in = case((~before_period & (Line.signed_amount > 0), Line.signed_amount), else_=0)
    amount_out = case((~before_period & (Line.signed_amount < 0), -Line.signed_amount), else_=0)
    opening, incoming, outgoing = db.execute(
        select(
            func.coalesce(func.sum(case((before_period, Line.signed_amount), else_=0)), 0),
            func.coalesce(func.sum(amount_in), 0),
            func.coalesce(func.sum(amount_out), 0),
        ).join(Entry, (Entry.id == Line.entry_id) & (Entry.workspace_id == Line.workspace_id))
        .where(Line.workspace_id == wid, Line.account_id == account.id,
               Entry.occurred_on <= end.isoformat(), active_entry(wid))
    ).one()
    return dict(opening=int(opening), incoming=int(incoming), outgoing=int(outgoing),
                closing=int(opening + incoming - outgoing))


class Selection(BaseModel):
    index: int=Field(ge=0,le=MAX_ROWS-1)
    category_id: str=Field(min_length=1,max_length=36)
    allow_duplicate: bool=Field(default=False,strict=True)

class Confirmation(BaseModel):
    rows: list[Selection]=Field(min_length=1,max_length=MAX_ROWS)


@router.post('/{iid}/confirm')
def confirm(wid:str,iid:str,data:Confirmation,member:Membership=Depends(workspace_member),db:Session=Depends(get_db,scope='function')):
    ws=db.scalar(select(Workspace).where(Workspace.id==wid).with_for_update())
    if not ws or ws.archived_at is not None:raise HTTPException(409,'พื้นที่ถูกเก็บเข้าคลัง')
    batch=db.scalar(select(StatementImport).where(StatementImport.id==iid,StatementImport.workspace_id==wid,StatementImport.user_id==member.user_id))
    if not batch:raise HTTPException(404,'ไม่พบชุดนำเข้า')
    items=sorted(data.rows,key=lambda r:r.index)
    if len({r.index for r in items})!=len(items):fail('เลือกแถวซ้ำ')
    payload=hashlib.sha256(json.dumps([r.model_dump() for r in items],sort_keys=True).encode()).hexdigest()
    if batch.confirmed_digest:
        if payload!=batch.confirmed_digest:raise HTTPException(409,'ชุดนี้บันทึกไปแล้วด้วยรายการที่ต่างกัน')
        return batch.result
    if batch.created_at+86400<now():raise HTTPException(409,'ตัวอย่างหมดอายุ กรุณาอัปโหลดเพื่อตรวจใหม่')
    selected_pairs = [(r.index, batch.rows[r.index]) for r in items if r.index < len(batch.rows)]
    batch_statuses = duplicates_batch(db, wid, batch.account_id, [row for _, row in selected_pairs])
    statuses = {idx: st for (idx, _), st in zip(selected_pairs, batch_statuses)}
    entries=[];skipped=0
    for selected in items:
        if selected.index>=len(batch.rows):fail('ไม่พบแถวที่เลือก')
        row=batch.rows[selected.index]
        if row.get('error'):fail('มีแถวที่ข้อมูลไม่ถูกต้อง กรุณานำออกจากชุด')
        status=statuses[selected.index]
        if status=='imported':skipped+=1;continue
        if status=='possible' and not selected.allow_duplicate:raise HTTPException(409,'พบรายการอาจซ้ำเพิ่มหลังเปิดตัวอย่าง กรุณากลับไปตรวจรายการใหม่และอนุญาตแถวนั้นอย่างชัดเจน')
        entry=post(db,wid,member.user_id,TransactionInput(kind=row['kind'],amount=row['amount'],occurred_on=row['occurred_on'],description=row['description'],account_id=batch.account_id,category_id=selected.category_id,idempotency_key=uuid4()))
        db.add(StatementRow(workspace_id=wid,account_id=batch.account_id,digest=row['digest'],entry_id=entry.id));db.flush()
        entries.append(entry.id)
    result={'imported':len(entries),'skipped':skipped,'entry_ids':entries}
    batch.confirmed_digest=payload;batch.result=result
    return result


def cleanup(db):
    # Expired unconfirmed previews contain private transaction descriptions.
    # Confirmed import receipts remain available for replay and audit.
    db.execute(delete(StatementImport).where(StatementImport.created_at < now()-86400,StatementImport.confirmed_digest.is_(None)))
