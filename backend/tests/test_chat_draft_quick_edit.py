"""Tests for ChatDraftCard inline quick-edit PATCH endpoint and enriched ui_state."""
import uuid
from sqlalchemy import select
from app.db import SessionLocal
from app.models import Account, ChatAction, Entry, now
from test_assistant_finance import assistant, tool


def _create_single_draft(c, b, cid, wallet, cat, state, send, amount=7500, desc='กาแฟ'):
    state['responses'] = [
        tool('prepare_transaction', dict(
            intent='create', kind='expense', amount=amount,
            description=desc, account_id=wallet, category_id=cat, occurred_on='2026-10-20',
        ))
    ]
    msg = send(f'จด{desc} {amount // 100} บาท')
    pending = c.get(f'{b}/conversations/{cid}/messages/page').json()['pending_action']
    assert pending is not None, f'Expected pending_action, got reply: {msg}'
    return pending


def test_single_draft_quick_edit_updates_ui_state_review_and_confirm_posts_new_values(assistant):
    c, w, u, b, cid, wallet, cat, state, post, send = assistant
    wallet2 = c.post(f'{b}/accounts', json={'name': 'ธนาคารกสิกร', 'kind': 'asset'}).json()['id']
    cat2 = c.post(f'{b}/accounts', json={'name': 'เครื่องดื่ม', 'kind': 'expense'}).json()['id']

    pending = _create_single_draft(c, b, cid, wallet, cat, state, send)
    assert pending['editable'] is True
    assert pending['items'][0]['account_id'] == wallet
    assert pending['items'][0]['category_id'] == cat

    # Patch amount, description, date, account, and category without AI call.
    calls_before = len(state['calls'])
    r = c.patch(
        f'{b}/conversations/{cid}/actions/{pending["id"]}',
        json={'items': [{
            'description': 'ลาเต้เย็น',
            'amount': 9500,
            'occurred_on': '2026-10-21',
            'account_id': wallet2,
            'category_id': cat2,
        }]},
    )
    assert r.status_code == 200, r.text
    updated = r.json()['pending_action']
    assert len(state['calls']) == calls_before
    assert updated['items'][0]['description'] == 'ลาเต้เย็น'
    assert updated['items'][0]['amount_satang'] == 9500
    assert updated['items'][0]['occurred_on'] == '2026-10-21'
    assert updated['items'][0]['account_id'] == wallet2
    assert updated['items'][0]['account_name'] == 'ธนาคารกสิกร'
    assert updated['items'][0]['category_id'] == cat2
    assert updated['items'][0]['category_name'] == 'เครื่องดื่ม'

    # Review message in chat history must be synchronized with the edited draft.
    msgs = c.get(f'{b}/conversations/{cid}/messages').json()
    assert 'ลาเต้เย็น' in msgs[-1]['content'] and '95.00' in msgs[-1]['content']

    # Confirming posts the edited values to the ledger.
    decide = c.post(f'{b}/conversations/{cid}/actions/{pending["id"]}/confirm')
    assert decide.status_code == 200, decide.text
    entries = c.get(f'{b}/transaction-report').json()['items']
    assert len(entries) == 1
    assert entries[0]['description'] == 'ลาเต้เย็น'
    assert entries[0]['amount'] == 9500
    assert entries[0]['occurred_on'] == '2026-10-21'
    assert entries[0]['accounts'][0]['id'] == wallet2
    assert entries[0]['category']['id'] == cat2


def test_batch_draft_edit_and_remove_item_and_last_item_guard(assistant):
    c, w, u, b, cid, wallet, cat, state, post, send = assistant
    state['responses'] = [
        tool('prepare_transaction', {
            'intent': 'create',
            'transactions': [
                dict(kind='expense', amount=7500, description='กาแฟ', account_id=wallet, category_id=cat, occurred_on='2026-10-20'),
                dict(kind='expense', amount=12000, description='ข้าวกลางวัน', account_id=wallet, category_id=cat, occurred_on='2026-10-20'),
            ]
        })
    ]
    msg = send('จดกาแฟ 75 บาท กับข้าวกลางวัน 120 บาท')
    pending = c.get(f'{b}/conversations/{cid}/messages/page').json()['pending_action']
    assert pending is not None, f'Expected pending_action, got reply: {msg}'
    assert pending['action_type'] == 'transactions' and len(pending['items']) == 2

    # Remove first item -> 1 item left.
    rem = c.patch(f'{b}/conversations/{cid}/actions/{pending["id"]}', json={'remove_index': 0})
    assert rem.status_code == 200, rem.text
    after_rem = rem.json()['pending_action']
    assert len(after_rem['items']) == 1 and after_rem['items'][0]['description'] == 'ข้าวกลางวัน'

    # Attempting to remove the last remaining item must fail with 422.
    bad_rem = c.patch(f'{b}/conversations/{cid}/actions/{pending["id"]}', json={'remove_index': 0})
    assert bad_rem.status_code == 422

    # Edit remaining batch item amount and confirm.
    ed = c.patch(f'{b}/conversations/{cid}/actions/{pending["id"]}', json={'items': [{'amount': 15000}]})
    assert ed.status_code == 200
    assert ed.json()['pending_action']['total_satang'] == 15000
    assert c.post(f'{b}/conversations/{cid}/actions/{pending["id"]}/confirm').status_code == 200
    entries = c.get(f'{b}/transactions').json()
    assert len(entries) == 1 and entries[0]['amount'] == 15000


def test_quick_edit_validation_expiry_and_duplicate_recheck(assistant):
    c, w, u, b, cid, wallet, cat, state, post, send = assistant
    # Post existing entry to trigger duplicate warning when edited draft matches.
    c.post(f'{b}/transactions', json=dict(
        kind='expense', description='กาแฟซ้ำ', amount=8000,
        account_id=wallet, category_id=cat, occurred_on='2026-10-20', idempotency_key=str(uuid.uuid4()),
    ))
    pending = _create_single_draft(c, b, cid, wallet, cat, state, send, amount=7500, desc='กาแฟซ้ำ')
    assert pending['duplicate_warnings'] == []

    # Edit amount to match existing entry -> duplicate warning appears immediately.
    ed = c.patch(f'{b}/conversations/{cid}/actions/{pending["id"]}', json={'items': [{'amount': 8000}]})
    assert ed.status_code == 200
    assert ed.json()['pending_action']['duplicate_warnings']

    # Invalid amount / wrong category kind rejected.
    assert c.patch(f'{b}/conversations/{cid}/actions/{pending["id"]}', json={'items': [{'amount': 0}]}).status_code == 422
    assert c.patch(f'{b}/conversations/{cid}/actions/{pending["id"]}', json={'items': [{'category_id': wallet}]}).status_code == 422

    # Expired draft rejected with 409.
    with SessionLocal.begin() as db:
        db.get(ChatAction, pending['id']).expires = now() - 10
    assert c.patch(f'{b}/conversations/{cid}/actions/{pending["id"]}', json={'items': [{'amount': 9000}]}).status_code == 409


def test_quick_edit_rejects_combined_items_and_remove_and_edits_correction_draft(assistant):
    from test_assistant_finance import search
    c, w, u, b, cid, wallet, cat, state, post, send = assistant
    eid = post(amount=9000, description='กาแฟเดิม')
    state['responses'] = [
        search(q='กาแฟเดิม'),
        tool('prepare_correction', dict(entry_id=eid, changes={'amount': 7500}, reason='แก้ยอด')),
    ]
    send('แก้กาแฟเดิมเป็น 75 บาท')
    pending = c.get(f'{b}/conversations/{cid}/messages/page').json()['pending_action']
    assert pending and pending['action_type'] == 'edit' and pending['editable'] is True

    # Cannot combine remove_index and items in a single PATCH request.
    both = c.patch(
        f'{b}/conversations/{cid}/actions/{pending["id"]}',
        json={'items': [{'amount': 8500}], 'remove_index': 0},
    )
    assert both.status_code == 422

    # Patch correction draft amount & reason, then confirm revises entry cleanly.
    ed = c.patch(
        f'{b}/conversations/{cid}/actions/{pending["id"]}',
        json={'items': [{'amount': 8500}], 'reason': 'ราคาจริงตามสลิป'},
    )
    assert ed.status_code == 200, ed.text
    assert ed.json()['pending_action']['items'][0]['amount_satang'] == 8500
    assert ed.json()['pending_action']['reason'] == 'ราคาจริงตามสลิป'
    assert c.post(f'{b}/conversations/{cid}/actions/{pending["id"]}/confirm').status_code == 200
    assert c.get(f'{b}/transaction-report').json()['expense'] == 8500


def test_quick_edit_security_cross_member_and_cross_workspace_blocked(assistant):
    from fastapi.testclient import TestClient
    from app.main import app
    from app.bootstrap import create_user
    from app.models import Membership
    c, w, u, b, cid, wallet, cat, state, post, send = assistant
    pending = _create_single_draft(c, b, cid, wallet, cat, state, send)

    # Foreign workspace accounts must be rejected (404).
    other_ws = c.post('/workspaces', json={'name': 'พื้นที่อื่น'}).json()['id']
    other_accounts = c.get(f'/workspaces/{other_ws}/accounts').json()
    foreign_wallet = next(a['id'] for a in other_accounts if a['kind'] == 'asset')
    foreign_cat = next(a['id'] for a in other_accounts if a['kind'] == 'expense')
    assert c.patch(f'{b}/conversations/{cid}/actions/{pending["id"]}', json={'items': [{'account_id': foreign_wallet}]}).status_code == 404
    assert c.patch(f'{b}/conversations/{cid}/actions/{pending["id"]}', json={'items': [{'category_id': foreign_cat}]}).status_code == 404

    # Another member in the same workspace cannot PATCH the owner's private room action (404).
    with SessionLocal.begin() as db:
        member2 = create_user(db, uuid.uuid4().hex + '@test.local', 'secure-test-password')
        db.add(Membership(user_id=member2.id, workspace_id=w, role='member'))
    with TestClient(app, base_url='https://testserver', headers={'X-SF-Request': '1'}) as client2:
        assert client2.post('/auth/login', json={'email': member2.email, 'password': 'secure-test-password'}).status_code == 200
        assert client2.patch(f'{b}/conversations/{cid}/actions/{pending["id"]}', json={'items': [{'amount': 1000}]}).status_code == 404


def test_quick_edit_rejects_non_editable_drafts_and_validates_transfer(assistant):
    from test_assistant_finance import search
    c, w, u, b, cid, wallet, cat, state, post, send = assistant
    wallet2 = c.post(f'{b}/accounts', json={'name': 'ออมทรัพย์', 'kind': 'asset'}).json()['id']

    # Management draft -> editable=False and PATCH 422.
    state['responses'] = [
        tool('load_toolkit', {'toolkit': 'management'}),
        tool('prepare_management_plan', {'steps': [{'operation': 'create_account', 'name': 'บัญชีใหม่', 'kind': 'asset'}]}),
    ]
    send('สร้างบัญชีใหม่ชื่อ บัญชีใหม่')
    mgmt = c.get(f'{b}/conversations/{cid}/messages/page').json()['pending_action']
    if mgmt and mgmt['action_type'] == 'management':
        assert mgmt['editable'] is False
        assert c.patch(f'{b}/conversations/{cid}/actions/{mgmt["id"]}', json={'items': [{'amount': 1000}]}).status_code == 422
        c.post(f'{b}/conversations/{cid}/actions/{mgmt["id"]}/cancel')

    # Reverse draft -> editable=False and PATCH 422.
    eid = post(amount=5000, description='ยกเลิกอันนี้')
    state['responses'] = [
        search(q='ยกเลิกอันนี้'),
        tool('prepare_correction', dict(entry_id=eid, mode='reverse', reason='บันทึกผิด')),
    ]
    send('ยกเลิกรายการยกเลิกอันนี้')
    rev = c.get(f'{b}/conversations/{cid}/messages/page').json()['pending_action']
    if rev and rev['action_type'] == 'reverse':
        assert rev['editable'] is False
        assert c.patch(f'{b}/conversations/{cid}/actions/{rev["id"]}', json={'items': [{'amount': 1000}]}).status_code == 422
        c.post(f'{b}/conversations/{cid}/actions/{rev["id"]}/cancel')

    # Transfer draft -> same source/destination rejected (422), valid edit posts cleanly.
    tx_cmd = f'โอนเงิน\nรายละเอียด: โอนออม\nจำนวน: 500\nบัญชี: เงินสด\nปลายทาง: ออมทรัพย์\nวันที่: 2026-10-20'
    assert c.post(f'{b}/conversations/{cid}/messages', json={'text': tx_cmd}).status_code == 200
    tr = c.get(f'{b}/conversations/{cid}/messages/page').json()['pending_action']
    assert tr and tr['editable'] is True
    assert c.patch(f'{b}/conversations/{cid}/actions/{tr["id"]}', json={'items': [{'other_account_id': tr['items'][0]['account_id']}]}).status_code == 422
    ok = c.patch(f'{b}/conversations/{cid}/actions/{tr["id"]}', json={'items': [{'amount': 75000, 'other_account_id': wallet2}]})
    assert ok.status_code == 200 and ok.json()['pending_action']['items'][0]['amount_satang'] == 75000
    assert c.post(f'{b}/conversations/{cid}/actions/{tr["id"]}/confirm').status_code == 200
