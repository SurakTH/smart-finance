"""AI Inbox proposal actions and CSV Statement reconciliation tools.

All proposal confirmations/rejections go through human-confirmed ChatAction drafts.
Statement reconciliation is strictly read-only with workspace authorization.
"""
from datetime import date
from decimal import Decimal
import json
from typing import Literal
from uuid import UUID, uuid4
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select
from .ledger import get_scoped, post
from .models import Account, Entry, Proposal, RecurringOccurrence, StatementImport, Workspace, now
from .reporting import today
from .schemas import TransactionInput


class InboxActionItem(BaseModel):
    model_config = ConfigDict(extra='forbid')
    proposal_id: UUID
    action: Literal['confirm', 'reject']
    account: str | None = Field(default=None, min_length=1, max_length=100)
    account_id: UUID | None = None
    category: str | None = Field(default=None, min_length=1, max_length=100)
    category_id: UUID | None = None
    description: str | None = Field(default=None, min_length=1, max_length=300)
    amount: int | None = Field(default=None, strict=True, gt=0, le=100_000_000_000)
    occurred_on: date | None = None


class InboxActionPlan(BaseModel):
    model_config = ConfigDict(extra='forbid')
    items: list[InboxActionItem] = Field(min_length=1, max_length=10)


class StatementReconcileQuery(BaseModel):
    model_config = ConfigDict(extra='forbid')
    import_id: UUID | None = None
    account: str | None = Field(default=None, min_length=1, max_length=100)
    account_id: UUID | None = None
    limit: int = Field(default=20, ge=1, le=50, strict=True)


def inbox_tool():
    return {
        'type': 'function',
        'function': {
            'name': 'prepare_inbox_action',
            'description': 'Prepare a human-confirmed review to confirm or reject 1-10 pending AI Inbox proposals (from lookup_workspace inbox_proposals). Never executes directly. For confirm, supply account/category if not already attached to the recurring proposal.',
            'parameters': InboxActionPlan.model_json_schema(),
        },
    }


def reconcile_tool():
    return {
        'type': 'function',
        'function': {
            'name': 'reconcile_statement',
            'description': 'Read-only inspection of a CSV StatementImport batch (or the latest batch for an account): returns unmatched/new rows, possible/already-imported duplicates, invalid rows, ledger opening/incoming/outgoing/closing balance reconciliation for the statement date range, and suggested categories.',
            'parameters': StatementReconcileQuery.model_json_schema(),
        },
    }


def _resolve_account(db, wid, name, identifier, kinds):
    from sqlalchemy import func
    if identifier is not None:
        acc = get_scoped(db, Account, wid, str(identifier))
        if acc.kind not in kinds:
            raise ValueError('account kind mismatch')
        return acc
    if name:
        rows = list(db.scalars(select(Account).where(Account.workspace_id == wid, Account.kind.in_(kinds), func.lower(Account.name) == name.strip().lower()).limit(2)))
        if len(rows) != 1:
            raise ValueError('unknown or ambiguous account')
        return rows[0]
    return None


def _money(n: int) -> str:
    return f'฿{Decimal(n) / 100:,.2f}'


def resolve_inbox_action(db, c, user_id, raw: str) -> str:
    from .chat_actions import prepare_review, summary
    from .assistant_preferences import defaults
    try:
        plan = InboxActionPlan.model_validate_json(raw)
        steps = []
        reviews = []
        seen = set()
        for item in plan.items:
            pid = str(item.proposal_id)
            if pid in seen:
                raise ValueError('duplicate proposal')
            seen.add(pid)
            proposal = get_scoped(db, Proposal, c.workspace_id, pid)
            if proposal.status != 'pending':
                raise ValueError('proposal not pending')
            occ = db.scalar(select(RecurringOccurrence).where(RecurringOccurrence.workspace_id == c.workspace_id, RecurringOccurrence.proposal_id == pid))
            if item.action == 'reject':
                steps.append(dict(action='reject', proposal_id=pid, description=proposal.description, amount=proposal.amount, kind=proposal.kind))
                amt = _money(proposal.amount) if proposal.amount else 'ยังไม่ระบุยอด'
                reviews.append(f'ปฏิเสธข้อเสนอ Inbox · {proposal.description} ({amt})')
            else:
                kind = proposal.kind if proposal.kind in ('income', 'expense') else 'expense'
                desc = (item.description or proposal.description or '').strip()
                amt_val = item.amount if item.amount is not None else proposal.amount
                if not amt_val or amt_val <= 0:
                    return f'ข้อเสนอ "{desc}" ยังไม่มีจำนวนเงินค่ะ กรุณาระบุยอดเงินก่อนยืนยัน ยังไม่ได้บันทึก'
                occ_date = item.occurred_on or (date.fromisoformat(occ.scheduled_on) if occ else None) or (date.fromisoformat(proposal.receipt['occurred_on']) if (proposal.receipt or {}).get('occurred_on') else today())
                default_acc, default_cat = defaults(db, c.workspace_id, user_id, kind, desc)
                wallet_kinds = ('asset', 'liability') if kind == 'expense' else ('asset',)
                wallet = _resolve_account(db, c.workspace_id, item.account, item.account_id or (UUID(occ.account_id) if occ and occ.account_id else None), wallet_kinds) or default_acc
                category = _resolve_account(db, c.workspace_id, item.category, item.category_id or (UUID(occ.category_id) if occ and occ.category_id else None), (kind,)) or default_cat
                if not wallet:
                    return f'ข้อเสนอ "{desc}" ยังไม่ได้เลือกบัญชีค่ะ ช่วยระบุชื่อบัญชีที่จะใช้ ยังไม่ได้บันทึก'
                if not category:
                    return f'ข้อเสนอ "{desc}" ยังไม่ได้เลือกหมวดหมู่ค่ะ ช่วยระบุหมวดหมู่ ยังไม่ได้บันทึก'
                tx = TransactionInput(
                    kind=kind,
                    description=desc,
                    amount=amt_val,
                    account_id=wallet.id,
                    category_id=category.id,
                    occurred_on=occ_date,
                    idempotency_key=uuid4(),
                ).model_dump(mode='json')
                after = summary(db, c.workspace_id, tx)
                steps.append(dict(action='confirm', proposal_id=pid, transaction=tx, after=after, attachment_id=proposal.attachment_id))
                reviews.append('ยืนยันข้อเสนอ Inbox → บันทึกรายการ:\n' + after)
        payload = dict(type='inbox_action', steps=steps, after='\n\n'.join(f'{i + 1}. {r}' for i, r in enumerate(reviews)))
        return prepare_review(db, c, user_id, payload)
    except (ValidationError, ValueError, HTTPException):
        return 'ยังเตรียมคำสั่งจัดการ AI Inbox ไม่ได้ค่ะ กรุณาตรวจรหัสข้อเสนอ บัญชี และหมวดหมู่ให้ครบก่อน ยังไม่ได้เปลี่ยนข้อมูล'


def apply_inbox_action(db, c, user_id, action) -> str:
    """Atomically apply confirmed AI Inbox actions under workspace lock."""
    db.scalar(select(Workspace).where(Workspace.id == c.workspace_id).with_for_update())
    p = action.payload
    steps = p.get('steps', [])
    # Verify all proposals are still pending before any mutation.
    proposals = {}
    for step in steps:
        prop = db.scalar(select(Proposal).where(Proposal.id == step['proposal_id'], Proposal.workspace_id == c.workspace_id).with_for_update())
        if not prop or prop.status != 'pending':
            action.status = 'conflict'
            return 'ข้อเสนอใน AI Inbox บางรายการถูกจัดการไปแล้วค่ะ ยังไม่ทำรายการ กรุณาตรวจ Inbox ใหม่'
        if step['action'] == 'confirm' and prop.attachment_id:
            if db.scalar(select(Proposal.id).where(Proposal.workspace_id == c.workspace_id, Proposal.attachment_id == prop.attachment_id, Proposal.status == 'confirmed').limit(1)):
                action.status = 'conflict'
                return 'รูปในข้อเสนอนี้ถูกบันทึกไปแล้วค่ะ ไม่บันทึกซ้ำ'
        proposals[step['proposal_id']] = prop
    confirmed_count = 0
    rejected_count = 0
    last_entry_id = None
    for step in steps:
        prop = proposals[step['proposal_id']]
        if step['action'] == 'reject':
            prop.status = 'rejected'
            rejected_count += 1
        else:
            entry = post(db, c.workspace_id, user_id, TransactionInput(**step['transaction']))
            prop.status = 'confirmed'
            prop.entry_id = entry.id
            last_entry_id = entry.id
            confirmed_count += 1
    action.status = 'confirmed'
    if last_entry_id:
        action.entry_id = last_entry_id
        c.capture_context = {**(c.capture_context or {}), 'last_entry_id': last_entry_id}
    db.flush()
    parts = []
    if confirmed_count:
        parts.append(f'ยืนยันบันทึก {confirmed_count} รายการ')
    if rejected_count:
        parts.append(f'ปฏิเสธ {rejected_count} รายการ')
    return 'จัดการ AI Inbox เรียบร้อยแล้ว (' + ', '.join(parts) + ')\n\n' + p['after']


def reconcile(db, room, job, raw: str) -> dict:
    from .statement_imports import duplicate as check_dup, reconciliation as ledger_reconcile
    from .assistant_preferences import defaults
    try:
        q = StatementReconcileQuery.model_validate_json(raw)
        wid = room.workspace_id
        batch = None
        if q.import_id:
            batch = db.scalar(select(StatementImport).where(StatementImport.id == str(q.import_id), StatementImport.workspace_id == wid, StatementImport.user_id == room.user_id))
        else:
            stmt = select(StatementImport).where(StatementImport.workspace_id == wid, StatementImport.user_id == room.user_id)
            if q.account_id or q.account:
                acc = _resolve_account(db, wid, q.account, q.account_id, ('asset',))
                if not acc:
                    raise ValueError('account not found')
                stmt = stmt.where(StatementImport.account_id == acc.id)
            batch = db.scalar(stmt.order_by(StatementImport.created_at.desc(), StatementImport.id).limit(1))
        if not batch:
            return dict(source='statement_backend', found=False, message='ยังไม่มีชุดนำเข้า Statement CSV ในพื้นที่นี้ค่ะ อัปโหลดไฟล์ได้ที่หน้า นำเข้า Statement')
        account = get_scoped(db, Account, wid, batch.account_id)
        categories = {a.id: a.name for a in db.scalars(select(Account).where(Account.workspace_id == wid, Account.kind.in_(('income', 'expense'))))}
        rows = batch.rows or []
        counts = dict(new=0, possible=0, imported=0, invalid=0)
        unmatched = []
        duplicates = []
        errors = []
        valid_dates = []
        statement_in = 0
        statement_out = 0
        for row in rows:
            status = check_dup(db, wid, batch.account_id, row)
            counts[status] = counts.get(status, 0) + 1
            if row.get('occurred_on'):
                valid_dates.append(row['occurred_on'])
            if not row.get('error'):
                if row.get('kind') == 'income':
                    statement_in += int(row.get('amount') or 0)
                elif row.get('kind') == 'expense':
                    statement_out += int(row.get('amount') or 0)
            suggested_cat_name = categories.get(row.get('category_id'))
            if not suggested_cat_name and not row.get('error'):
                _, pref_cat = defaults(db, wid, room.user_id, row.get('kind', 'expense'), row.get('description', ''))
                if pref_cat:
                    suggested_cat_name = pref_cat.name
            summary_row = dict(
                line=row.get('line'),
                occurred_on=row.get('occurred_on'),
                kind=row.get('kind'),
                description=row.get('description'),
                amount_baht=f"{Decimal(row['amount']) / 100:,.2f}" if isinstance(row.get('amount'), int) else None,
                status=status,
                suggested_category=suggested_cat_name,
            )
            if status == 'new' and len(unmatched) < q.limit:
                unmatched.append(summary_row)
            elif status == 'possible' and len(duplicates) < q.limit:
                duplicates.append(summary_row)
            elif status == 'invalid' and len(errors) < q.limit:
                summary_row['error'] = row.get('error')
                errors.append(summary_row)
        ledger_recon = None
        if valid_dates:
            start_d = date.fromisoformat(min(valid_dates))
            end_d = date.fromisoformat(max(valid_dates))
            from types import SimpleNamespace
            recon = ledger_reconcile(wid, account.id, start_d, end_d, SimpleNamespace(user_id=room.user_id), db)
            ledger_recon = dict(
                start=start_d.isoformat(),
                end=end_d.isoformat(),
                ledger_opening_baht=f"{Decimal(recon['opening']) / 100:,.2f}",
                ledger_incoming_baht=f"{Decimal(recon['incoming']) / 100:,.2f}",
                ledger_outgoing_baht=f"{Decimal(recon['outgoing']) / 100:,.2f}",
                ledger_closing_baht=f"{Decimal(recon['closing']) / 100:,.2f}",
                statement_incoming_baht=f"{Decimal(statement_in) / 100:,.2f}",
                statement_outgoing_baht=f"{Decimal(statement_out) / 100:,.2f}",
                incoming_diff_baht=f"{Decimal(statement_in - recon['incoming']) / 100:,.2f}",
                outgoing_diff_baht=f"{Decimal(statement_out - recon['outgoing']) / 100:,.2f}",
            )
        refs = list(getattr(job, '_finance_refs', []))
        refs.append(dict(type='statement', label=f'Statement · {account.name}', filters={'import_id': batch.id, 'account_id': account.id}))
        job._finance_refs = refs[-24:]
        return dict(
            source='statement_backend',
            found=True,
            import_id=batch.id,
            account=dict(id=account.id, name=account.name),
            confirmed=bool(batch.confirmed_digest),
            total_rows=len(rows),
            counts=counts,
            reconciliation=ledger_recon,
            unmatched_rows=unmatched,
            possible_duplicates=duplicates,
            invalid_rows=errors,
        )
    except (ValidationError, ValueError, HTTPException) as exc:
        from .tool_arguments import issues
        return dict(error='invalid_statement_query', issues=issues(exc) if isinstance(exc, ValidationError) else [], message='ตรวจสอบชุดนำเข้า Statement ไม่สำเร็จ กรุณาระบุชื่อบัญชีเงินหรือรหัสชุดนำเข้าในพื้นที่นี้')
