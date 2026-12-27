"""Instant SQL slash commands and interactive inline-card renderers for Telegram."""
from datetime import date, timedelta
from uuid import uuid4
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import func, select
from .budgets import budget_report
from .chat_stop import signal_stop
from .ledger import account_balances, get_scoped, post
from .models import (
    Account,
    ChatGeneration,
    Job,
    Membership,
    Proposal,
    RecurringOccurrence,
    TelegramLink,
    Workspace,
)
from .reporting import monthly_report, period_summary, today, transaction_report
from .schemas import TransactionInput
from .telegram_format import escape_html, money_thb, progress_bar, public_web_url

BOT_COMMANDS: list[tuple[str, str]] = [
    ('menu', 'เมนูหลักและทางลัดการเงิน'),
    ('balance', 'ดูยอดเงินคงเหลือทุกบัญชี'),
    ('summary', 'สรุปรายรับ-รายจ่ายวันนี้และเดือนนี้'),
    ('budget', 'ตรวจสอบงบประมาณเดือนนี้'),
    ('recent', 'ดูรายการล่าสุด'),
    ('inbox', 'ตรวจและอนุมัติรายการใน AI Inbox'),
    ('workspace', 'สลับพื้นที่ทำงาน (Workspace)'),
    ('new', 'เริ่มบทสนทนา AI ใหม่'),
    ('stop', 'หยุดคำตอบ AI ที่กำลังคิดอยู่'),
    ('help', 'วิธีใช้งานและตัวอย่างคำสั่ง'),
    ('unlink', 'ยกเลิกการเชื่อมต่อ Telegram'),
]

_KIND_ICONS = {
    'expense': '🔴',
    'income': '🟢',
    'transfer': '🔵',
    'card_payment': '💳',
    'opening': '🏁',
}

_KIND_LABELS = {
    'expense': 'รายจ่าย',
    'income': 'รายรับ',
    'transfer': 'โอนเงิน',
    'card_payment': 'จ่ายบัตร',
    'opening': 'ยอดยกมา',
}


def _workspace_name(db, wid: str) -> str:
    ws = db.get(Workspace, wid)
    return escape_html(ws.name if ws else 'Smart Finance')


def _pending_inbox_count(db, wid: str) -> int:
    return int(
        db.scalar(
            select(func.count(Proposal.id)).where(
                Proposal.workspace_id == wid,
                Proposal.status == 'pending',
            )
        )
        or 0
    )


def _nav_button(label: str, data: str) -> dict:
    return {'text': label, 'callback_data': data}


def _web_button(label: str, path: str) -> dict | None:
    url = public_web_url(path)
    return {'text': label, 'url': url} if url else None


def render_menu(db, link) -> tuple[str, list[list[dict]]]:
    wid = link.workspace_id
    ws_name = _workspace_name(db, wid)
    balances = account_balances(db, wid)
    assets = sum(a['balance'] for a in balances if a['kind'] == 'asset')
    liabilities = sum(a['balance'] for a in balances if a['kind'] == 'liability')
    net_worth = assets - liabilities
    inbox_count = _pending_inbox_count(db, wid)

    lines = [
        f'✨ <b>Smart Finance</b> · {ws_name}',
        '',
        f'💎 ยอดสุทธิ: <b>{money_thb(net_worth)}</b>',
        f'💰 สินทรัพย์: {money_thb(assets)} · หนี้สิน: {money_thb(liabilities)}',
    ]
    if inbox_count:
        lines.append(f'📥 AI Inbox รอตรวจ: <b>{inbox_count}</b> รายการ')
    lines.extend([
        '',
        'เลือกเมนูด่วนด้านล่าง หรือพิมพ์คุย / ส่งรูปสลิปได้เลยค่ะ',
    ])

    inbox_label = f'📥 Inbox ({inbox_count})' if inbox_count else '📥 AI Inbox'
    buttons = [
        [_nav_button('💰 ยอดเงิน', 'cb:nav:balance'), _nav_button('📊 สรุปวันนี้', 'cb:nav:summary:today')],
        [_nav_button('📆 สรุปเดือนนี้', 'cb:nav:summary:month'), _nav_button('🎯 งบประมาณ', 'cb:nav:budget')],
        [_nav_button('🧾 รายการล่าสุด', 'cb:nav:recent:1'), _nav_button(inbox_label, 'cb:nav:inbox:0')],
        [_nav_button('🔄 สลับพื้นที่', 'cb:nav:workspace'), _nav_button('✨ แชทใหม่', 'cb:nav:new')],
    ]
    web_btn = _web_button('🌐 เปิดหน้าเว็บ', '/')
    if web_btn:
        buttons.append([web_btn])
    return '\n'.join(lines), buttons


def render_balance(db, link) -> tuple[str, list[list[dict]]]:
    wid = link.workspace_id
    ws_name = _workspace_name(db, wid)
    balances = account_balances(db, wid)
    assets = [a for a in balances if a['kind'] == 'asset']
    liabilities = [a for a in balances if a['kind'] == 'liability']
    total_assets = sum(a['balance'] for a in assets)
    total_liab = sum(a['balance'] for a in liabilities)
    net_worth = total_assets - total_liab

    lines = [f'💰 <b>ยอดเงินคงเหลือ</b> · {ws_name}', '']
    lines.append(f'<b>สินทรัพย์</b> ({money_thb(total_assets)})')
    if assets:
        for acc in assets[:25]:
            lines.append(f'• {escape_html(acc["name"][:48])}: <b>{money_thb(acc["balance"])}</b>')
        if len(assets) > 25:
            lines.append(f'<i>… และอีก {len(assets) - 25} บัญชี (ยอดรวมคำนวณครบแล้ว)</i>')
    else:
        lines.append('• <i>ยังไม่มีบัญชีสินทรัพย์</i>')

    if liabilities:
        lines.extend(['', f'<b>หนี้สิน</b> ({money_thb(total_liab)})'])
        for acc in liabilities[:15]:
            lines.append(f'• {escape_html(acc["name"][:48])}: <b>{money_thb(acc["balance"])}</b>')
        if len(liabilities) > 15:
            lines.append(f'<i>… และอีก {len(liabilities) - 15} บัญชี</i>')

    lines.extend([
        '',
        f'💎 <b>ยอดสุทธิ: {money_thb(net_worth)}</b>',
    ])
    buttons = [
        [_nav_button('🔄 รีเฟรช', 'cb:nav:balance'), _nav_button('📆 สรุปเดือนนี้', 'cb:nav:summary:month')],
        [_nav_button('◀ เมนูหลัก', 'cb:nav:menu')],
    ]
    return '\n'.join(lines), buttons


def render_summary(db, link, scope: str = 'today') -> tuple[str, list[list[dict]]]:
    wid = link.workspace_id
    ws_name = _workspace_name(db, wid)
    now_day = today()

    if scope == 'month':
        month = now_day.strftime('%Y-%m')
        rep = monthly_report(db, wid, month)
        prev = rep['previous']
        diff_exp = rep['expense'] - prev['expense']
        diff_label = (
            f'เพิ่มขึ้น {money_thb(diff_exp)}' if diff_exp > 0
            else f'ลดลง {money_thb(abs(diff_exp))}' if diff_exp < 0
            else 'เท่ากับเดือนก่อน'
        )
        lines = [
            f'📆 <b>สรุปเดือน {month}</b> · {ws_name}',
            '',
            f'🟢 รายรับ: <b>{money_thb(rep["income"])}</b>',
            f'🔴 รายจ่าย: <b>{money_thb(rep["expense"])}</b>',
            f'⚖️ สุทธิ: <b>{money_thb(rep["net"], signed=True)}</b> ({rep["count"]} รายการ)',
            f'<i>เทียบเดือนก่อน: รายจ่าย{diff_label}</i>',
        ]
        cats = rep['categories'][:5]
        if cats:
            lines.extend(['', '<b>Top หมวดรายจ่าย</b>'])
            for c in cats:
                pct = (c['amount'] * 100 // rep['expense']) if rep['expense'] else 0
                lines.append(f'• {escape_html(c["name"])}: <b>{money_thb(c["amount"])}</b> ({pct}%)')
    else:
        yesterday = now_day - timedelta(days=1)
        cur = period_summary(db, wid, now_day, now_day)
        prev = period_summary(db, wid, yesterday, yesterday)
        diff_exp = cur['expense'] - prev['expense']
        diff_label = (
            f'มากกว่าเมื่อวาน {money_thb(diff_exp)}' if diff_exp > 0
            else f'น้อยกว่าเมื่อวาน {money_thb(abs(diff_exp))}' if diff_exp < 0
            else 'เท่ากับเมื่อวาน'
        )
        lines = [
            f'📊 <b>สรุปวันนี้ ({now_day.isoformat()})</b> · {ws_name}',
            '',
            f'🟢 รายรับ: <b>{money_thb(cur["income"])}</b>',
            f'🔴 รายจ่าย: <b>{money_thb(cur["expense"])}</b>',
            f'⚖️ สุทธิ: <b>{money_thb(cur["net"], signed=True)}</b> ({cur["count"]} รายการ)',
            f'<i>เทียบเมื่อวาน: {diff_label}</i>',
        ]
        cats = cur['categories'][:5]
        if cats:
            lines.extend(['', '<b>หมวดที่ใช้จ่ายวันนี้</b>'])
            for c in cats:
                lines.append(f'• {escape_html(c["name"])}: <b>{money_thb(c["amount"])}</b>')

    buttons = [
        [_nav_button('📅 วันนี้', 'cb:nav:summary:today'), _nav_button('📆 เดือนนี้', 'cb:nav:summary:month')],
        [_nav_button('🎯 งบประมาณ', 'cb:nav:budget'), _nav_button('◀ เมนูหลัก', 'cb:nav:menu')],
    ]
    return '\n'.join(lines), buttons


def render_budget(db, link) -> tuple[str, list[list[dict]]]:
    wid = link.workspace_id
    ws_name = _workspace_name(db, wid)
    month = today().strftime('%Y-%m')
    rep = budget_report(db, wid, month)
    lines = [f'🎯 <b>งบประมาณเดือน {month}</b> · {ws_name}', '']
    if not rep['items']:
        lines.append('<i>ยังไม่ได้ตั้งงบประมาณในเดือนนี้ค่ะ ตั้งผ่านเว็บหรือสั่งในแชทได้เลย</i>')
    else:
        overall_pct = (rep['spent'] * 100 // rep['planned']) if rep['planned'] else 0
        lines.extend([
            f'รวมใช้ไป: <b>{money_thb(rep["spent"])}</b> / {money_thb(rep["planned"])}',
            progress_bar(overall_pct),
            f'คงเหลือ: <b>{money_thb(rep["remaining"], signed=True)}</b>',
            '',
        ])
        for item in rep['items'][:12]:
            name_short = item['name'][:48] + ('…' if len(item['name']) > 48 else '')
            lines.append(
                f'<b>{escape_html(name_short)}</b>\n'
                f'{progress_bar(item["percent"])} · {money_thb(item["spent"])} / {money_thb(item["amount"])}'
            )
        if rep['unbudgeted_expense'] > 0:
            lines.extend(['', f'<i>รายจ่ายนอกงบ: {money_thb(rep["unbudgeted_expense"])}</i>'])

    buttons = [
        [_nav_button('🔄 รีเฟรช', 'cb:nav:budget'), _nav_button('📆 สรุปเดือนนี้', 'cb:nav:summary:month')],
        [_nav_button('◀ เมนูหลัก', 'cb:nav:menu')],
    ]
    return '\n'.join(lines), buttons


def render_recent(db, link, page: int = 1) -> tuple[str, list[list[dict]]]:
    wid = link.workspace_id
    ws_name = _workspace_name(db, wid)
    page = max(1, int(page))
    page_size = 8
    rep = transaction_report(db, wid, page=page, page_size=page_size)
    total = int(rep['total'])
    total_pages = max(1, (total + page_size - 1) // page_size)
    if page > total_pages:
        page = total_pages
        rep = transaction_report(db, wid, page=page, page_size=page_size)

    lines = [f'🧾 <b>รายการล่าสุด</b> ({page}/{total_pages}) · {ws_name}', '']
    if not rep['items']:
        lines.append('<i>ยังไม่มีรายการที่บันทึกในพื้นที่นี้ค่ะ</i>')
    else:
        for item in rep['items']:
            icon = _KIND_ICONS.get(item['kind'], '•')
            cat = item['category']['name'] if item.get('category') else _KIND_LABELS.get(item['kind'], item['kind'])
            acc = ', '.join(a['name'] for a in item.get('accounts', []))
            meta = f'{cat} · {acc}' if acc else cat
            sign = '-' if item['kind'] == 'expense' else '+' if item['kind'] == 'income' else ''
            desc_short = item['description'][:64] + ('…' if len(item['description']) > 64 else '')
            meta_short = meta[:56] + ('…' if len(meta) > 56 else '')
            lines.append(
                f'{icon} <b>{escape_html(desc_short)}</b>  {sign}{money_thb(item["amount"])}\n'
                f'   <i>{item["occurred_on"]} · {escape_html(meta_short)}</i>'
            )

    buttons: list[list[dict]] = []
    if total_pages > 1:
        nav_row = []
        if page > 1:
            nav_row.append(_nav_button('◀ ก่อนหน้า', f'cb:nav:recent:{page - 1}'))
        if page < total_pages:
            nav_row.append(_nav_button('ถัดไป ▶', f'cb:nav:recent:{page + 1}'))
        if nav_row:
            buttons.append(nav_row)
    buttons.append([_nav_button('🔄 รีเฟรช', f'cb:nav:recent:{page}'), _nav_button('◀ เมนูหลัก', 'cb:nav:menu')])
    return '\n'.join(lines), buttons


def _resolve_proposal_fields(db, link, proposal: Proposal):
    from .assistant_preferences import defaults

    wid = link.workspace_id
    kind = proposal.kind if proposal.kind in ('income', 'expense') else 'expense'
    desc = (proposal.description or '').strip()
    occ = db.scalar(
        select(RecurringOccurrence).where(
            RecurringOccurrence.workspace_id == wid,
            RecurringOccurrence.proposal_id == proposal.id,
        )
    )
    receipt = proposal.receipt or {}
    occ_date = None
    if occ and occ.scheduled_on:
        occ_date = date.fromisoformat(occ.scheduled_on)
    elif receipt.get('occurred_on'):
        try:
            occ_date = date.fromisoformat(receipt['occurred_on'])
        except ValueError:
            occ_date = None
    if occ_date is None:
        occ_date = today()

    default_acc, default_cat = defaults(db, wid, link.user_id, kind, desc)
    wallet = db.get(Account, occ.account_id) if (occ and occ.account_id) else None
    if wallet and (wallet.workspace_id != wid or wallet.kind not in (('asset', 'liability') if kind == 'expense' else ('asset',))):
        wallet = None
    if not wallet:
        wallet = default_acc

    category = db.get(Account, occ.category_id) if (occ and occ.category_id) else None
    if category and (category.workspace_id != wid or category.kind != kind):
        category = None
    if not category:
        category = default_cat

    amount_val = proposal.amount if (proposal.amount and proposal.amount > 0) else None
    missing = []
    if not amount_val:
        missing.append('จำนวนเงิน')
    if not wallet:
        missing.append('บัญชี')
    if not category:
        missing.append('หมวดหมู่')
    if not desc:
        missing.append('รายละเอียด')
    return {
        'kind': kind,
        'description': desc,
        'amount': amount_val,
        'occurred_on': occ_date,
        'wallet': wallet,
        'category': category,
        'missing': missing,
        'source': 'รายการประจำ' if occ else ('สลิป/รูป' if proposal.attachment_id else 'AI Inbox'),
    }


def render_inbox(db, link, index: int = 0) -> tuple[str, list[list[dict]]]:
    wid = link.workspace_id
    ws_name = _workspace_name(db, wid)
    proposals = db.scalars(
        select(Proposal)
        .where(Proposal.workspace_id == wid, Proposal.status == 'pending')
        .order_by(Proposal.created_at.desc(), Proposal.id.desc())
        .limit(50)
    ).all()
    if not proposals:
        text = f'📥 <b>AI Inbox</b> · {ws_name}\n\n✅ ไม่มีรายการค้างตรวจสอบค่ะ'
        buttons = [[_nav_button('🔄 รีเฟรช', 'cb:nav:inbox:0'), _nav_button('◀ เมนูหลัก', 'cb:nav:menu')]]
        return text, buttons

    idx = max(0, min(int(index), len(proposals) - 1))
    prop = proposals[idx]
    info = _resolve_proposal_fields(db, link, prop)
    amt_text = money_thb(info['amount']) if info['amount'] else '<i>ยังไม่ระบุยอด</i>'
    acc_text = escape_html(info['wallet'].name) if info['wallet'] else '<i>ยังไม่ระบุ</i>'
    cat_text = escape_html(info['category'].name) if info['category'] else '<i>ยังไม่ระบุ</i>'
    lines = [
        f'📥 <b>AI Inbox</b> ({idx + 1}/{len(proposals)}) · {ws_name}',
        '',
        f'{_KIND_ICONS.get(info["kind"], "•")} <b>{escape_html(info["description"] or "-")}</b>',
        f'ประเภท: {_KIND_LABELS.get(info["kind"], info["kind"])} · {info["source"]}',
        f'จำนวน: <b>{amt_text}</b>',
        f'วันที่: {info["occurred_on"].isoformat()}',
        f'บัญชี: {acc_text}',
        f'หมวด: {cat_text}',
    ]
    buttons: list[list[dict]] = []
    if not info['missing']:
        buttons.append([
            _nav_button('✅ อนุมัติบันทึก', f'cb:inbox:confirm:{prop.id}'),
            _nav_button('❌ ปฏิเสธ', f'cb:inbox:reject:{prop.id}'),
        ])
    else:
        lines.extend([
            '',
            f'⚠️ <i>ยังขาดข้อมูล: {", ".join(info["missing"])} — แก้ไขบนเว็บ หรือพิมพ์สั่งในแชทได้เลยค่ะ</i>',
        ])
        row = [_nav_button('❌ ปฏิเสธ', f'cb:inbox:reject:{prop.id}')]
        web_btn = _web_button('🌐 เปิด AI Inbox', '/inbox')
        if web_btn:
            row.append(web_btn)
        buttons.append(row)

    if len(proposals) > 1:
        nav_row = []
        if idx > 0:
            nav_row.append(_nav_button('◀ ก่อนหน้า', f'cb:nav:inbox:{idx - 1}'))
        if idx < len(proposals) - 1:
            nav_row.append(_nav_button('ถัดไป ▶', f'cb:nav:inbox:{idx + 1}'))
        if nav_row:
            buttons.append(nav_row)
    buttons.append([_nav_button('🔄 รีเฟรช', f'cb:nav:inbox:{idx}'), _nav_button('◀ เมนูหลัก', 'cb:nav:menu')])
    return '\n'.join(lines), buttons


def act_inbox(db, link, action: str, proposal_id: str) -> tuple[str, str, list[list[dict]]]:
    wid = link.workspace_id
    ws = db.scalar(select(Workspace).where(Workspace.id == wid).with_for_update())
    if not ws or ws.archived_at is not None:
        html_text, buttons = render_menu(db, link)
        return 'พื้นที่ทำงานถูกเก็บเข้าคลังแล้ว', html_text, buttons

    prop = db.scalar(
        select(Proposal)
        .where(Proposal.id == proposal_id, Proposal.workspace_id == wid)
        .with_for_update()
    )
    if not prop or prop.status != 'pending':
        html_text, buttons = render_inbox(db, link, 0)
        return 'รายการนี้ถูกจัดการไปแล้วค่ะ', html_text, buttons

    if action == 'reject':
        prop.status = 'rejected'
        db.flush()
        html_text, buttons = render_inbox(db, link, 0)
        return 'ปฏิเสธรายการแล้วค่ะ', html_text, buttons

    if action != 'confirm':
        html_text, buttons = render_inbox(db, link, 0)
        return 'คำสั่งไม่ถูกต้อง', html_text, buttons

    info = _resolve_proposal_fields(db, link, prop)
    if info['missing']:
        html_text, buttons = render_inbox(db, link, 0)
        return f'ยังขาดข้อมูล: {", ".join(info["missing"])}', html_text, buttons

    if prop.attachment_id:
        already = db.scalar(
            select(Proposal.id)
            .where(
                Proposal.workspace_id == wid,
                Proposal.attachment_id == prop.attachment_id,
                Proposal.status == 'confirmed',
            )
            .limit(1)
        )
        if already:
            html_text, buttons = render_inbox(db, link, 0)
            return 'รูปนี้ถูกบันทึกไปแล้วค่ะ ไม่บันทึกซ้ำ', html_text, buttons

    # Post directly in the top-level transaction (never inside a savepoint).
    try:
        tx = TransactionInput(
            kind=info['kind'],
            description=info['description'],
            amount=info['amount'],
            account_id=info['wallet'].id,
            category_id=info['category'].id,
            occurred_on=info['occurred_on'],
            idempotency_key=uuid4(),
        )
        entry = post(db, wid, link.user_id, tx)
    except ValidationError:
        html_text, buttons = render_inbox(db, link, 0)
        return 'บันทึกไม่ได้: ข้อมูลรายการไม่ครบหรือไม่ถูกต้อง', html_text, buttons
    except HTTPException as exc:
        html_text, buttons = render_inbox(db, link, 0)
        return f'บันทึกไม่ได้: {exc.detail}', html_text, buttons
    prop.status = 'confirmed'
    prop.entry_id = entry.id
    db.flush()
    html_text, buttons = render_inbox(db, link, 0)
    return 'อนุมัติและบันทึกรายการแล้วค่ะ', html_text, buttons


def render_workspace_picker(db, link) -> tuple[str, list[list[dict]]]:
    rows = db.execute(
        select(Workspace)
        .join(Membership, Membership.workspace_id == Workspace.id)
        .where(Membership.user_id == link.user_id, Workspace.archived_at.is_(None))
        .order_by(Workspace.name, Workspace.id)
    ).scalars().all()
    lines = ['🔄 <b>เลือกพื้นที่ทำงาน (Workspace)</b>', '', 'แตะชื่อพื้นที่เพื่อสลับข้อมูลและห้องแชทค่ะ']
    buttons: list[list[dict]] = []
    for ws in rows[:25]:
        prefix = '✅ ' if ws.id == link.workspace_id else '• '
        buttons.append([_nav_button(f'{prefix}{ws.name[:32]}', f'cb:ws:{ws.id}')])
    if len(rows) > 25:
        lines.append(f'<i>แสดง 25 จาก {len(rows)} พื้นที่ทำงาน</i>')
    buttons.append([_nav_button('◀ เมนูหลัก', 'cb:nav:menu')])
    return '\n'.join(lines), buttons


def switch_workspace(db, link, target_wid: str) -> tuple[str, str, list[list[dict]]]:
    ws = db.scalar(
        select(Workspace)
        .where(Workspace.id == target_wid, Workspace.archived_at.is_(None))
        .with_for_update()
    )
    if not ws or not db.get(Membership, (link.user_id, target_wid)):
        html_text, buttons = render_workspace_picker(db, link)
        return 'ไม่มีสิทธิ์เข้าถึงพื้นที่ทำงานนี้ค่ะ', html_text, buttons
    locked_link = db.scalar(
        select(TelegramLink).where(TelegramLink.telegram_id == link.telegram_id).with_for_update()
    )
    if not locked_link:
        html_text, buttons = render_workspace_picker(db, link)
        return 'กรุณาเชื่อมต่อจากเว็บก่อนค่ะ', html_text, buttons
    locked_link.workspace_id = ws.id
    locked_link.conversation_id = None
    db.flush()
    html_text, buttons = render_menu(db, locked_link)
    return f'สลับไปที่ {ws.name} แล้วค่ะ', html_text, buttons


def stop_active_job(db, link, job_id: str | None = None, *, defer_signal: bool = False):
    if not link.conversation_id:
        return (False, 'ไม่มีงาน AI ที่กำลังทำงานอยู่ตอนนี้ค่ะ', None) if defer_signal else (False, 'ไม่มีงาน AI ที่กำลังทำงานอยู่ตอนนี้ค่ะ')
    conditions = [
        Job.workspace_id == link.workspace_id,
        Job.user_id == link.user_id,
        Job.task == 'chat',
        Job.status == 'pending',
        Job.payload['conversation_id'].as_string() == link.conversation_id,
    ]
    if job_id:
        conditions.append(Job.id == job_id)
    job = db.scalar(
        select(Job)
        .where(*conditions)
        .order_by(Job.created_at.desc())
        .limit(1)
    )
    if not job:
        return (False, 'ไม่มีงาน AI ที่กำลังทำงานอยู่ตอนนี้ค่ะ', None) if defer_signal else (False, 'ไม่มีงาน AI ที่กำลังทำงานอยู่ตอนนี้ค่ะ')
    control = db.scalar(
        select(ChatGeneration)
        .where(ChatGeneration.job_id == job.id)
        .with_for_update()
    )
    if control:
        control.stop_requested = True
    db.flush()
    # Immediately cancel queued (not-yet-started) jobs when workspace and job locks are free.
    from sqlalchemy import text as sql_text
    free_ws = db.scalar(select(Workspace.id).where(Workspace.id == link.workspace_id).with_for_update(skip_locked=True))
    owns_job = db.bind.dialect.name != 'postgresql' or db.scalar(
        sql_text('SELECT pg_try_advisory_xact_lock(hashtextextended(:id, 0))'), {'id': job.id}
    )
    queued = (
        db.scalar(select(Job).where(Job.id == job.id, Job.status == 'pending').with_for_update(skip_locked=True))
        if free_ws and owns_job
        else None
    )
    if queued:
        from .chat_stop import stopped_message
        queued.status = 'cancelled'
        queued.error = None
        queued.payload = {}
        stopped_message(db, link.workspace_id, link.conversation_id)
    db.flush()
    meta = (link.workspace_id, link.conversation_id, job.id)
    if defer_signal:
        return True, 'ส่งคำสั่งหยุด AI แล้วค่ะ', meta
    signal_stop(job.id)
    from .worker import notify
    notify(meta, 'stopping')
    return True, 'ส่งคำสั่งหยุด AI แล้วค่ะ'


def render_help(db, link) -> tuple[str, list[list[dict]]]:
    ws_name = _workspace_name(db, link.workspace_id)
    lines = [
        f'📖 <b>วิธีใช้งาน Smart Finance</b> · {ws_name}',
        '',
        '<b>คำสั่งลัด (ตอบทันที ไม่เสียโควตา AI)</b>',
        '• /menu — เมนูหลักและทางลัด',
        '• /balance — ยอดเงินคงเหลือทุกบัญชี',
        '• /summary — สรุปวันนี้และเดือนนี้',
        '• /budget — งบประมาณเดือนนี้พร้อมแถบสถานะ',
        '• /recent — ดูรายการล่าสุด',
        '• /inbox — ตรวจและอนุมัติ AI Inbox',
        '• /workspace — สลับพื้นที่ทำงาน',
        '• /new หรือ /reset — เริ่มบทสนทนา AI ใหม่',
        '• /stop — หยุดคำตอบ AI ที่กำลังคิด',
        '• /unlink — ยกเลิกการเชื่อมต่อบัญชี',
        '',
        '<b>คุยกับ AI หรือส่งรูปสลิป</b>',
        '• พิมพ์ได้เลย เช่น <code>กาแฟ 75 จากเงินสด</code>',
        '• ถามข้อมูล เช่น <code>เดือนนี้ใช้กับอะไรเยอะสุด</code>',
        '• ส่งรูปสลิปได้ทั้งแบบรูปภาพและไฟล์รูป (JPG/PNG/WebP ≤ 8 MB)',
        '• ทุกรายการเงินจะต้องกดปุ่ม <b>ยืนยันบันทึก</b> หรือพิมพ์ <code>ยืนยัน</code> ก่อนเสมอ',
    ]
    buttons = [[_nav_button('◀ เมนูหลัก', 'cb:nav:menu')]]
    return '\n'.join(lines), buttons
