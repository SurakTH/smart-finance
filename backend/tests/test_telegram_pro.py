"""Comprehensive tests for Telegram Pro UX: HTML formatting, commands, inbox, document upload, and stream dedup."""
import asyncio
from types import SimpleNamespace
import uuid
import pytest
from sqlalchemy import delete, select
from app.db import SessionLocal
from app.models import (
    Account,
    ChatGeneration,
    Conversation,
    Entry,
    Job,
    Membership,
    Proposal,
    RecurringOccurrence,
    RecurringRule,
    TelegramDelivery,
    TelegramLink,
    Workspace,
    now,
)
from app.telegram_format import (
    md_to_telegram_html,
    money_thb,
    progress_bar,
    public_web_url,
    split_plain_chunks,
)
from app.telegram_commands import (
    BOT_COMMANDS,
    act_inbox,
    render_balance,
    render_budget,
    render_help,
    render_inbox,
    render_menu,
    render_recent,
    render_summary,
    render_workspace_picker,
    stop_active_job,
    switch_workspace,
)
from app.telegram_chat import (
    claim_for_job,
    deliver_once,
    mark_delivered_all,
    resolve_callback,
    submit_with_job,
)
from app.ai import process_job
from app.reporting import today
from app import config
from test_assistant_finance import assistant, tool
from test_chat_images import receipt


def test_md_to_telegram_html_escapes_and_converts_safely():
    raw = (
        '### สรุปรายจ่าย\n'
        '- **กาแฟ** 75 <script>alert(1)</script> & *อร่อย*\n'
        '- ใช้ `snake_case_name` และ ~~100~~\n'
        '```\nfoo < bar & baz\n```\n'
        '\n\nรหัสทางเลือก:\nยืนยัน AB12CD34\n'
    )
    rendered = md_to_telegram_html(raw, strip_alt_code=True)
    assert '<b>สรุปรายจ่าย</b>' in rendered
    assert '• <b>กาแฟ</b> 75 &lt;script&gt;alert(1)&lt;/script&gt; &amp; <i>อร่อย</i>' in rendered
    assert '<code>snake_case_name</code>' in rendered
    assert '<s>100</s>' in rendered
    assert '<pre>foo &lt; bar &amp; baz</pre>' in rendered
    assert 'AB12CD34' not in rendered
    assert '<script>' not in rendered


def test_split_plain_chunks_lossless_and_bounded():
    long_text = ('บรรทัดทดสอบ\n' * 400) + ('ก' * 4000)
    chunks = split_plain_chunks(long_text, limit=3500)
    assert len(chunks) >= 3
    assert all(len(c) <= 3500 for c in chunks)
    assert ''.join(chunks) == long_text


def test_progress_bar_money_and_public_web_url(monkeypatch):
    assert progress_bar(0).startswith('🟢')
    assert progress_bar(85).startswith('🟡')
    assert progress_bar(120).startswith('🔴')
    assert '100%' in progress_bar(100)
    assert money_thb(123450) == '฿1,234.50'
    assert money_thb(-5000, signed=True) == '-฿50.00'
    assert money_thb(5000, signed=True) == '+฿50.00'

    monkeypatch.setattr(config, 'APP_ORIGIN', 'http://localhost:8080')
    assert public_web_url('/inbox') is None
    monkeypatch.setattr(config, 'APP_ORIGIN', 'https://localhost:8080')
    assert public_web_url('/inbox') is None
    monkeypatch.setattr(config, 'APP_ORIGIN', 'https://finance.example.com')
    assert public_web_url('/inbox') == 'https://finance.example.com/inbox'


def test_bot_commands_registered_and_valid():
    names = [name for name, _ in BOT_COMMANDS]
    for required in ('menu', 'balance', 'summary', 'budget', 'recent', 'inbox', 'workspace', 'new', 'stop', 'help', 'unlink'):
        assert required in names
    assert all(1 <= len(desc) <= 256 for _, desc in BOT_COMMANDS)


@pytest.fixture
def tg_env(assistant):
    c, w, u, b, cid, wallet, cat, state, post, send = assistant
    tid = int(uuid.uuid4().hex[:12], 16)
    with SessionLocal.begin() as db:
        db.execute(delete(TelegramDelivery))
        db.add(TelegramLink(telegram_id=str(tid), workspace_id=w, user_id=u.id))
    yield c, w, u, b, wallet, cat, state, tid
    with SessionLocal.begin() as db:
        db.execute(delete(TelegramDelivery).where(TelegramDelivery.workspace_id == w))
        db.execute(delete(Job).where(Job.workspace_id == w))


def test_instant_sql_commands_menu_balance_summary_budget_recent_help(tg_env):
    c, w, u, b, wallet, cat, state, tid = tg_env
    day_str = today().isoformat()
    month_str = day_str[:7]
    assert c.post(b + '/transactions', json=dict(
        kind='opening', description='ตั้งต้น', amount=100000,
        account_id=wallet, occurred_on=day_str, idempotency_key=str(uuid.uuid4()),
    )).status_code == 200
    assert c.post(b + '/transactions', json=dict(
        kind='expense', description='กาแฟ<พิเศษ>', amount=15000,
        account_id=wallet, category_id=cat, occurred_on=day_str, idempotency_key=str(uuid.uuid4()),
    )).status_code == 200
    assert c.put(f'{b}/budgets/{month_str}/{cat}', json={'amount': 20000}).status_code == 200

    with SessionLocal() as db:
        link = db.get(TelegramLink, str(tid))
        menu_html, menu_btns = render_menu(db, link)
        assert 'Smart Finance' in menu_html and '850.00' in menu_html
        assert any(btn['callback_data'] == 'cb:nav:balance' for row in menu_btns for btn in row)

        bal_html, _ = render_balance(db, link)
        assert '850.00' in bal_html and 'ยอดสุทธิ' in bal_html

        sum_today, _ = render_summary(db, link, scope='today')
        assert '150.00' in sum_today
        sum_month, _ = render_summary(db, link, scope='month')
        assert '150.00' in sum_month and month_str in sum_month

        bud_html, _ = render_budget(db, link)
        assert '75%' in bud_html and '▓' in bud_html

        rec_html, _ = render_recent(db, link, page=1)
        assert 'กาแฟ&lt;พิเศษ&gt;' in rec_html

        help_html, _ = render_help(db, link)
        assert '/balance' in help_html and '/inbox' in help_html


def test_workspace_switch_and_isolation(tg_env):
    c, w, u, b, wallet, cat, state, tid = tg_env
    other_ws = c.post('/workspaces', json={'name': 'ธุรกิจ'}).json()['id']
    foreign_ws = str(uuid.uuid4())
    with SessionLocal.begin() as db:
        db.add(Workspace(id=foreign_ws, name='คนอื่น'))
        db.flush()
        link = db.get(TelegramLink, str(tid))
        picker_html, picker_btns = render_workspace_picker(db, link)
        callbacks = [btn['callback_data'] for row in picker_btns for btn in row if btn.get('callback_data')]
        assert f'cb:ws:{other_ws}' in callbacks
        assert f'cb:ws:{foreign_ws}' not in callbacks

        # Unauthorized switch must fail safely.
        toast, _, _ = switch_workspace(db, link, foreign_ws)
        assert 'ไม่มีสิทธิ์' in toast
        assert link.workspace_id == w

        # Authorized switch updates workspace and resets conversation_id cleanly.
        link.conversation_id = 'old-room'
        toast, menu_html, _ = switch_workspace(db, link, other_ws)
        assert 'ธุรกิจ' in toast and 'ธุรกิจ' in menu_html
        assert link.workspace_id == other_ws and link.conversation_id is None


def test_inbox_approve_and_reject_in_telegram(tg_env):
    c, w, u, b, wallet, cat, state, tid = tg_env
    day_str = today().isoformat()
    with SessionLocal.begin() as db:
        rule = RecurringRule(
            workspace_id=w,
            description='ค่าเน็ตบ้าน',
            kind='expense',
            amount=59900,
            account_id=wallet,
            category_id=cat,
            frequency='monthly',
            start_on=day_str,
            next_on=day_str,
            created_by=u.id,
            idempotency_key=str(uuid.uuid4()),
            fingerprint=uuid.uuid4().hex,
        )
        prop_ok = Proposal(workspace_id=w, source='recurring', description='ค่าเน็ตบ้าน', amount=59900, kind='expense', status='pending')
        prop_reject = Proposal(workspace_id=w, source='web', description='ของไม่รู้หมวด', amount=None, kind='expense', status='pending')
        db.add_all([rule, prop_ok, prop_reject])
        db.flush()
        db.add(RecurringOccurrence(
            workspace_id=w,
            rule_id=rule.id,
            proposal_id=prop_ok.id,
            scheduled_on=day_str,
            account_id=wallet,
            category_id=cat,
        ))
        ok_id, rej_id = prop_ok.id, prop_reject.id

    with SessionLocal.begin() as db:
        link = db.get(TelegramLink, str(tid))
        html_ok, btns_ok = render_inbox(db, link, index=0)
        cb_data = [btn['callback_data'] for row in btns_ok for btn in row if btn.get('callback_data')]
        assert any(d == f'cb:inbox:confirm:{ok_id}' for d in cb_data) or any(d == f'cb:inbox:reject:{rej_id}' for d in cb_data)

        # Confirm complete recurring proposal posts atomically to ledger.
        toast, _, _ = act_inbox(db, link, 'confirm', ok_id)
        assert 'อนุมัติ' in toast
        assert db.get(Proposal, ok_id).status == 'confirmed'
        assert db.get(Proposal, ok_id).entry_id is not None

        # Reject incomplete proposal.
        toast_r, _, _ = act_inbox(db, link, 'reject', rej_id)
        assert 'ปฏิเสธ' in toast_r
        assert db.get(Proposal, rej_id).status == 'rejected'

    entries = c.get(b + '/transactions').json()
    assert len(entries) == 1 and entries[0]['amount'] == 59900


def test_stream_claim_dedup_prevents_double_delivery(tg_env):
    c, w, u, b, wallet, cat, state, tid = tg_env
    state['responses'] = [{'content': '**ตอบเรียบร้อย** จาก AI'}]
    with SessionLocal.begin() as db:
        _, meta = submit_with_job(db, tid, 101, 'สวัสดี')
        assert meta and meta['job_id']
        job_id = meta['job_id']
    with SessionLocal.begin() as db:
        job = db.get(Job, job_id)
        process_job(db, job)

    claimed = claim_for_job(job_id)
    assert claimed is not None
    delivery_id, target_tid, parts, _ = claimed
    assert target_tid == tid and 'ตอบเรียบร้อย' in parts[0]
    mark_delivered_all(delivery_id, len(parts))

    # Durable outbox must NOT send a duplicate copy.
    class SpyBot:
        def __init__(self): self.sent = []
        async def send_message(self, *args, **kwargs): self.sent.append((args, kwargs))

    spy = SpyBot()
    assert not asyncio.run(deliver_once(spy))
    assert spy.sent == []


def test_document_image_upload_and_non_image_rejected(tg_env):
    from app.bot import capture as receive
    c, w, u, b, wallet, cat, state, tid = tg_env
    replies = []

    async def answer(text, **kwargs):
        replies.append(text)
        return SimpleNamespace(message_id=999)

    class DocBot:
        async def download(self, doc, destination):
            destination.write(receipt()[1])

    # PDF document should be politely declined with guidance to Web Imports.
    bad_msg = SimpleNamespace(
        chat=SimpleNamespace(type='private'),
        from_user=SimpleNamespace(id=tid),
        photo=None,
        document=SimpleNamespace(mime_type='application/pdf', file_size=500),
        caption='',
        text=None,
        message_id=201,
        answer=answer,
    )
    asyncio.run(receive(bad_msg, DocBot()))
    assert replies and 'Imports' in replies[0]

    # Image document should enqueue a chat job just like a photo.
    good_msg = SimpleNamespace(
        chat=SimpleNamespace(type='private'),
        from_user=SimpleNamespace(id=tid),
        photo=None,
        document=SimpleNamespace(mime_type='image/jpeg', file_size=200),
        caption='ค่าอาหารเที่ยง',
        text=None,
        message_id=202,
        answer=answer,
    )
    asyncio.run(receive(good_msg, DocBot()))
    with SessionLocal() as db:
        job = db.scalar(select(Job).where(Job.workspace_id == w))
        assert job and job.payload['text'] == 'ค่าอาหารเที่ยง' and job.payload['attachment_id']


def test_stop_command_and_callback_and_html_fallback(tg_env):
    c, w, u, b, wallet, cat, state, tid = tg_env
    with SessionLocal.begin() as db:
        _, meta = submit_with_job(db, tid, 301, 'คิดนานหน่อย')
        job_id = meta['job_id']
        res = resolve_callback(db, tid, 'cb-stop-1', f'cb:stop:{job_id}')
        assert 'หยุด' in res
        assert db.get(ChatGeneration, job_id).stop_requested is True

    # Test TelegramBadRequest fallback in deliver_once.
    from aiogram.exceptions import TelegramBadRequest
    with SessionLocal.begin() as db:
        job = db.get(Job, job_id)
        job.status = 'cancelled'

    class FlakyHtmlBot:
        def __init__(self): self.calls = []
        async def send_message(self, target_tid, text, **kwargs):
            self.calls.append((kwargs.get('parse_mode'), text))
            if kwargs.get('parse_mode') == 'HTML':
                raise TelegramBadRequest(method=None, message='can not parse entities')

    bot = FlakyHtmlBot()
    assert asyncio.run(deliver_once(bot))
    assert [pm for pm, _ in bot.calls] == ['HTML', None]


def test_markdown_links_and_thought_stripping():
    from app.telegram_format import strip_thought_blocks
    raw = 'ดู [คู่มือ](https://example.com/a?x=1&y=2) และ [อันตราย](javascript:alert(1))'
    rendered = md_to_telegram_html(raw)
    assert '<a href="https://example.com/a?x=1&amp;y=2">คู่มือ</a>' in rendered
    assert 'href="javascript:' not in rendered

    assert strip_thought_blocks('<thought>คิดในใจ</thought>สวัสดีค่ะ') == 'สวัสดีค่ะ'
    assert strip_thought_blocks('กำลังตอบ <|thought|>ยังไม่ปิด') == 'กำลังตอบ '
    assert strip_thought_blocks('<think>วิเคราะห์ยอด</think>สรุปการเงินค่ะ') == 'สรุปการเงินค่ะ'
    assert strip_thought_blocks('<thinking>step 1</thinking>ผลลัพธ์') == 'ผลลัพธ์'
    assert strip_thought_blocks('<|channel>thought\nplan<channel|>คำตอบ') == 'คำตอบ'
    assert strip_thought_blocks('prefilled thought</think>\nยอดสุทธิ 100 บาท') == 'ยอดสุทธิ 100 บาท'


def test_active_stream_jobs_exclude_and_silent_reset_and_scoped_stop(tg_env):
    from app.telegram_chat import ACTIVE_STREAM_JOBS, claim, reset_room_silent
    from app.bot import _STAGE_LABELS
    c, w, u, b, wallet, cat, state, tid = tg_env
    assert {'thinking', 'reading_receipt', 'lookup', 'checking_draft', 'repairing', 'summarizing'} <= set(_STAGE_LABELS)

    state['responses'] = [{'content': 'พร้อมแล้ว'}]
    with SessionLocal.begin() as db:
        _, meta = submit_with_job(db, tid, 401, 'ทดสอบ race')
        job_id = meta['job_id']
    with SessionLocal.begin() as db:
        process_job(db, db.get(Job, job_id))

    ACTIVE_STREAM_JOBS.add(job_id)
    try:
        assert claim() is None
    finally:
        ACTIVE_STREAM_JOBS.discard(job_id)
    assert claim() is not None

    # Scoped stop ignores a mismatched job_id.
    with SessionLocal.begin() as db:
        _, meta2 = submit_with_job(db, tid, 402, 'งานใหม่')
        job_id2 = meta2['job_id']
        link = db.get(TelegramLink, str(tid))
        stopped, _ = stop_active_job(db, link, job_id='00000000-0000-0000-0000-000000000000')
        assert stopped is False
        assert db.get(ChatGeneration, job_id2).stop_requested is False

        # Silent reset cancels pending job without creating a ghost room or extra delivery.
        rooms_before = len(db.scalars(select(Conversation).where(Conversation.workspace_id == w)).all())
        reset_room_silent(db, link)
        rooms_after = len(db.scalars(select(Conversation).where(Conversation.workspace_id == w)).all())
        assert rooms_after == rooms_before
        assert link.conversation_id is None
        assert db.get(Job, job_id2).status == 'cancelled'


def test_start_delivery_registers_commands_and_menu_button():
    from app.bot import start_delivery, stop_delivery

    class SetupBot:
        def __init__(self):
            self.commands = None
            self.menu_button = None

        async def set_my_commands(self, cmds):
            self.commands = [(c.command, c.description) for c in cmds]

        async def set_chat_menu_button(self, menu_button=None):
            self.menu_button = menu_button

        async def send_message(self, *args, **kwargs):
            return None

    async def run():
        bot = SetupBot()
        await start_delivery(bot)
        await asyncio.sleep(0)
        await stop_delivery()
        return bot

    bot = asyncio.run(run())
    assert bot.commands == list(BOT_COMMANDS)
    assert len(bot.commands) == 11
    assert bot.menu_button is not None


def test_inline_action_end_to_end_callbacks(tg_env):
    from app.bot import inline_action
    c, w, u, b, wallet, cat, state, tid = tg_env
    other_ws = c.post('/workspaces', json={'name': 'พื้นที่สอง'}).json()['id']
    day_str = today().isoformat()
    with SessionLocal.begin() as db:
        prop = Proposal(workspace_id=w, source='recurring', description='ค่าน้ำ', amount=25000, kind='expense', status='pending')
        rule = RecurringRule(
            workspace_id=w, description='ค่าน้ำ', kind='expense', amount=25000,
            account_id=wallet, category_id=cat, frequency='monthly', start_on=day_str, next_on=day_str,
            created_by=u.id, idempotency_key=str(uuid.uuid4()), fingerprint=uuid.uuid4().hex,
        )
        db.add_all([rule, prop])
        db.flush()
        db.add(RecurringOccurrence(workspace_id=w, rule_id=rule.id, proposal_id=prop.id, scheduled_on=day_str, account_id=wallet, category_id=cat))
        prop_id = prop.id

    def make_cb(data, cb_id=None):
        edits = []
        answers = []

        async def edit_text(text, **kwargs):
            edits.append((text, kwargs))

        async def answer(text=None, **kwargs):
            answers.append((text, kwargs))

        msg = SimpleNamespace(chat=SimpleNamespace(type='private'), edit_text=edit_text, edit_reply_markup=lambda **kw: asyncio.sleep(0))
        cb = SimpleNamespace(id=cb_id or uuid.uuid4().hex[:8], from_user=SimpleNamespace(id=tid), data=data, message=msg, answer=answer)
        return cb, edits, answers

    for cb_data, expected_substr in [
        ('cb:nav:balance', 'ยอดเงินคงเหลือ'),
        ('cb:nav:summary:month', 'สรุปเดือน'),
        ('cb:nav:recent:2', 'รายการล่าสุด'),
        (f'cb:inbox:confirm:{prop_id}', 'AI Inbox'),
        ('cb:nav:new', 'Smart Finance'),
        (f'cb:ws:{other_ws}', 'พื้นที่สอง'),
    ]:
        cb, edits, answers = make_cb(cb_data)
        asyncio.run(inline_action(cb))
        assert edits and expected_substr in edits[-1][0], f'{cb_data} -> {edits}'

    with SessionLocal() as db:
        assert db.get(Proposal, prop_id).status == 'confirmed'
        assert db.get(TelegramLink, str(tid)).workspace_id == other_ws

    # Test cb:stop:<job_id> end-to-end.
    with SessionLocal.begin() as db:
        _, meta = submit_with_job(db, tid, 555, 'หยุดอันนี้')
        jid = meta['job_id']
    cb_s, edits_s, answers_s = make_cb(f'cb:stop:{jid}')
    asyncio.run(inline_action(cb_s))
    assert edits_s and 'กำลังหยุด' in edits_s[-1][0]
    with SessionLocal() as db:
        assert db.get(ChatGeneration, jid).stop_requested is True


def test_watch_job_stream_and_finalize_single_multi_and_orphan_cleanup(tg_env):
    from app.bot import _finalize_stream_delivery, _watch_job_stream
    from app.telegram_chat import ACTIVE_STREAM_JOBS
    from app.models import Message
    c, w, u, b, wallet, cat, state, tid = tg_env

    # 1) Single-chunk finalize edits placeholder and marks delivery sent.
    state['responses'] = [{'content': 'คำตอบสั้น **ชัดเจน**'}]
    with SessionLocal.begin() as db:
        _, meta1 = submit_with_job(db, tid, 601, 'สวัสดี 1')
        jid1 = meta1['job_id']
    with SessionLocal.begin() as db:
        process_job(db, db.get(Job, jid1))

    class StreamBot:
        def __init__(self):
            self.edits = []
            self.sent = []
            self.deleted = []

        async def edit_message_text(self, text, **kwargs):
            self.edits.append((text, kwargs))

        async def send_message(self, target_tid, text, **kwargs):
            self.sent.append((target_tid, text, kwargs))

        async def delete_message(self, target_tid, message_id):
            self.deleted.append((target_tid, message_id))

        async def send_chat_action(self, *args, **kwargs):
            pass

    bot1 = StreamBot()
    assert asyncio.run(_finalize_stream_delivery(bot1, tid, 1001, jid1)) is True
    assert len(bot1.edits) == 1 and '<b>ชัดเจน</b>' in bot1.edits[0][0]
    assert bot1.sent == []
    with SessionLocal() as db:
        assert db.get(TelegramDelivery, jid1).status == 'sent'

    # 2) Multi-chunk finalize edits chunk 0 and sends remaining chunks.
    state['responses'] = [{'content': 'ยาว'}]
    with SessionLocal.begin() as db:
        _, meta2 = submit_with_job(db, tid, 602, 'สวัสดี 2')
        jid2 = meta2['job_id']
    with SessionLocal.begin() as db:
        process_job(db, db.get(Job, jid2))
        row = db.get(TelegramDelivery, jid2)
        db.get(Message, row.reply_message_id).content = 'ก' * 4200

    bot2 = StreamBot()
    assert asyncio.run(_finalize_stream_delivery(bot2, tid, 1002, jid2)) is True
    assert len(bot2.edits) == 1 and len(bot2.sent) == 1
    with SessionLocal() as db:
        assert db.get(TelegramDelivery, jid2).status == 'sent'

    # 3) Cancelled _watch_job_stream discards ACTIVE_STREAM_JOBS and deletes orphan placeholder.
    with SessionLocal.begin() as db:
        _, meta3 = submit_with_job(db, tid, 603, 'รออยู่')
        jid3 = meta3['job_id']
    bot3 = StreamBot()

    async def cancel_watcher():
        task = asyncio.create_task(_watch_job_stream(bot3, tid, 1003, meta3))
        await asyncio.sleep(0.05)
        assert jid3 in ACTIVE_STREAM_JOBS
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(cancel_watcher())
    assert jid3 not in ACTIVE_STREAM_JOBS
    assert (tid, 1003) in bot3.deleted


def test_inbox_duplicate_attachment_guard_validation_error_and_recent_pagination(tg_env):
    from app.models import Attachment
    c, w, u, b, wallet, cat, state, tid = tg_env
    day_str = today().isoformat()

    with SessionLocal.begin() as db:
        att = Attachment(workspace_id=w, digest=uuid.uuid4().hex + uuid.uuid4().hex, data=b'img')
        db.add(att)
        db.flush()
        rule = RecurringRule(
            workspace_id=w, description='ค่าสลิปซ้ำ', kind='expense', amount=10000,
            account_id=wallet, category_id=cat, frequency='monthly', start_on=day_str, next_on=day_str,
            created_by=u.id, idempotency_key=str(uuid.uuid4()), fingerprint=uuid.uuid4().hex,
        )
        p1 = Proposal(workspace_id=w, source='web', description='สลิป 1', amount=10000, kind='expense', status='pending', attachment_id=att.id)
        p2 = Proposal(workspace_id=w, source='web', description='สลิป 2', amount=10000, kind='expense', status='pending', attachment_id=att.id)
        p_bad = Proposal(workspace_id=w, source='web', description='ยอดเกินขอบเขต', amount=999_999_999_999, kind='expense', status='pending')
        db.add_all([rule, p1, p2, p_bad])
        db.flush()
        from datetime import timedelta
        for offset, p in enumerate((p1, p2, p_bad)):
            occ_day = (today() - timedelta(days=offset)).isoformat()
            db.add(RecurringOccurrence(workspace_id=w, rule_id=rule.id, proposal_id=p.id, scheduled_on=occ_day, account_id=wallet, category_id=cat))
        p1_id, p2_id, bad_id = p1.id, p2.id, p_bad.id

    with SessionLocal.begin() as db:
        link = db.get(TelegramLink, str(tid))
        t1, _, _ = act_inbox(db, link, 'confirm', p1_id)
        assert 'อนุมัติ' in t1
        t2, _, _ = act_inbox(db, link, 'confirm', p2_id)
        assert 'ไม่บันทึกซ้ำ' in t2
        t_bad, _, _ = act_inbox(db, link, 'confirm', bad_id)
        assert 'บันทึกไม่ได้' in t_bad

    # Seed 10 entries to verify /recent pagination (>8 per page).
    for i in range(10):
        assert c.post(b + '/transactions', json=dict(
            kind='expense', description=f'รายการที่ {i + 1}', amount=1000 + i,
            account_id=wallet, category_id=cat, occurred_on=day_str, idempotency_key=str(uuid.uuid4()),
        )).status_code == 200

    with SessionLocal() as db:
        link = db.get(TelegramLink, str(tid))
        h1, b1 = render_recent(db, link, page=1)
        assert '(1/2)' in h1
        assert any(btn.get('callback_data') == 'cb:nav:recent:2' for row in b1 for btn in row)
        h2, b2 = render_recent(db, link, page=2)
        assert '(2/2)' in h2
        assert any(btn.get('callback_data') == 'cb:nav:recent:1' for row in b2 for btn in row)
