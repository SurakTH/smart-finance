"""Regression tests for Smart Finance v0.3.2 audit hardening & stability fixes."""
from datetime import date
import io
import json
from types import SimpleNamespace
import uuid
import zipfile

import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app import (
    ai,
    ai_settings,
    assistant_calculator,
    assistant_contract,
    assistant_data,
    assistant_response,
    chat_stop,
    config,
    email_recovery,
    exports,
    main,
    semantic_assistant,
    statement_imports,
    statement_parsers,
    telegram_chat,
    telegram_format,
)
from app.db import SessionLocal
from app.ledger import post
from app.models import (
    AISettings,
    Account,
    ChatAction,
    Conversation,
    LinkCode,
    Message,
    TelegramLink,
    Workspace,
    now,
)
from app.schemas import TransactionInput
from app.worker import cleanup_once, run_once


def test_api_docs_disabled_by_default():
    assert main.app.docs_url is None
    assert main.app.openapi_url is None


def test_private_ai_endpoint_policy_auto_strict_allow_and_allowlist(monkeypatch):
    # Default auto + registration off -> private allowed.
    monkeypatch.setattr(config, 'ALLOW_REGISTRATION', False)
    monkeypatch.setattr(config, 'AI_PRIVATE_ENDPOINTS', 'auto')
    monkeypatch.setattr(config, 'AI_ALLOWED_HOSTS', frozenset())
    assert ai_settings.custom_endpoint('http://192.168.1.20:11434/v1') == 'http://192.168.1.20:11434/v1'

    # auto + registration on -> strict (blocks LAN/loopback unless allowlisted).
    monkeypatch.setattr(config, 'ALLOW_REGISTRATION', True)
    with pytest.raises(HTTPException) as exc:
        ai_settings.custom_endpoint('http://192.168.1.20:11434/v1')
    assert exc.value.status_code == 422

    # Allowlist permits specific LAN host:port even in strict mode.
    monkeypatch.setattr(config, 'AI_PRIVATE_ENDPOINTS', 'strict')
    monkeypatch.setattr(config, 'AI_ALLOWED_HOSTS', frozenset({'192.168.1.20:11434'}))
    assert ai_settings.custom_endpoint('http://192.168.1.20:11434/v1') == 'http://192.168.1.20:11434/v1'
    with pytest.raises(HTTPException):
        ai_settings.custom_endpoint('http://192.168.1.20:6379/v1')

    # Explicit allow overrides registration flag.
    monkeypatch.setattr(config, 'AI_PRIVATE_ENDPOINTS', 'allow')
    assert ai_settings.custom_endpoint('http://127.0.0.1:11434/v1') == 'http://127.0.0.1:11434/v1'

    # NAT64 well-known prefix is always blocked.
    assert ai_settings.allowed_ip('64:ff9b::169.254.169.254', allow_private=True) is False
    assert ai_settings.allowed_ip('64:ff9b::169.254.169.254', allow_private=False) is False


def test_workspace_delete_with_ai_settings_and_expired_link_code(actor):
    client, _, user = actor
    ws_name = 'พื้นที่ทดสอบลบ ' + uuid.uuid4().hex[:6]
    created = client.post('/workspaces', json={'name': ws_name})
    assert created.status_code == 200
    wid = created.json()['id']

    # Save AI settings and insert an expired LinkCode.
    assert client.put(f'/workspaces/{wid}/ai/settings', json={'cloud_enabled': False}).status_code == 200
    with SessionLocal.begin() as db:
        db.add(LinkCode(code_hash=uuid.uuid4().hex, workspace_id=wid, user_id=user.id, expires=now() - 60))

    managed = next(item for item in client.get('/workspace-management').json() if item['id'] == wid)
    assert managed['can_delete'] is True
    deleted = client.post(
        f'/workspace-management/{wid}/delete',
        json={'version': managed['version'], 'confirm_name': ws_name},
    )
    assert deleted.status_code == 200
    with SessionLocal() as db:
        assert db.get(Workspace, wid) is None
        assert db.get(AISettings, wid) is None


def test_telegram_link_revoked_on_password_change_and_account_security_endpoint(actor):
    client, wid, user = actor
    with SessionLocal.begin() as db:
        db.add(TelegramLink(telegram_id='9988776655', workspace_id=wid, user_id=user.id))

    links = client.get('/auth/telegram-links')
    assert links.status_code == 200
    assert len(links.json()['items']) == 1
    assert links.json()['items'][0]['workspace_id'] == wid
    assert '9988776655' not in links.json()['items'][0]['telegram_masked']

    # Password change with revoke_telegram=False keeps link.
    r1 = client.post(
        '/auth/password',
        json={
            'current_password': 'secure-test-password',
            'new_password': 'new-secure-password-1',
            'confirm_password': 'new-secure-password-1',
            'revoke_telegram': False,
        },
    )
    assert r1.status_code == 200
    assert len(client.get('/auth/telegram-links').json()['items']) == 1

    # Password change with default revoke_telegram=True removes Telegram link.
    r2 = client.post(
        '/auth/password',
        json={
            'current_password': 'new-secure-password-1',
            'new_password': 'new-secure-password-2',
            'confirm_password': 'new-secure-password-2',
        },
    )
    assert r2.status_code == 200
    assert client.get('/auth/telegram-links').json()['items'] == []


def test_xlsx_zip_bomb_spoofed_header_and_parser_edge_cases():
    # Build a valid ZIP whose decompressed bytes exceed MAX_XLSX_UNCOMPRESSED_BYTES.
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr('xl/sheet1.xml', b'0' * (statement_parsers.MAX_XLSX_UNCOMPRESSED_BYTES + 1024))
    with pytest.raises(HTTPException) as exc:
        statement_parsers._check_xlsx_zip_bounds(buf.getvalue())
    assert exc.value.status_code == 413

    # Infinity cell never crashes _normalize_cell.
    assert statement_parsers._normalize_cell(float('inf')) == ''
    assert statement_parsers._normalize_cell(float('-inf')) == ''

    # Thai footer regex matches หมายเหตุ cleanly despite combining vowel.
    assert statement_parsers._is_footer_row(['หมายเหตุ', 'ข้อมูลอ้างอิง']) is True
    assert statement_parsers._is_footer_row(['หมายเหตุ: ค่าธรรมเนียม']) is True

    # Date and amount edge cases.
    assert statement_imports.day('2026/05/01', 'iso') == '2026-05-01'
    assert statement_imports.day('2026-05-01T10:30:00Z', 'iso') == '2026-05-01'
    assert statement_imports.day('15 ม.ค.2569', 'dmy') == '2026-01-15'
    assert statement_imports.amount('THB 1,200.50') == 120050
    assert statement_imports.amount('−45.25') == -4525

    # CSV export guards Unicode whitespace + formula triggers and pipe.
    assert exports.text_cell('\u00a0=SUM(A1:A2)').startswith("'")
    assert exports.text_cell('|cmd').startswith("'")


def test_multi_account_filter_preserved_in_transactions_and_insights(actor):
    client, wid, user = actor
    acc_b = client.post(f'/workspaces/{wid}/accounts', json={'name': 'ธนาคารสำรอง', 'kind': 'asset'}).json()['id']
    acc_c = client.post(f'/workspaces/{wid}/accounts', json={'name': 'บัญชีไม่เกี่ยว', 'kind': 'asset'}).json()['id']
    accounts = client.get(f'/workspaces/{wid}/accounts').json()
    acc_a = next(a['id'] for a in accounts if a['name'] == 'เงินสด')
    cat = next(a['id'] for a in accounts if a['kind'] == 'expense')

    with SessionLocal.begin() as db:
        for aid, desc, amt in [(acc_a, 'รายการ A', 10000), (acc_b, 'รายการ B', 20000), (acc_c, 'รายการ C', 99000)]:
            post(
                db, wid, user.id,
                TransactionInput(
                    kind='expense', account_id=aid, category_id=cat, amount=amt,
                    description=desc, occurred_on=date(2026, 10, 10), idempotency_key=uuid.uuid4(),
                ),
            )
        room = Conversation(workspace_id=wid, user_id=user.id, title='multi')
        db.add(room)
        db.flush()
        job = SimpleNamespace(id=str(uuid.uuid4()), workspace_id=wid, user_id=user.id, payload={'conversation_id': room.id, 'user_message_id': 'u1'})

        tx_res = assistant_data.read(
            db, room, job,
            json.dumps({
                'resource': 'transactions',
                'period': {'mode': 'month', 'month': '2026-10'},
                'accounts': ['เงินสด', 'ธนาคารสำรอง'],
            }),
        )
        descs = {item['description'] for item in tx_res['items']}
        assert descs == {'รายการ A', 'รายการ B'}
        assert 'รายการ C' not in descs

        ins_res = assistant_data.read(
            db, room, job,
            json.dumps({
                'resource': 'insights',
                'period': {'mode': 'month', 'month': '2026-10'},
                'accounts': ['เงินสด', 'ธนาคารสำรอง'],
            }),
        )
        assert ins_res['facts']['expense'] == '300.00 บาท'


def test_chat_stop_throttles_redis_and_split_thought_preserves_prose(monkeypatch):
    calls = []
    monkeypatch.setattr(chat_stop, '_redis_stopped', lambda jid: (calls.append(jid), False)[1])
    fake_job = SimpleNamespace(id=str(uuid.uuid4()), task='chat', payload={'conversation_id': 'c1'})
    for _ in range(50):
        chat_stop.check(fake_job)
    # Must throttle instead of hitting Redis 50 times in a tight loop.
    assert len(calls) == 1

    # Stray </think> after a closed <think> pair must not erase visible prose.
    vis, th = assistant_response.split_thought_blocks('<think>plan</think>คำตอบจริง</think>ต่อท้าย', streaming=False)
    assert 'คำตอบจริง' in vis
    assert 'ต่อท้าย' in vis
    assert th == 'plan'


def test_calculator_overflow_and_english_guardrails():
    res = assistant_calculator.run(json.dumps({'operation': 'evaluate', 'expression': '1e60000**20'}))
    assert res.get('error') == 'invalid_calculation'

    assert assistant_contract.claims_review('Your draft is pending confirmation. Type confirm to save.') is True
    assert semantic_assistant.claims_execution("Done! I've recorded 500 THB.") is True


def test_telegram_html_escaping_and_nested_markdown():
    rendered = telegram_format.md_to_telegram_html('# **สรุปยอด**\n\n**หนา ~~ซ้อน** ทับ~~')
    assert '<b><b>' not in rendered
    assert '<b>สรุปยอด</b>' in rendered
    assert telegram_format.strip_html_tags('<b>ยอดเงิน</b> &amp; <i>อื่นๆ</i>') == 'ยอดเงิน & อื่นๆ'
    # Entity-safe truncation never cuts in the middle of &amp;
    cut = telegram_format.render_html_chunk('A' * 10 + '&' * 5, max_html=13)
    assert not cut.endswith('&') and not cut.endswith('&a') and not cut.endswith('&am')


def test_ai_epoch_room_isolation_allows_concurrent_private_drafts(actor):
    _, wid, user = actor
    with SessionLocal.begin() as db:
        ws = db.get(Workspace, wid)
        before_epoch = ws.ai_epoch
        room = Conversation(workspace_id=wid, user_id=user.id, title='room-b')
        db.add(room)
        db.flush()
        db.add(
            ChatAction(
                workspace_id=wid, conversation_id=room.id, user_id=user.id,
                code='AABB1122', payload={'test': True}, expires=now() + 900,
            )
        )
        db.flush()
        db.refresh(ws)
        assert ws.ai_epoch == before_epoch


def test_cleanup_once_purges_expired_link_codes(actor):
    _, wid, user = actor
    expired_hash = uuid.uuid4().hex
    with SessionLocal.begin() as db:
        db.add(LinkCode(code_hash=expired_hash, workspace_id=wid, user_id=user.id, expires=now() - 10))
    cleanup_once()
    with SessionLocal() as db:
        assert db.get(LinkCode, expired_hash) is None


def test_round2_calculator_scientific_blowup_and_inf_nan():
    # Huge scientific literal must never produce a 1,000,000-char string.
    res = assistant_calculator.run(json.dumps({'operation': 'evaluate', 'expression': '1e999999'}))
    assert res.get('error') == 'invalid_calculation'
    # Non-finite float rejected cleanly.
    res_inf = assistant_calculator.run('{"operation": "savings_rate", "income": 1e309, "expense": 100}')
    assert res_inf.get('error') == 'invalid_calculation'


def test_round2_direct_vision_single_item_and_batch_date_guard(actor):
    from app import chat_dialogue
    from app.models import Attachment
    client, wid, user = actor
    accounts = client.get(f'/workspaces/{wid}/accounts').json()
    wallet = next(a['id'] for a in accounts if a['kind'] == 'asset')
    cat = next(a['id'] for a in accounts if a['kind'] == 'expense')

    # 1. single_item() preserves all receipt_* fields from root.
    raw_single = chat_dialogue.Suggestion.model_validate({
        'intent': 'create',
        'receipt_paid_satang': 12500,
        'receipt_gross_satang': 15000,
        'receipt_discount_satang': 2500,
        'receipt_fee_satang': 0,
        'receipt_date_readable': False,
        'transactions': [{'intent': 'create', 'kind': 'expense', 'description': 'กาแฟ', 'amount': 12500, 'account_id': wallet, 'category_id': cat}],
    })
    unwrapped = chat_dialogue.single_item(raw_single)
    assert unwrapped.transactions is None
    assert unwrapped.receipt_paid_satang == 12500
    assert unwrapped.receipt_gross_satang == 15000
    assert unwrapped.receipt_discount_satang == 2500
    assert unwrapped.receipt_date_readable is False

    # 2. Batch resolve() enforces receipt_date_readable=False on batch items instead of defaulting to today().
    with SessionLocal.begin() as db:
        att = Attachment(workspace_id=wid, digest=uuid.uuid4().hex, data=b'\xff\xd8\xff\xd9')
        db.add(att)
        db.flush()
        room = Conversation(workspace_id=wid, user_id=user.id, title='dv-batch')
        db.add(room)
        db.flush()
        db.add(Message(workspace_id=wid, conversation_id=room.id, role='user', content='สลิปสองรายการ', attachment_id=att.id, created_at=now() * 1000))
        db.flush()
        batch_payload = json.dumps({
            'intent': 'create',
            'attachment_id': att.id,
            'receipt_paid_satang': 15000,
            'receipt_date_readable': False,
            'transactions': [
                {'intent': 'create', 'kind': 'expense', 'description': 'กาแฟ', 'amount': 8000, 'account_id': wallet, 'category_id': cat},
                {'intent': 'create', 'kind': 'expense', 'description': 'ขนม', 'amount': 7000, 'account_id': wallet, 'category_id': cat},
            ],
        }, ensure_ascii=False)
        reply = chat_dialogue.resolve(db, room, user.id, batch_payload, attachment_id=att.id)
        assert 'วันที่' in reply and 'ยังไม่ได้บันทึก' in reply
        assert (room.capture_context or {}).get('receipt_reading', {}).get('attachment_id') == att.id


def test_round2_page_upper_bound_and_x_frame_options_on_api(actor):
    client, wid, _ = actor
    health = client.get('/health')
    assert health.status_code == 200
    assert health.headers.get('x-frame-options') == 'DENY'
    # Huge page param returns 422 instead of PostgreSQL int64 OFFSET 500.
    assert client.get(f'/workspaces/{wid}/transaction-report?page=999999999999999999').status_code == 422
    assert client.get('/auth/sessions?page=999999999999999999').status_code == 422


def test_round2_reversed_opening_allows_recreation(actor):
    client, wid, _ = actor
    acc = client.post(f'/workspaces/{wid}/accounts', json={'name': 'บัญชีเปิดใหม่', 'kind': 'asset'}).json()['id']
    opened = client.post(
        f'/workspaces/{wid}/transactions',
        json={
            'kind': 'opening', 'account_id': acc, 'amount': 50000,
            'description': 'ยอดยกมาผิด', 'occurred_on': '2026-10-01', 'idempotency_key': str(uuid.uuid4()),
        },
    )
    assert opened.status_code == 200
    eid = opened.json()['id']
    # Reversing the mistaken opening balance should allow posting a fresh opening balance.
    rev = client.post(
        f'/workspaces/{wid}/transactions/{eid}/reverse',
        json={'reason': 'กรอกยอดยกมาผิด', 'idempotency_key': str(uuid.uuid4())},
    )
    assert rev.status_code == 200
    reopened = client.post(
        f'/workspaces/{wid}/transactions',
        json={
            'kind': 'opening', 'account_id': acc, 'amount': 75000,
            'description': 'ยอดยกมาที่ถูกต้อง', 'occurred_on': '2026-10-01', 'idempotency_key': str(uuid.uuid4()),
        },
    )
    assert reopened.status_code == 200


def test_round2_email_delivery_crash_replay_respects_3_attempt_cap(actor, monkeypatch):
    from app.models import EmailToken
    _, _, user = actor
    sent_calls = []
    monkeypatch.setattr(email_recovery, 'available', lambda: True)
    monkeypatch.setattr(email_recovery, 'send', lambda payload: sent_calls.append(payload))
    token_hash = uuid.uuid4().hex
    with SessionLocal.begin() as db:
        db.add(
            EmailToken(
                token_hash=token_hash, user_id=user.id, purpose='verify',
                expires=now() + 3600, used=False, delivery='pending',
                encrypted_payload='dummy-never-decrypted', attempts=3, next_attempt=now() - 10,
            )
        )
    assert email_recovery.deliver_once() is True
    assert sent_calls == []
    with SessionLocal() as db:
        row = db.get(EmailToken, token_hash)
        assert row.delivery == 'failed' and row.encrypted_payload is None


def test_round2_orphan_attachment_and_rejected_proposal_blob_sweep(actor):
    from app.models import Attachment, Proposal
    _, wid, _ = actor
    old_ts = now() - 35 * 86400
    with SessionLocal.begin() as db:
        orphan_att = Attachment(workspace_id=wid, digest=uuid.uuid4().hex, data=b'old')
        active_att = Attachment(workspace_id=wid, digest=uuid.uuid4().hex, data=b'active')
        rej_att = Attachment(workspace_id=wid, digest=uuid.uuid4().hex, data=b'rej')
        db.add_all([orphan_att, active_att, rej_att])
        db.flush()
        active_prop = Proposal(
            workspace_id=wid, source='ai', description='ยังรอตรวจ',
            amount=1000, kind='expense', status='pending', attachment_id=active_att.id,
        )
        rej_prop = Proposal(
            workspace_id=wid, source='ai', description='ถูกปฏิเสธนานแล้ว',
            amount=1000, kind='expense', status='rejected', attachment_id=rej_att.id, created_at=old_ts,
        )
        db.add_all([active_prop, rej_prop])
        db.flush()
        ids = (orphan_att.id, active_att.id, rej_att.id, rej_prop.id)

    cleanup_once()
    with SessionLocal() as db:
        assert db.get(Attachment, ids[0]) is None       # unreferenced orphan purged
        assert db.get(Attachment, ids[1]) is not None   # pending proposal attachment kept
        assert db.get(Attachment, ids[2]) is None       # 30d+ rejected proposal blob purged
        prop = db.get(Proposal, ids[3])
        assert prop is not None and prop.attachment_id is None  # audit row preserved


def test_round2_telegram_stray_think_and_duplicate_name_pick(actor):
    # Stray </think> after closed <think> must not erase visible Telegram text.
    assert 'ยอดรวม 100 บาท' in telegram_format.strip_thought_blocks('<think>reasoning</think>ยอดรวม 100 บาท</think>')

    # Duplicate account names still resolve deterministically via pinned telegram_choice_ids.
    client, wid, user = actor
    a1 = client.post(f'/workspaces/{wid}/accounts', json={'name': 'กระเป๋าซ้ำ', 'kind': 'asset'}).json()['id']
    a2 = client.post(f'/workspaces/{wid}/accounts', json={'name': 'กระเป๋าซ้ำ', 'kind': 'asset'}).json()['id']
    cat = next(a['id'] for a in client.get(f'/workspaces/{wid}/accounts').json() if a['kind'] == 'expense')
    tid = str(880000000 + int(uuid.uuid4().int % 1000000))
    with SessionLocal.begin() as db:
        room = Conversation(
            workspace_id=wid, user_id=user.id, title='tg-dup',
            capture_context={
                'ai_followup': {
                    'expires': now() + 900,
                    'field': 'account_id',
                    'telegram_choice_ids': [a1, a2],
                    'draft': {'intent': 'create', 'kind': 'expense', 'description': 'กาแฟ', 'amount': 5000, 'category_id': cat},
                }
            },
        )
        db.add(room)
        db.flush()
        db.add(TelegramLink(telegram_id=tid, workspace_id=wid, user_id=user.id, conversation_id=room.id))
        db.flush()
        reply = telegram_chat.resolve_callback(db, tid, 'cb-dup-1', 'cb:pick:1')
        assert 'กรุณาตรวจสอบ' in reply
        action = db.scalar(select(ChatAction).where(ChatAction.workspace_id == wid, ChatAction.conversation_id == room.id, ChatAction.status == 'pending'))
        assert action is not None and action.payload['transaction']['account_id'] == a2


def test_round2_worker_stop_plus_delete_room_no_fk_crash(actor, monkeypatch):
    from app.chat_privacy import erase
    from app.chat_stop import Stopped
    client, wid, user = actor
    cid = client.post(f'/workspaces/{wid}/conversations', json={}).json()['id']
    client.post(f'/workspaces/{wid}/conversations/{cid}/messages', json={'text': 'สวัสดี'})

    def _delete_then_stop(db, job):
        with SessionLocal.begin() as other:
            room = other.get(Conversation, cid)
            if room:
                erase(other, room)
        raise Stopped()

    monkeypatch.setattr(ai, 'call_model', _delete_then_stop)
    # Must NOT raise ForeignKeyViolation when room was deleted concurrently with Stop.
    assert run_once() is True
