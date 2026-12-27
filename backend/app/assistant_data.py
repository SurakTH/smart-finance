"""Direct, single-pass SQL finance reads and Tiered Trust prose over verified evidence.

Every fetch_finance resource executes SQL once and produces structured facts,
deterministic fallback text, and clickable evidence references from that same query.
"""
from copy import deepcopy
from datetime import date
from decimal import Decimal
import json
import re
from typing import Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator, ValidationError
from sqlalchemy import select, func
from .models import Conversation, Membership, Workspace, Account, Entry, Line, Message, now
from .ai_fence import Invalidated
from .semantic_assistant import Scope, Window, bounds, entity, claims_execution
from .assistant_calendar import NeedInfo
from .assistant_response import visible
from .reporting import active_entry, month_bounds


class Fetch(BaseModel):
    model_config = ConfigDict(extra='forbid')
    resource: Literal['balances', 'summary', 'transactions', 'analytics', 'budgets', 'insights']
    period: Window | None = None
    compare_period: Window | None = None
    as_of: date | None = Field(default=None, description='Optional historical date (YYYY-MM-DD) for balances as of that date.')
    account: str | None = Field(default=None, min_length=1, max_length=100, description='Filter ONE wallet name. Omit for all wallets.')
    accounts: list[str] | None = Field(default=None, min_length=1, max_length=10, description='Filter MULTIPLE wallet names.')
    category: str | None = Field(default=None, min_length=1, max_length=100, description='Filter ONE income/expense category name.')
    categories: list[str] | None = Field(default=None, min_length=1, max_length=10, description='Filter MULTIPLE category names.')
    account_id: UUID | None = None
    category_id: UUID | None = None
    q: str | None = Field(default=None, max_length=100)
    metric: Literal['income', 'expense', 'transfer', 'card_payment', 'net_cashflow', 'savings_rate'] | None = None
    operation: Literal['summary', 'average', 'compare', 'trend', 'ranking'] = 'summary'
    bucket: Literal['day', 'week', 'month'] | None = None
    group_by: Literal['account', 'category', 'description'] | None = Field(default=None, description='For analytics ranking: account, category, or description.')
    order: Literal['highest', 'lowest'] = 'highest'
    limit: int = Field(default=5, ge=1, le=10, strict=True)
    cursor: UUID | None = None
    reuse_previous_scope: bool = False
    clear_filters: bool = False
    purpose: Literal['answer', 'context'] = 'answer'

    @model_validator(mode='before')
    @classmethod
    def same_scope(cls, data):
        from .assistant_calendar import key
        if isinstance(data, dict) and isinstance(data.get('period'), str) and key(data['period']) in {
            'same', 'same_period', 'same_as_previous', 'same_as_before', 'previous_scope', 'ช่วงเดิม', 'ช่วงเดียวกัน',
        }:
            if data.get('clear_filters') is True:
                raise ValueError('conflicting previous scope')
            return {**data, 'period': None, 'reuse_previous_scope': True}
        return data

    @field_validator('period', 'compare_period', mode='before')
    @classmethod
    def calendar(cls, value):
        from .assistant_calendar import normalize
        return normalize(value)


def tool():
    from .assistant_calendar import parameters
    arguments = parameters(Fetch)
    return dict(
        type='function',
        function=dict(
            name='fetch_finance',
            description=(
                'PRIMARY SQL read tool for live ledger data. Call multiple read tools in parallel when answering multi-part questions. '
                'Resources: balances (current OR historical via as_of/period), summary (income/expense/net/savings_rate totals), '
                'transactions (paginated 10 items + full totals), budgets (full per-category planned/spent/remaining/percent + unbudgeted), '
                'analytics (average/compare/trend/ranking supporting income/expense/transfer/card_payment/net_cashflow/savings_rate + multi-account/category filters + up to 5 years), '
                'insights (weekday spending distribution, active days, top 5 largest expenses, previous-period comparison). '
                'Pass natural Thai/English date words (เมื่อวาน, ก.ย. 2569, ไตรมาส 1, 3 เดือนล่าสุด, ปีนี้) or {start,end}. '
                'Defaults: summary/analytics/insights=month-to-date, transactions=last 30 days, budgets=current month. Never writes.'
            ),
            parameters=arguments,
        ),
    )


def authorize(db, job, room=None):
    cid = job.payload.get('conversation_id')
    owned = db.scalar(
        select(Conversation)
        .join(Membership, (Membership.workspace_id == Conversation.workspace_id) & (Membership.user_id == Conversation.user_id))
        .join(Workspace, Workspace.id == Conversation.workspace_id)
        .where(
            Conversation.id == cid,
            Conversation.workspace_id == job.workspace_id,
            Conversation.user_id == job.user_id,
            Membership.user_id == job.user_id,
            Workspace.archived_at.is_(None),
        )
    )
    if owned is None or (room is not None and (room.id != owned.id or room.workspace_id != job.workspace_id or room.user_id != job.user_id)):
        raise Invalidated('membership_revoked')
    return owned


def identity(job):
    return job.user_id, job.workspace_id, job.payload.get('conversation_id')


def named_id(db, room, identifier, name, kinds):
    if identifier is None:
        return None
    row = db.scalar(select(Account).where(Account.id == str(identifier), Account.workspace_id == room.workspace_id, Account.kind.in_(kinds)))
    if not row or (name is not None and row.name != name):
        raise ValueError('unknown scoped reference')
    return row


def remember(job, evidence):
    previous = getattr(job, '_direct_evidence', None)
    if previous and previous['actor'] != identity(job):
        raise Invalidated('membership_revoked')
    previous = previous or dict(actor=identity(job), datasets=[])
    if evidence not in previous['datasets']:
        previous['datasets'].append(evidence)
    previous['latest'] = previous['datasets'].index(evidence)
    job._direct_evidence = previous


class CalendarConflict(ValueError):
    pass


class BalanceFilterConflict(ValueError):
    """Balances cannot be narrowed by category/description/metric/ranking filters."""
    def __init__(self, fields):
        super().__init__('balance filters conflict')
        self.issues = [dict(field=field, code='unsupported_filter') for field in fields]


class FetchArgumentError(ValueError):
    """Structured fetch_finance argument error with field-level issues."""
    def __init__(self, message, issues):
        super().__init__(message)
        self.issues = issues


def parse_fetch(raw, text=None, check_scope=True):
    try:
        value = Fetch.model_validate_json(raw)
    except ValidationError as error:
        errors = error.errors(include_input=False, include_url=False)
        if not text or not errors or any(not e['loc'] or e['loc'][0] != 'period' or e['type'] == 'extra_forbidden' for e in errors):
            raise
        data = json.loads(raw)
        original = data.get('period')
        if not isinstance(original, (str, dict)) or (
            isinstance(original, dict) and (not set(original) <= set(Window.model_fields) and set(original) != {'mode', 'value'} or any(isinstance(v, (dict, list)) for v in original.values()))
        ):
            raise
        from .assistant_calendar import hint
        period = hint(text)
        if not period:
            raise
        data['period'] = period
        value = Fetch.model_validate(data)
    if text and check_scope and value.purpose == 'answer' and value.resource != 'balances':
        from .assistant_calendar import hint
        requested = hint(text)
        if requested:
            try:
                req_window = Window.model_validate(requested)
                req_bounds = bounds(req_window)
            except (ValueError, NeedInfo):
                req_window = None
                req_bounds = None
            if req_window is not None:
                if value.period is None and not value.reuse_previous_scope:
                    value = value.model_copy(update={'period': req_window})
                elif value.period is not None:
                    try:
                        actual_bounds = bounds(value.period)
                    except (ValueError, NeedInfo):
                        value = value.model_copy(update={'period': req_window})
                    else:
                        if actual_bounds != req_bounds:
                            # Allow month_to_date when user asks current month ("เดือนนี้")
                            if not (req_window.mode == 'current_month' and value.period.mode == 'month_to_date'):
                                raise CalendarConflict('period conflicts with requested date')
    return value


def read_context(room):
    return {key: deepcopy((room.capture_context or {}).get(key)) for key in ('verified_scope', 'finance_search', 'finance_selected')}


def restore_context(room, snapshot):
    context = dict(room.capture_context or {})
    for key, value in snapshot.items():
        if value is None:
            context.pop(key, None)
        else:
            context[key] = deepcopy(value)
    room.capture_context = context


def followup_scope(db, room, job, value, text):
    from .assistant_calendar import date_only
    previous = (room.capture_context or {}).get('verified_scope', {})
    if value.clear_filters or value.reuse_previous_scope or any(v is not None for v in (value.account, value.accounts, value.category, value.categories, value.account_id, value.category_id, value.q, value.metric)) or not date_only(text):
        return value
    if previous.get('kind') != 'period' or previous.get('read_kind', 'period') != 'period' or previous.get('expires', 0) <= now():
        return value
    recent = db.scalars(
        select(Message.id)
        .where(Message.workspace_id == room.workspace_id, Message.conversation_id == room.id, Message.role == 'user')
        .order_by(Message.created_at.desc(), Message.id.desc())
        .limit(2)
    ).all()
    if len(recent) == 2 and recent[0] == job.payload.get('user_message_id') and recent[1] == previous.get('source_user_message_id'):
        return value.model_copy(update={'reuse_previous_scope': True})
    return value


def _balances_as_of(db, wid, as_of_date, account_ids):
    """Single-pass SQL balance query (current or historical as of date)."""
    conds = [Account.workspace_id == wid, Account.kind.in_(('asset', 'liability'))]
    if account_ids:
        conds.append(Account.id.in_(account_ids))
    if as_of_date is None:
        rows = db.execute(
            select(Account.id, Account.name, Account.kind, func.coalesce(func.sum(Line.signed_amount), 0))
            .outerjoin(Line, (Line.account_id == Account.id) & (Line.workspace_id == Account.workspace_id))
            .where(*conds)
            .group_by(Account.id, Account.name, Account.kind)
            .order_by(Account.kind, Account.name, Account.id)
        ).all()
    else:
        sub = (
            select(Line.account_id, func.sum(Line.signed_amount).label('total'))
            .join(Entry, (Entry.id == Line.entry_id) & (Entry.workspace_id == Line.workspace_id))
            .where(Line.workspace_id == wid, Entry.occurred_on <= as_of_date.isoformat())
            .group_by(Line.account_id)
            .subquery()
        )
        rows = db.execute(
            select(Account.id, Account.name, Account.kind, func.coalesce(sub.c.total, 0))
            .outerjoin(sub, sub.c.account_id == Account.id)
            .where(*conds)
            .order_by(Account.kind, Account.name, Account.id)
        ).all()
    return [dict(id=aid, name=name, kind=kind, balance=int(bal) * (-1 if kind == 'liability' else 1)) for aid, name, kind, bal in rows]


def _resolve_entities(db, room, single_id, single_name, multi_names, kinds, field_name):
    rows = []
    if single_id is not None:
        rows.append(named_id(db, room, single_id, single_name, kinds))
    elif single_name is not None:
        rows.append(entity(db, room, single_name, kinds, field_name))
    for name in multi_names or []:
        found = entity(db, room, name, kinds, field_name)
        if found and all(r.id != found.id for r in rows):
            rows.append(found)
    return rows


def read(db, room, job, raw):
    """Single-pass SQL execution for fetch_finance: 0 duplicate SQL queries."""
    from .assistant_render import money, clean, transaction_line
    from .assistant_analytics import analyze, format_report, stats as analytics_stats
    from .finance_references import collect

    authorize(db, job, room)
    message = db.scalar(
        select(Message).where(
            Message.id == job.payload.get('user_message_id'),
            Message.workspace_id == room.workspace_id,
            Message.conversation_id == room.id,
            Message.role == 'user',
        )
    )
    text = message.content if message else ''
    value = followup_scope(db, room, job, parse_fetch(raw, text), text)

    if value.resource == 'balances':
        fields = [k for k in ('compare_period', 'category', 'categories', 'category_id', 'metric', 'bucket', 'group_by') if getattr(value, k) is not None]
        if value.q:
            fields.append('q')
        if value.operation != 'summary':
            fields.append('operation')
        if fields:
            raise BalanceFilterConflict(fields)
    if value.cursor and value.resource != 'transactions':
        raise ValueError('cursor resource mismatch')

    previous = (room.capture_context or {}).get('verified_scope', {}) if value.reuse_previous_scope else {}
    if value.reuse_previous_scope and (not previous or previous.get('expires', 0) <= now()):
        raise NeedInfo('period')

    acc_objs = _resolve_entities(db, room, value.account_id, value.account, value.accounts, ('asset', 'liability'), 'account')
    cat_objs = _resolve_entities(db, room, value.category_id, value.category, value.categories, ('income', 'expense'), 'category')

    if not acc_objs and not value.clear_filters and previous.get('account_id'):
        prev_acc = db.scalar(select(Account).where(Account.workspace_id == room.workspace_id, Account.id == previous['account_id'], Account.kind.in_(('asset', 'liability'))))
        if prev_acc:
            acc_objs = [prev_acc]
    if not cat_objs and not value.clear_filters and value.resource != 'balances' and previous.get('category_id'):
        prev_cat = db.scalar(select(Account).where(Account.workspace_id == room.workspace_id, Account.id == previous['category_id'], Account.kind.in_(('income', 'expense'))))
        if prev_cat:
            cat_objs = [prev_cat]

    q_str = value.q.strip() if value.q is not None else (previous.get('q', '') if not value.clear_filters and value.resource != 'balances' else '')
    metric = value.metric or (previous.get('transaction_kind') if not value.clear_filters and value.resource != 'balances' else None)
    if len(cat_objs) == 1 and metric is None:
        metric = cat_objs[0].kind
    if len(cat_objs) == 1 and metric in ('income', 'expense') and cat_objs[0].kind != metric:
        raise NeedInfo('category')

    # Resolve period / as_of
    as_of_date = value.as_of
    start = end = None
    if value.resource == 'balances':
        if as_of_date is None and value.period is not None:
            _, as_of_date = bounds(value.period)
    else:
        if value.period is not None:
            start, end = bounds(value.period)
        elif value.reuse_previous_scope and previous.get('start') and previous.get('end'):
            start, end = bounds(Window(mode='range', start=previous['start'], end=previous['end']))
        else:
            default_win = (
                Window(mode='current_month')
                if value.resource == 'budgets'
                else Window(mode='last_days', days=30)
                if value.resource == 'transactions'
                else Window(mode='month_to_date')
            )
            start, end = bounds(default_win)

    analysis_cfg = {}
    if value.resource != 'analytics' and (value.group_by or value.bucket or value.compare_period or value.operation != 'summary'):
        bad_fields = [k for k in ('group_by', 'bucket', 'compare_period') if getattr(value, k) is not None]
        if value.operation != 'summary':
            bad_fields.append('operation')
        raise FetchArgumentError(
            'Use resource="analytics" with operation="ranking"/"trend"/"compare" for group_by/bucket/compare_period.',
            [dict(field='resource', code='invalid'), *[dict(field=f, code='unsupported_filter') for f in bad_fields]],
        )
    if value.resource == 'analytics':
        metric = metric or (cat_objs[0].kind if len(cat_objs) == 1 else 'expense')
        effective_op = value.operation
        if effective_op == 'summary':
            if value.group_by and not value.bucket and not value.compare_period:
                effective_op = 'ranking'
            elif value.bucket and not value.group_by and not value.compare_period:
                effective_op = 'trend'
        if effective_op == 'compare':
            if not value.compare_period:
                raise NeedInfo('period')
            c_start, c_end = bounds(value.compare_period)
            analysis_cfg = dict(operation='compare', compare_start=str(c_start), compare_end=str(c_end))
        else:
            if value.compare_period:
                raise FetchArgumentError('compare_period requires operation="compare".', [dict(field='compare_period', code='unsupported_filter')])
            if value.bucket and effective_op != 'trend':
                raise FetchArgumentError('bucket is only valid with operation="trend".', [dict(field='bucket', code='unsupported_filter')])
            if value.group_by and effective_op != 'ranking':
                raise FetchArgumentError('group_by is only valid with operation="ranking".', [dict(field='group_by', code='unsupported_filter')])
            analysis_cfg = {
                k: v for k, v in dict(
                    operation=effective_op, bucket=value.bucket, group_by=value.group_by, order=value.order, limit=value.limit
                ).items() if v is not None
            }

    task = Scope(
        kind={'balances': 'balance', 'budgets': 'budget', 'summary': 'period', 'transactions': 'period', 'analytics': 'analytics', 'insights': 'insights'}[value.resource],
        text=text,
        account=acc_objs[0] if len(acc_objs) == 1 else None,
        category=cat_objs[0] if len(cat_objs) == 1 else None,
        account_ids=[a.id for a in acc_objs],
        category_ids=[c.id for c in cat_objs],
        extra_labels=[a.name for a in acc_objs[1:]] + [c.name for c in cat_objs[1:]],
        start=start,
        end=end,
        q=q_str,
        transaction_kind=metric,
        include_items=value.resource == 'transactions',
        analysis=analysis_cfg,
    )

    # Actor-bound same-turn cache
    cache_key = json.dumps(
        dict(
            resource=value.resource,
            start=str(start),
            end=str(end),
            as_of=str(as_of_date),
            accounts=sorted(task.account_ids),
            categories=sorted(task.category_ids),
            q=task.q,
            metric=task.transaction_kind,
            analysis=task.analysis,
            cursor=str(value.cursor) if value.cursor else None,
            purpose=value.purpose,
        ),
        sort_keys=True,
    )
    cache = getattr(job, '_fetch_cache', None)
    if cache is None:
        cache = {}
        job._fetch_cache = cache
        job._fetch_cache_actor = identity(job)
    if job._fetch_cache_actor != identity(job):
        raise Invalidated('membership_revoked')
    job._last_fetch_cached = cache_key in cache
    job._last_fetch_key = cache_key
    if cache_key in cache:
        cached_result, cached_ev, snapshot = cache[cache_key]
        remember(job, cached_ev)
        if value.purpose == 'answer':
            restore_context(room, snapshot)
        return cached_result

    context_before = read_context(room)
    previous_refs = list(getattr(job, '_finance_refs', []))
    facts = {}
    scope_parts = []
    extra_payload = {}
    fallback_text = ''

    # --- SINGLE-PASS RESOURCE EXECUTION ---
    if value.resource == 'balances':
        rows = _balances_as_of(db, room.workspace_id, as_of_date, task.account_ids)
        assets = sum(r['balance'] for r in rows if r['kind'] == 'asset')
        debt = sum(r['balance'] for r in rows if r['kind'] == 'liability')
        net_val = assets - debt
        scope_label = f'ยอดคงเหลือ ณ วันที่ {as_of_date.isoformat()}' if as_of_date else 'ยอดสะสมปัจจุบัน'
        scope_parts.append(scope_label)
        facts.update(
            as_of=as_of_date.isoformat() if as_of_date else 'current',
            assets=money(assets) + ' บาท',
            liabilities=money(debt) + ' บาท',
            net=money(net_val) + ' บาท',
            account_count=len(rows),
        )
        accounts_list = [
            dict(id=r['id'], name=clean(r['name']), kind=r['kind'], balance_satang=r['balance'], balance=money(r['balance']) + ' บาท')
            for r in rows[:50]
        ]
        for i, r in enumerate(rows[:50]):
            facts[f'account_{i}_name'] = clean(r['name'])
            facts[f'account_{i}_kind'] = 'สินทรัพย์' if r['kind'] == 'asset' else 'หนี้สิน'
            facts[f'account_{i}_balance'] = money(r['balance']) + ' บาท'
        extra_payload['accounts'] = accounts_list
        lines = [f'**{scope_label}**', f'- สินทรัพย์รวม: **{money(assets)} บาท**', f'- หนี้สินรวม: **{money(debt)} บาท**', f'- ยอดสุทธิ: **{money(net_val)} บาท**']
        for r in rows[:20]:
            lines.append(f"- {clean(r['name'])} ({'สินทรัพย์' if r['kind'] == 'asset' else 'หนี้สิน'}): {money(r['balance'])} บาท")
        fallback_text = '\n'.join(lines)
        job._finance_refs = [
            *previous_refs,
            dict(type='balance', label=scope_label, amount=net_val, filters={'account_id': task.account.id} if task.account else {}),
        ][-24:]

    elif value.resource == 'budgets':
        from .budgets import budget_report
        month_str = start.strftime('%Y-%m')
        data = budget_report(db, room.workspace_id, month_str)
        items = [r for r in data['items'] if not task.category_ids or r['category_id'] in task.category_ids]
        planned = sum(r['amount'] for r in items)
        spent = sum(r['spent'] for r in items)
        remaining = planned - spent
        over_count = sum(1 for r in items if r.get('status') == 'over' or r['spent'] > r['amount'])
        scope_parts.append('งบประมาณเดือน ' + month_str)
        facts.update(
            month=month_str,
            planned=money(planned) + ' บาท',
            spent=money(spent) + ' บาท',
            remaining=money(remaining) + ' บาท',
            over_count=over_count,
            unbudgeted_expense=money(data['unbudgeted_expense']) + ' บาท',
        )
        budget_items = []
        for i, r in enumerate(items[:40]):
            pct = round(r['spent'] * 100 / r['amount'], 1) if r['amount'] else 0.0
            budget_items.append(
                dict(
                    category_id=r['category_id'],
                    name=clean(r['name']),
                    planned_satang=r['amount'],
                    spent_satang=r['spent'],
                    remaining_satang=r['remaining'],
                    planned=money(r['amount']) + ' บาท',
                    spent=money(r['spent']) + ' บาท',
                    remaining=money(r['remaining']) + ' บาท',
                    percent=pct,
                    status=r.get('status', 'over' if r['spent'] > r['amount'] else 'ok'),
                )
            )
            facts[f'budget_{i}_name'] = clean(r['name'])
            facts[f'budget_{i}_planned'] = money(r['amount']) + ' บาท'
            facts[f'budget_{i}_spent'] = money(r['spent']) + ' บาท'
            facts[f'budget_{i}_remaining'] = money(r['remaining']) + ' บาท'
        extra_payload['budget_items'] = budget_items
        extra_payload['unbudgeted_expense_satang'] = data['unbudgeted_expense']
        if not items:
            fallback_text = f'เดือน **{month_str}** ยังไม่ได้ตั้งงบประมาณค่ะ'
        else:
            lines = [
                f'**งบประมาณเดือน {month_str}**',
                f'- วงเงินรวม: **{money(planned)} บาท** · ใช้ไป: **{money(spent)} บาท** · คงเหลือ: **{money(remaining)} บาท**',
            ]
            for r in budget_items[:20]:
                lines.append(f"- {r['name']}: ใช้ {r['spent']} / {r['planned']} ({r['percent']}%) · เหลือ {r['remaining']}")
            if not task.category_ids:
                lines.append(f"- รายจ่ายหมวดที่ไม่ได้ตั้งงบ: {money(data['unbudgeted_expense'])} บาท")
            fallback_text = '\n'.join(lines)
        collect(job, dict(source='ledger_backend', month=month_str, start=data['start'], end=data['end'], category_id=task.category.id if task.category else None, income=0, expense=spent))
        job._finance_refs = [*getattr(job, '_finance_refs', []), dict(type='budget', label=f'งบเดือน {month_str}', filters={'month': month_str})][-24:]

    elif value.resource == 'insights':
        from .reporting import insights_report
        data = insights_report(
            db, room.workspace_id, start, end,
            task.account.id if task.account else None,
            task.category.id if task.category else None,
            account_ids=task.account_ids or None,
            category_ids=task.category_ids or None,
        )
        scope_parts.append(f'อินไซต์ {start} ถึง {end}')
        weekday_names = ['จันทร์', 'อังคาร', 'พุธ', 'พฤหัสบดี', 'ศุกร์', 'เสาร์', 'อาทิตย์']
        weekdays = [
            dict(weekday=weekday_names[w['weekday']], expense_satang=w['expense'], expense=money(w['expense']) + ' บาท', days=w['days'])
            for w in data['weekdays']
        ]
        largest = [
            dict(id=item['id'], occurred_on=item['occurred_on'], description=clean(item['description']), amount_satang=item['amount'], amount=money(item['amount']) + ' บาท', category=(item.get('category') or {}).get('name'))
            for item in data['largest']
        ]
        facts.update(
            income=money(data['income']) + ' บาท',
            expense=money(data['expense']) + ' บาท',
            net=money(data['net']) + ' บาท',
            previous_expense=money(data['previous']['expense']) + ' บาท',
            expense_count=f"{data['expense_count']} รายการ",
            active_days=f"{data['active_days']} / {data['days']} วัน",
            daily_average=money(data['average_daily']) + ' บาท/วัน',
            transaction_average=money(data['average_transaction']) + ' บาท/รายการ',
        )
        extra_payload.update(
            weekdays=weekdays,
            largest_entries=largest,
            top_categories=data['categories'][:10],
            spending_accounts=data['spending_accounts'][:10],
            monthly=data['monthly'],
        )
        lines = [
            f'**อินไซต์การเงิน · {start} ถึง {end}**',
            f"- รายจ่ายรวม: **{money(data['expense'])} บาท** ({data['expense_count']} รายการ · เฉลี่ย {money(data['average_daily'])} บาท/วัน · ช่วงก่อนหน้า {money(data['previous']['expense'])} บาท)",
        ]
        if largest:
            lines.append('\n**รายการรายจ่ายสูงสุด:**')
            lines.extend(f"{i}. {x['occurred_on']} · {x['description']} · **{x['amount']}**" for i, x in enumerate(largest, 1))
        fallback_text = '\n'.join(lines)
        collect(job, dict(source='ledger_backend', start=str(start), end=str(end), income=data['income'], expense=data['expense'], categories=data['categories'], items=data['largest']))

    elif value.resource == 'analytics':
        scope_parts.append(f'{start} ถึง {end}')
        res = analyze(db, room.workspace_id, task)
        cur = res['current']
        facts.update(
            amount=money(cur['amount']) + ' บาท',
            income=money(cur['income']) + ' บาท',
            expense=money(cur['expense']) + ' บาท',
            net=money(cur['net']) + ' บาท',
            count=f"{cur['count']} รายการ",
            daily_average=f"{cur['daily_average']:,.2f} บาท/วัน",
        )
        if cur['transaction_average'] is not None:
            facts['transaction_average'] = f"{cur['transaction_average']:,.2f} บาท/รายการ"
        if cur['savings_rate'] is not None:
            facts['savings_rate'] = f"{cur['savings_rate']:,.2f}%"
        if 'delta' in res:
            facts.update(
                previous_amount=money(res['previous']['amount']) + ' บาท',
                delta=money(res['delta']) + ' บาท',
                previous_period=res['previous']['start'] + ' ถึง ' + res['previous']['end'],
            )
            if res['percent'] is not None:
                facts['change_percent'] = f"{res['percent']:,.2f}%"
        if res.get('buckets'):
            extra_payload['buckets'] = [dict(start=b['start'], end=b['end'], amount_satang=b['amount'], amount=money(b['amount']) + ' บาท', count=b['count']) for b in res['buckets']]
            for i, r in enumerate(res['buckets'][-12:]):
                facts[f'bucket_{i}_period'] = r['start'] + ' ถึง ' + r['end']
                facts[f'bucket_{i}_amount'] = money(r['amount']) + ' บาท'
        if res.get('items'):
            extra_payload['ranking'] = [dict(id=r['id'], name=clean(r['name']), amount_satang=r['amount'], amount=money(r['amount']) + ' บาท', count=r['count']) for r in res['items']]
            for i, r in enumerate(res['items'][:10]):
                facts[f'rank_{i}_name'] = clean(r['name'])
                facts[f'rank_{i}_amount'] = money(r['amount']) + ' บาท'
        fallback_text = format_report(job, task, res)

    elif value.resource == 'transactions':
        from .assistant_finance import read as search
        scope_parts.append(f'{start} ถึง {end}')
        cur = analytics_stats(db, room.workspace_id, task, start, end)
        filters = dict(
            operation='search_transactions',
            start=str(start),
            end=str(end),
            kind=task.transaction_kind if task.transaction_kind in ('income', 'expense', 'transfer', 'card_payment') else None,
            q=task.q,
            account_id=task.account.id if task.account else None,
            category_id=task.category.id if task.category else None,
            account_ids=task.account_ids or None,
            category_ids=task.category_ids or None,
            cursor=str(value.cursor) if value.cursor else None,
        )
        page = search(db, room, json.dumps(filters), job.payload.get('user_message_id'))
        if page.get('error'):
            raise ValueError('invalid transaction page')
        facts.update(
            income=money(cur['income']) + ' บาท',
            expense=money(cur['expense']) + ' บาท',
            net=money(cur['net']) + ' บาท',
            count=f"{cur['count']} รายการ",
        )
        if task.transaction_kind in ('transfer', 'card_payment'):
            facts['amount'] = money(cur['amount']) + ' บาท'
        for i, item in enumerate(page['items']):
            facts[f'item_{i}_description'] = clean(item['description'])
            facts[f'item_{i}_amount'] = money(item['amount']) + ' บาท'
            facts[f'item_{i}_date'] = str(item['occurred_on'])
        extra_payload.update(items=page['items'], has_more=page['has_more'], next_cursor=page['next_cursor'], total=cur['count'])
        subtotals = [f"รายจ่าย {money(cur['expense'])} บาท", f"รายรับ {money(cur['income'])} บาท", f"{cur['count']} รายการทั้งหมด"]
        fallback_text = '\n'.join([
            f'ช่วง **{start} ถึง {end}**',
            ' · '.join(subtotals),
            *([transaction_line(item, i) for i, item in enumerate(page['items'], 1)] if page['items'] else ['ไม่พบรายการในช่วงและเงื่อนไขนี้']),
            *(['ยังมีรายการหน้าถัดไป (ยอดรวมคำนวณครบทุกหน้าแล้ว)'] if page['has_more'] else []),
        ])
        collect(job, {**cur, 'items': page['items']})

    else:  # summary
        scope_parts.append(f'{start} ถึง {end}')
        cur = analytics_stats(db, room.workspace_id, task, start, end)
        if task.transaction_kind in ('transfer', 'card_payment'):
            facts.update(
                amount=money(cur['amount']) + ' บาท',
                count=f"{cur['count']} รายการ",
            )
            lines = [
                f'**สรุปยอดช่วง {start} ถึง {end}**',
                f"- ยอดรวม ({'โอนย้าย' if task.transaction_kind == 'transfer' else 'จ่ายบัตร'}): **{money(cur['amount'])} บาท** ({cur['count']} รายการ)",
            ]
        else:
            facts.update(
                income=money(cur['income']) + ' บาท',
                expense=money(cur['expense']) + ' บาท',
                net=money(cur['net']) + ' บาท',
                count=f"{cur['count']} รายการ",
            )
            if cur['savings_rate'] is not None:
                facts['savings_rate'] = f"{cur['savings_rate']:,.2f}%"
            lines = [
                f'**สรุปยอดช่วง {start} ถึง {end}**',
                f"- รายรับ: **{money(cur['income'])} บาท**",
                f"- รายจ่าย: **{money(cur['expense'])} บาท**",
                f"- สุทธิ: **{money(cur['net'])} บาท** ({cur['count']} รายการ)",
            ]
            if cur['savings_rate'] is not None:
                lines.append(f"- อัตราการออม: **{cur['savings_rate']:,.2f}%**")
        fallback_text = '\n'.join(lines)
        collect(job, cur)

    for label, val in [
        ('บัญชี', ', '.join(clean(a.name) for a in acc_objs) if acc_objs else None),
        ('หมวด', ', '.join(clean(c.name) for c in cat_objs) if cat_objs else None),
        ('ค้นคำ', task.q or None),
    ]:
        if val:
            scope_parts.append(f'{label} {val}')

    scope_text = ('ข้อมูลประกอบ · ' if value.purpose == 'context' else '') + ' · '.join(scope_parts)
    if value.purpose == 'answer' and value.resource != 'balances':
        new_ctx = {
            **(room.capture_context or {}),
            'verified_scope': dict(
                kind='period',
                start=str(start),
                end=str(end),
                account_id=task.account.id if task.account else None,
                category_id=task.category.id if task.category else None,
                account_ids=list(task.account_ids or []),
                category_ids=list(task.category_ids or []),
                q=task.q,
                transaction_kind=task.transaction_kind,
                source_user_message_id=job.payload.get('user_message_id'),
                read_kind=task.kind,
                include_items=task.include_items,
                expires=now() + 900,
            ),
        }
        if value.resource in ('summary', 'budgets') and (value.resource == 'budgets' or start != end):
            from .assistant_finance import analysis_snapshot
            month_key = start.strftime('%Y-%m')
            snap = analysis_snapshot(db, room.workspace_id, month_key)
            now_ts = now()
            analyses = {
                k: v for k, v in ((room.capture_context or {}).get('finance_analyses') or {}).items()
                if isinstance(v, dict) and v.get('expires', 0) > now_ts
            }
            analyses[month_key] = {**snap, 'expires': now_ts + 900}
            # Keep at most 3 recent months in capture_context JSON to prevent unbounded growth.
            if len(analyses) > 3:
                for old_key in sorted(analyses.keys())[:-3]:
                    analyses.pop(old_key, None)
            new_ctx['finance_analyses'] = analyses
        room.capture_context = new_ctx

    refs = {str((r['type'], r.get('filters', {}), r.get('label', ''))): r for r in [*previous_refs, *getattr(job, '_finance_refs', [])]}
    job._finance_refs = list(refs.values())[-24:]

    def _collect_verified_numbers(payload_dict):
        found = set()
        def visit(obj):
            if isinstance(obj, dict):
                for k, v in obj.items():
                    if k.endswith('_satang') and isinstance(v, int) and not isinstance(v, bool):
                        found.add(str((Decimal(v) / Decimal('100')).quantize(Decimal('0.01'))))
                    elif isinstance(v, (dict, list)):
                        visit(v)
                    elif k in ('amount', 'spent', 'planned', 'remaining') and isinstance(v, int) and not isinstance(v, bool):
                        found.add(str((Decimal(v) / Decimal('100')).quantize(Decimal('0.01'))))
            elif isinstance(obj, list):
                for item in obj:
                    visit(item)
        visit(payload_dict)
        return sorted(found)

    verified_numbers = _collect_verified_numbers(extra_payload)
    evidence = dict(facts=facts, scope=scope_text, fallback=fallback_text, purpose=value.purpose, verified_numbers=verified_numbers)
    remember(job, evidence)
    result = dict(
        source='ledger_backend',
        dataset_id=job._direct_evidence['latest'] + 1,
        resource=value.resource,
        scope=scope_text,
        facts=facts,
        purpose=value.purpose,
        **extra_payload,
    )
    cache[cache_key] = (result, evidence, read_context(room))
    if value.purpose == 'context':
        restore_context(room, context_before)
    return result


def fallback(job):
    data = getattr(job, '_direct_evidence', None)
    if not data or data['actor'] != identity(job):
        raise Invalidated('membership_revoked')
    primary = [d for d in data['datasets'] if d.get('purpose', 'answer') == 'answer']
    if not primary:
        primary = data['datasets']
    if not primary:
        return 'ยังไม่มีข้อมูลตรงช่วงที่ถามค่ะ'
    return '\n\n'.join(d['fallback'] for d in primary)[:16000]


NUMBER = re.compile(r'[-+]?\d[\d,]*(?:\.\d+)?')
DIGITS = str.maketrans('๐๑๒๓๔๕๖๗๘๙', '0123456789')
QUANTITIES = {
    'assets', 'liabilities', 'net', 'income', 'expense', 'amount', 'count', 'planned', 'spent', 'remaining',
    'daily_average', 'transaction_average', 'previous_amount', 'delta', 'change_percent', 'highest_amount',
    'lowest_amount', 'savings_rate', 'over_count', 'unbudgeted_expense', 'previous_expense',
}


def quantity(key):
    return key in QUANTITIES or key.endswith(
        ('_amount', '_balance', '_balance_satang', '_assets_satang', '_liabilities_satang', '_net_satang', '_target', '_saved', '_spent', '_remaining', '_planned')
    )


_CURRENCY_RE = re.compile(
    r'(?:฿\s*([-+]?[0-9][0-9,]*(?:\.[0-9]{1,2})?))|(?:([-+]?[0-9][0-9,]*(?:\.[0-9]{1,2})?)\s*(?:บาท|THB\b))',
    re.I,
)


def _to_dec(raw):
    try:
        return Decimal(str(raw).replace(',', '')).quantize(Decimal('0.01'))
    except Exception:
        return None


def _allowed_baht_values(job, data):
    allowed = set()
    def add_val(v):
        d = _to_dec(v)
        if d is not None:
            allowed.add(d)
            allowed.add(abs(d))
    for ds in data.get('datasets', []):
        for key, val in ds.get('facts', {}).items():
            if isinstance(val, str):
                text = val.translate(DIGITS)
                for m in NUMBER.finditer(text):
                    add_val(m.group(0))
                    if key.endswith('_satang'):
                        d = _to_dec(m.group(0))
                        if d is not None:
                            add_val(d / Decimal('100'))
            elif isinstance(val, (int, float)) and not isinstance(val, bool):
                if key.endswith('_satang'):
                    add_val(Decimal(str(val)) / Decimal('100'))
                else:
                    add_val(val)
        for v in ds.get('verified_numbers', []):
            add_val(v)
    for v in getattr(job, '_calc_values', ()):
        add_val(v)
    user_text = (getattr(job, 'payload', None) or {}).get('text', '').translate(DIGITS)
    for m in NUMBER.finditer(user_text):
        add_val(m.group(0))
    return allowed


class ProseValidationError(ValueError):
    """Structured prose validation error so runtime can give targeted repair feedback."""
    def __init__(self, code, offending=None, reason=''):
        self.code = code
        self.offending = list(offending or [])
        self.reason = reason
        super().__init__(code)


_ADVISORY_CUE_RE = re.compile(
    r'แนะนำ|ลอง(?:ตั้ง|เก็บ|ลด|แบ่ง|ออม|ปรับ|กัน|คุม)|เป้าหมาย|ควร(?:เก็บ|ออม|ตั้ง|ลด|เหลือ|มี|สำรอง|กัน|คุม)|'
    r'สมมติ|เช่น|ตัวอย่าง|หาก(?:เก็บ|ออม|ลด|ตั้ง|ใช้|แบ่ง)|ถ้า(?:เก็บ|ออม|ลด|ตั้ง|ใช้|แบ่ง)|'
    r'ตั้งงบ(?:ไว้|ประมาณ|ใหม่|ที่)?|งบที่แนะนำ|ออม(?:เพิ่ม|เดือนละ|วันละ)|เก็บ(?:เพิ่ม|เดือนละ|วันละ)|'
    r'สำรอง(?:ฉุกเฉิน)?(?:ควร|ไว้|ประมาณ)?|เผื่อไว้|แบ่ง(?:เก็บ|ออม|ใช้)|จำกัด(?:ไว้|ไม่เกิน)|'
    r'ไม่ควรเกิน|เพดาน(?:ที่)?แนะนำ|แนวทาง|แผนการ|งบประมาณที่ควร|'
    r'\b(?:target|suggest(?:ed)?|recommend(?:ed)?|example|hypothetical|aim\s+for|set\s+a\s+budget|try\s+saving)\b',
    re.I,
)
_LEDGER_METRIC_RE = re.compile(
    r'สินทรัพย์(?:รวม)?|หนี้สิน(?:รวม)?|หนี้รวม|ยอดสุทธิ|สุทธิ|รายรับ(?:รวม|เดือนนี้|ช่วงนี้)?|รายได้รวม|'
    r'รายจ่าย(?:รวม|เดือนนี้|ช่วงนี้)?|ใช้จ่าย(?:รวม|ไป)?|ยอดใช้จ่าย|จ่ายไป|งบที่ตั้ง(?:ไว้)?|วงเงินรวม|'
    r'งบคงเหลือ|เหลืองบ|เฉลี่ยต่อวัน|เฉลี่ยวันละ|เฉลี่ยต่อรายการ|ยอดสะสม|ยอดคงเหลือ|'
    r'\b(?:assets?|liabilities|net\s+worth|income|expense|spent|planned|remaining|daily\s+average)\b',
    re.I,
)


def _satang_trap_values(data, allowed):
    """Detect raw 100x satang values (e.g. 12,000 baht for a 120.00 baht fact) that are not genuine baht values."""
    traps = set()
    for ds in data.get('datasets', []):
        for key, val in ds.get('facts', {}).items():
            if isinstance(val, str):
                text = val.translate(DIGITS)
                for m in NUMBER.finditer(text):
                    d = _to_dec(m.group(0))
                    if d is not None and abs(d) >= Decimal('1.00'):
                        raw_satang = (abs(d) * Decimal('100')).quantize(Decimal('0.01'))
                        if raw_satang not in allowed:
                            traps.add(raw_satang)
        for v in ds.get('verified_numbers', []):
            d = _to_dec(v)
            if d is not None and abs(d) >= Decimal('1.00'):
                raw_satang = (abs(d) * Decimal('100')).quantize(Decimal('0.01'))
                if raw_satang not in allowed:
                    traps.add(raw_satang)
    return traps


def _entity_labels(data):
    labels = []
    for ds in data.get('datasets', []):
        for key, val in ds.get('facts', {}).items():
            if key.endswith(('_name', '_description')) and isinstance(val, str) and len(val.strip()) >= 2:
                labels.append(val.strip())
    return labels


def _is_close_rounded(dec, allowed):
    target = abs(dec)
    return any(abs(target - abs(a)) <= Decimal('1.00') for a in allowed)


def natural(job, text, strict_numbers=False):
    """Profile-aware Tiered Trust prose gate.

    - Standard mode (strict_numbers=False): allow natural commentary, derived math, and ratios;
      hard-block actor mismatch, false write claims, phantom reviews, and external URLs.
    - Compact mode (strict_numbers=True): Smart Guardrail tailored for small local models
      (e.g. gemma4:e4b, qwen3.5:9b) — blocks 100x satang-unit mistakes and wrong anchored
      ledger claims (balances/income/expense/net/accounts), while allowing advisory/target/
      hypothetical baht figures and rounded presentation so financial advice works reliably.
    """
    data = getattr(job, '_direct_evidence', None)
    if not data or data['actor'] != identity(job):
        raise Invalidated('membership_revoked')
    from .assistant_contract import claims_review
    value = visible(text).strip()
    if claims_review(value):
        raise ProseValidationError('unprepared_review', reason='claims_review')
    if not value or len(value) > 12000:
        raise ProseValidationError('unverified_answer', reason='empty_or_too_long')
    if claims_execution(value):
        raise ProseValidationError('unverified_answer', reason='claims_execution')
    if re.search(r'(?:https?:)?//|javascript:|data:text/html', value, re.I):
        raise ProseValidationError('unverified_answer', reason='external_url')
    if '{{' in value:
        facts = {f'd{i}_{k}': v for i, d in enumerate(data['datasets'], 1) for k, v in d['facts'].items()}
        latest = data['datasets'][-1]['facts']
        available = {**latest, **facts}
        value = re.sub(r'\{\{([a-z][a-z0-9_]*)\}\}', lambda m: str(available[m[1]]) if m[1] in available else m[0], value)
    if strict_numbers:
        from .assistant_grounding import local_context
        allowed = _allowed_baht_values(job, data)
        satang_traps = _satang_trap_values(data, allowed)
        entities = _entity_labels(data)
        norm = value.translate(DIGITS)
        bad_satang = []
        bad_ledger = []
        for match in _CURRENCY_RE.finditer(norm):
            raw_num = match.group(1) or match.group(2)
            dec = _to_dec(raw_num)
            if dec is None:
                continue
            if dec in allowed or abs(dec) in allowed:
                continue
            if abs(dec) in satang_traps:
                bad_satang.append(raw_num)
                continue
            ctx = local_context(norm, match)
            if _ADVISORY_CUE_RE.search(ctx):
                continue
            anchored = bool(_LEDGER_METRIC_RE.search(ctx)) or any(label in ctx for label in entities)
            if anchored and not _is_close_rounded(dec, allowed):
                bad_ledger.append(raw_num)
        if bad_satang:
            raise ProseValidationError('unverified_amount', offending=bad_satang[:5], reason='satang_confusion')
        if bad_ledger:
            raise ProseValidationError('unverified_amount', offending=bad_ledger[:5], reason='ledger_mismatch')
    answering = [d for d in data['datasets'] if d.get('purpose', 'answer') == 'answer']
    latest_scope = answering[-1].get('scope', '') if answering else ''
    if latest_scope and (' ถึง ' in latest_scope or 'ค้นคำ ' in latest_scope) and latest_scope not in value:
        value = f'{value}\n\n_ขอบเขตข้อมูล: {latest_scope}_'
    return value


def remember_lookup(job, result):
    """Record verified facts from scoped workspace_backend lookups."""
    if result.get('error') or result.get('source') not in ('workspace_backend', 'ledger_backend'):
        return
    from .assistant_render import clean, money
    facts = {}
    lines = []
    resources = []
    for group in result.get('results', [result]):
        resource = group.get('resource', 'transactions')
        resources.append(resource)
        if resource == 'preferences':
            facts['preferences_enabled'] = 'เปิด' if group.get('enabled') else 'ปิด'
            lines.append('ความจำส่วนตัว: ' + facts['preferences_enabled'])
            for kind in ('expense', 'income'):
                label = (group.get(kind + '_account') or {}).get('name') or 'ยังไม่ได้เลือก'
                facts['preferences_' + kind + '_account_name'] = label
                lines.append(('บัญชีเริ่มต้นรายจ่าย' if kind == 'expense' else 'บัญชีเริ่มต้นรายรับ') + ': ' + label)
        summary = group.get('summary', {})
        for key in ('assets_satang', 'liabilities_satang', 'net_satang'):
            if type(summary.get(key)) is int:
                facts[resource + '_' + key] = money(summary[key]) + ' บาท'
        if summary and type(summary.get('net_satang')) is int:
            lines.append(
                f"ยอดคงเหลือ — สินทรัพย์รวม ฿{money(summary.get('assets_satang', 0))} · "
                f"หนี้สินรวม ฿{money(summary.get('liabilities_satang', 0))} · "
                f"ยอดสุทธิ ฿{money(summary['net_satang'])}"
            )
        for i, item in enumerate(group.get('items', [])[:20]):
            label = clean(item.get('name') or item.get('description') or item.get('account_name') or '')
            facts[f'{resource}_{i}_name'] = label
            values = []
            for key in ('amount', 'balance_satang', 'target', 'saved', 'allocated', 'spent', 'remaining'):
                if type(item.get(key)) is int:
                    val_str = money(item[key]) + ' บาท'
                    facts[f'{resource}_{i}_{key}'] = val_str
                    values.append(val_str)
            for key in ('occurred_on', 'due_on', 'next_on', 'month', 'status'):
                if item.get(key):
                    facts[f'{resource}_{i}_{key}'] = str(item[key])
            lines.append(label + (' · ' + ' / '.join(values) if values else ''))
        if group.get('has_more'):
            lines.append('ยังมีข้อมูลหน้าถัดไป')
    if facts:
        remember(job, dict(facts=facts, scope='ข้อมูลพื้นที่ · ' + ' / '.join(resources), fallback='\n'.join(lines)[:8000], purpose='answer'))
        return dict(dataset_id=job._direct_evidence['latest'] + 1, facts=facts)
