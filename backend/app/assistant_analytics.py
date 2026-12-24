"""Bounded, read-only SQL analytics. Aggregates all matching active journals in a single pass."""
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, func, case
from .models import Entry, Line, Account
from .reporting import active_entry, transaction_conditions
from .assistant_render import money, clean
from .finance_references import collect


class Analysis(BaseModel):
    model_config = ConfigDict(extra='forbid')
    operation: Literal['summary', 'compare', 'trend', 'average', 'ranking']
    bucket: Literal['day', 'week', 'month'] | None = None
    group_by: Literal['category', 'account', 'description'] | None = None
    order: Literal['highest', 'lowest'] = 'highest'
    limit: int = Field(default=5, ge=1, le=10, strict=True)


def ratio(n, d, scale=1):
    # Rounded only at display boundaries; empty/zero denominators are undefined.
    return None if not d else (Decimal(n) * scale / Decimal(d)).quantize(Decimal('.01'), rounding=ROUND_HALF_UP)


def multi_conditions(db, wid, task, start=None, end=None):
    start = start or task.start
    end = end or task.end
    metric = task.transaction_kind
    kind_filter = metric if metric in ('income', 'expense', 'transfer', 'card_payment') else None
    account_ids = list(getattr(task, 'account_ids', None) or ([task.account.id] if task.account else []))
    category_ids = list(getattr(task, 'category_ids', None) or ([task.category.id] if task.category else []))
    conds = transaction_conditions(
        db, wid, start, end, kind_filter,
        account_ids[0] if len(account_ids) == 1 else None,
        category_ids[0] if len(category_ids) == 1 else None,
        task.q,
    )
    if len(account_ids) > 1:
        conds.append(
            select(Line.id).where(Line.workspace_id == wid, Line.entry_id == Entry.id, Line.account_id.in_(account_ids)).correlate(Entry).exists()
        )
    if len(category_ids) > 1:
        conds.append(
            select(Line.id).where(Line.workspace_id == wid, Line.entry_id == Entry.id, Line.account_id.in_(category_ids)).correlate(Entry).exists()
        )
    if metric in ('net_cashflow', 'savings_rate'):
        conds.append(Entry.kind.in_(('income', 'expense')))
    return conds


def stats(db, wid, task, start, end):
    conds = multi_conditions(db, wid, task, start, end)
    n, inc, exp, total = db.execute(
        select(
            func.count(Entry.id),
            func.coalesce(func.sum(case((Entry.kind == 'income', Entry.amount), else_=0)), 0),
            func.coalesce(func.sum(case((Entry.kind == 'expense', Entry.amount), else_=0)), 0),
            func.coalesce(func.sum(Entry.amount), 0),
        ).where(*conds)
    ).one()
    inc = int(inc)
    exp = int(exp)
    total = int(total)
    net = inc - exp
    metric = task.transaction_kind
    if metric in ('net_cashflow', 'savings_rate'):
        primary = net
    elif metric == 'income':
        primary = inc
    elif metric == 'expense':
        primary = exp
    elif metric in ('transfer', 'card_payment'):
        primary = total
    else:
        primary = total
    days = (end - start).days + 1
    account_ids = list(getattr(task, 'account_ids', None) or ([task.account.id] if task.account else []))
    category_ids = list(getattr(task, 'category_ids', None) or ([task.category.id] if task.category else []))
    return dict(
        source='ledger_backend',
        start=start.isoformat(),
        end=end.isoformat(),
        q=task.q,
        account_id=account_ids[0] if len(account_ids) == 1 else None,
        category_id=category_ids[0] if len(category_ids) == 1 else None,
        kind=metric if metric in ('income', 'expense', 'transfer', 'card_payment') else None,
        count=int(n),
        income=inc,
        expense=exp,
        net=net,
        amount=primary,
        savings_rate=ratio(net, inc, 100) if inc > 0 else None,
        days=days,
        daily_average=ratio(primary, days * 100),
        transaction_average=ratio(primary, int(n) * 100) if n else None,
    )


def buckets(start, end, unit):
    cursor = start
    values = []
    while cursor <= end:
        if unit == 'day':
            last = cursor
        elif unit == 'week':
            last = cursor + timedelta(days=6 - cursor.weekday())
        else:
            last = (cursor.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
        last = min(last, end)
        values.append((cursor, last))
        if last == end:
            break
        cursor = last + timedelta(days=1)
    return values


def trend(db, wid, task, unit):
    windows = buckets(task.start, task.end, unit)
    bucket_expr = case(*[(Entry.occurred_on <= end.isoformat(), start.isoformat()) for start, end in windows])
    if task.transaction_kind in ('net_cashflow', 'savings_rate'):
        amt_expr = func.sum(case((Entry.kind == 'income', Entry.amount), (Entry.kind == 'expense', -Entry.amount), else_=0))
    else:
        amt_expr = func.sum(Entry.amount)
    rows = {
        key: (int(amount or 0), int(count or 0))
        for key, amount, count in db.execute(
            select(bucket_expr, amt_expr, func.count(Entry.id)).where(*multi_conditions(db, wid, task)).group_by(bucket_expr)
        )
    }
    return [
        dict(start=s.isoformat(), end=e.isoformat(), days=(e - s).days + 1, amount=rows.get(s.isoformat(), (0, 0))[0], count=rows.get(s.isoformat(), (0, 0))[1])
        for s, e in windows
    ]


def ranking(db, wid, task, group, order, limit):
    conds = multi_conditions(db, wid, task)
    if group == 'description':
        ident = Entry.description
        name = Entry.description
        query = select(ident.label('id'), name.label('name'), func.sum(Entry.amount).label('amount'), func.count(Entry.id).label('count')).where(*conds)
    else:
        ident = Account.id
        name = Account.name
        if group == 'account':
            kinds = ('asset', 'liability')
        elif task.transaction_kind in ('income', 'expense'):
            kinds = (task.transaction_kind,)
        else:
            kinds = ('income', 'expense')
        pairs = select(Line.entry_id, Line.account_id).where(Line.workspace_id == wid).distinct().subquery()
        query = (
            select(ident.label('id'), name.label('name'), func.sum(Entry.amount).label('amount'), func.count(Entry.id).label('count'))
            .select_from(Entry)
            .join(pairs, pairs.c.entry_id == Entry.id)
            .join(Account, (Account.id == pairs.c.account_id) & (Account.workspace_id == Entry.workspace_id))
            .where(*conds, Account.kind.in_(kinds))
        )
    grouped = query.group_by(ident, name).subquery()
    group_count = db.scalar(select(func.count()).select_from(grouped))
    amount_order = grouped.c.amount.desc() if order == 'highest' else grouped.c.amount.asc()
    rows = db.execute(select(grouped).order_by(amount_order, grouped.c.name, grouped.c.id).limit(limit)).mappings().all()
    return dict(group_count=group_count, items=[dict(id=r['id'], name=r['name'], amount=int(r['amount']), count=int(r['count'])) for r in rows])


def analyze(db, wid, task):
    options = task.analysis
    current = stats(db, wid, task, task.start, task.end)
    result = dict(operation=options['operation'], current=current)
    if options['operation'] == 'compare':
        start, end = (date.fromisoformat(options[k]) for k in ('compare_start', 'compare_end'))
        previous = stats(db, wid, task, start, end)
        delta = current['amount'] - previous['amount']
        result.update(
            previous=previous,
            delta=delta,
            percent=ratio(delta, abs(previous['amount']), 100) if previous['amount'] else None,
            daily_delta=ratio(current['amount'] * previous['days'] - previous['amount'] * current['days'], current['days'] * previous['days'] * 100),
            overlap=task.start <= end and start <= task.end,
        )
    elif options['operation'] == 'trend':
        result['bucket'] = options.get('bucket') or ('day' if current['days'] <= 31 else 'week' if current['days'] <= 90 else 'month')
        result['buckets'] = trend(db, wid, task, result['bucket'])
    elif options['operation'] == 'ranking':
        result.update(group_by=options.get('group_by') or 'category', order=options.get('order', 'highest'))
        result.update(ranking(db, wid, task, result['group_by'], result['order'], options.get('limit', 5)))
    return result


def format_report(job, task, result):
    """Format an already-computed analyze() result without re-running SQL."""
    current = result['current']
    collect(job, current)
    names = [clean(a.name) for a in (task.account, task.category) if a]
    if getattr(task, 'extra_labels', None):
        names.extend(clean(x) for x in task.extra_labels)
    label = ' / '.join(dict.fromkeys(names)) or 'ทุกบัญชีและทุกหมวด'
    if task.q:
        label += ' / ค้นคำว่า ' + clean(task.q)
    title_map = {
        'income': 'รายรับ',
        'expense': 'รายจ่าย',
        'transfer': 'โอนเงิน',
        'card_payment': 'จ่ายบัตรเครดิต',
        'net_cashflow': 'กระแสเงินสดสุทธิ',
        'savings_rate': 'อัตราการออม',
    }
    title = title_map.get(task.transaction_kind, 'รายจ่าย')
    lines = [
        f"**วิเคราะห์{title} · {current['start']} ถึง {current['end']}**",
        label,
        f"- รวม **{money(current['amount'])} บาท** · {current['count']} รายการ · {current['days']} วัน",
        f"- เฉลี่ย **{current['daily_average']:,.2f} บาท/วัน**",
    ]
    if current['savings_rate'] is not None and task.transaction_kind in ('net_cashflow', 'savings_rate'):
        lines.append(f"- อัตราการออม: **{current['savings_rate']:,.2f}%** (รายรับ {money(current['income'])} · รายจ่าย {money(current['expense'])} บาท)")
    average = current['transaction_average']
    if average is not None:
        lines.append(f"- เฉลี่ย **{average:,.2f} บาท/รายการ**")
    if result['operation'] == 'compare':
        previous = result['previous']
        collect(job, previous)
        lines.extend([
            f"\n**เทียบกับ {previous['start']} ถึง {previous['end']}**",
            f"- ช่วงเทียบ: {money(previous['amount'])} บาท · {previous['count']} รายการ · เฉลี่ย {previous['daily_average']:,.2f} บาท/วัน",
        ])
        direction = 'เพิ่มขึ้น' if result['delta'] > 0 else 'ลดลง' if result['delta'] < 0 else 'เท่าเดิม'
        pct_str = f" ({abs(result['percent']):,.2f}%)" if result['percent'] is not None else ''
        lines.append(f"- ส่วนต่าง{direction} **{money(abs(result['delta']))} บาท**{pct_str}")
    elif result['operation'] == 'trend':
        rows = result['buckets']
        unit = {'day': 'วัน', 'week': 'สัปดาห์', 'month': 'เดือน'}[result['bucket']]
        lines.append(f"\n**แนวโน้มราย{unit}**")
        for row in rows[-12:]:
            lines.append(f"- {row['start']} ถึง {row['end']}: {money(row['amount'])} บาท · {row['count']} รายการ")
    elif result['operation'] == 'ranking':
        group = {'category': 'หมวด', 'account': 'บัญชี', 'description': 'รายละเอียด'}[result['group_by']]
        lines.append(f"\n**อันดับตาม{group} · {'มากไปน้อย' if result['order'] == 'highest' else 'น้อยไปมาก'}**")
        for i, row in enumerate(result['items'], 1):
            share = ratio(row['amount'], abs(current['amount']), 100) if current['amount'] else None
            share_str = f" · {share:,.2f}%" if share is not None else ''
            lines.append(f"{i}. {clean(row['name'])}: **{money(row['amount'])} บาท** · {row['count']} รายการ{share_str}")
            filters = {k: current[k] for k in ('start', 'end', 'kind', 'account_id', 'category_id', 'q') if current.get(k)}
            if result['group_by'] in ('category', 'account'):
                ref_type = 'category' if result['group_by'] == 'category' else 'account'
                filters['category_id' if ref_type == 'category' else 'account_id'] = row['id']
                job._finance_refs = [*getattr(job, '_finance_refs', []), dict(type=ref_type, label=clean(row['name']), amount=row['amount'], filters=filters)][-24:]
    return '\n'.join(lines)


def report(db, room, job, task):
    result = analyze(db, room.workspace_id, task)
    return format_report(job, task, result)
