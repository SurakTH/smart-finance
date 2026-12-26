"""Comprehensive tests for the Smart Finance AI Agent Harness Overhaul."""
import asyncio
import json
import uuid
from datetime import date, timedelta
from types import SimpleNamespace
import httpx
import pytest
from sqlalchemy import select
from app import ai, chat_stop, worker
from app.db import SessionLocal
from app.models import Account, ChatAction, Conversation, Entry, Goal, Job, Proposal, Provider, RecurringRule, StatementImport, StatementRow
from app.harness_profile import resolve_profile, capabilities, STANDARD, COMPACT
from app.assistant_tools import catalog_for_profile, STANDARD_TOOL_NAMES
from app.assistant_calculator import run as run_calc
from app.assistant_calendar import normalize as parse_calendar
from app.assistant_context import reference_context, workspace_snapshot
from app.assistant_data import read as fetch_read
from app.assistant_lookup import read as lookup_read
from app.assistant_protocol import messages as protocol_messages
from app.semantic_assistant import general_reply, bounds
from app.worker import run_once, _scope_lock_key, wait_for_wakeup
from app.reporting import today
from test_assistant_finance import assistant, tool, result
from test_chat_actions import setup, say, count
from test_chat_images import receipt
from test_telegram_assistant import channel, Sender


# ---------------------------------------------------------------------------
# 1. Hybrid Harness Profiles & KV-Cache-Safe Static Catalog
# ---------------------------------------------------------------------------

def test_hybrid_profile_resolution_and_provider_api(actor):
    c, w, u = actor
    b = f'/workspaces/{w}'
    # Auto heuristics
    assert resolve_profile(SimpleNamespace(kind='openai', model='gpt-4o', harness_profile='auto')) == 'standard'
    assert resolve_profile(SimpleNamespace(kind='gemini', model='gemini-2.5-flash', harness_profile='auto')) == 'standard'
    assert resolve_profile(SimpleNamespace(kind='ollama', model='qwen3:8b', harness_profile='auto')) == 'compact'
    assert resolve_profile(SimpleNamespace(kind='ollama', model='gemma4:e4b', harness_profile='auto')) == 'compact'
    assert resolve_profile(SimpleNamespace(kind='ollama', model='llama3.3:70b', harness_profile='auto')) == 'compact'
    # Explicit overrides
    assert resolve_profile(SimpleNamespace(kind='ollama', model='qwen3:8b', harness_profile='standard')) == 'standard'
    assert resolve_profile(SimpleNamespace(kind='openai', model='gpt-4o', harness_profile='compact')) == 'compact'
    assert capabilities(SimpleNamespace(kind='openai', model='gpt-4o', harness_profile='auto')) == STANDARD
    assert capabilities(SimpleNamespace(kind='ollama', model='qwen3:8b', harness_profile='auto')) == COMPACT

    # Provider CRUD serialization + validation
    r = c.post(b + '/providers', json={'kind': 'ollama', 'model': 'qwen3:8b', 'task': 'chat', 'harness_profile': 'standard'})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body['harness_profile'] == 'standard' and body['effective_harness_profile'] == 'standard'
    pid = body['id']
    r2 = c.put(b + '/providers/' + pid, json={'kind': 'ollama', 'model': 'qwen3:8b', 'task': 'chat', 'harness_profile': 'auto'})
    assert r2.status_code == 200 and r2.json()['effective_harness_profile'] == 'compact'
    assert c.put(b + '/providers/' + pid, json={'kind': 'ollama', 'model': 'qwen3:8b', 'task': 'chat', 'harness_profile': 'bogus'}).status_code == 422


def test_standard_profile_kv_cache_immutable_prefix_and_parallel_reads(actor, monkeypatch):
    c, w, u, b, cid = setup(actor)
    c.put(b + '/ai/settings', json={'cloud_enabled': True})
    with SessionLocal.begin() as db:
        db.add(Provider(workspace_id=w, kind='openai', model='gpt-4o', task='chat', harness_profile='standard', retries=0))
    monkeypatch.setattr(ai, 'target', lambda p: ('https://api.example.test/v1', {}, {}))
    calls = []
    batch = {
        'tool_calls': [
            {'id': 'call_1', 'type': 'function', 'function': {'name': 'fetch_finance', 'arguments': json.dumps({'resource': 'balances'})}},
            {'id': 'call_2', 'type': 'function', 'function': {'name': 'calculate', 'arguments': json.dumps({'operation': 'savings_rate', 'income': 50000, 'expense': 30000})}},
        ]
    }
    responses = [batch, {'content': 'ยอดสุทธิ 0.00 บาท อัตราออมตัวอย่างอยู่ที่ 40% ค่ะ'}]
    real = httpx.Client

    def handler(req):
        body = json.loads(req.content)
        calls.append(body)
        return httpx.Response(200, json={'choices': [{'message': responses.pop(0)}]})

    monkeypatch.setattr(ai.httpx, 'Client', lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    say(c, b, cid, 'ช่วยเช็กยอดและคิดอัตราออมให้หน่อย')
    while run_once():
        pass
    assert len(calls) == 2
    # KV-cache safety: system prompt and full 8-tool catalog are byte-identical across rounds!
    assert calls[0]['messages'][0] == calls[1]['messages'][0]
    assert calls[0]['tools'] == calls[1]['tools']
    assert tuple(t['function']['name'] for t in calls[0]['tools']) == STANDARD_TOOL_NAMES
    assert calls[0]['parallel_tool_calls'] is True
    assert 'load_toolkit' not in {t['function']['name'] for t in calls[0]['tools']}
    tool_msgs = [m for m in calls[1]['messages'] if m['role'] == 'tool']
    assert [m['tool_call_id'] for m in tool_msgs] == ['call_1', 'call_2']
    assert json.loads(tool_msgs[1]['content'])['savings_rate_percent'] == '40.00'


def test_compact_protocol_does_not_duplicate_full_json_schema_in_system_prompt():
    tools = catalog_for_profile('compact', set(), has_images=False)
    msgs = protocol_messages([{'role': 'system', 'content': 'sys'}, {'role': 'user', 'content': 'hi'}], tools)
    sys_text = msgs[0]['content']
    assert '"additionalProperties"' not in sys_text
    assert 'Available tools:' in sys_text


# ---------------------------------------------------------------------------
# 2. Tiered Trust, Conceptual Advice, Polite Thai Capture & Natural Routing
# ---------------------------------------------------------------------------

def test_tiered_trust_allows_conceptual_advice_and_blocks_personal_guessing():
    advice = 'แนะนำกฎ 50/30/20 ครับ ถ้าเงินเดือน 30,000 บาท แบ่งเก็บ 20% คือ 6,000 บาทต่อเดือน ส่วนดอกเบี้ยบัตรเครดิตอยู่ที่ประมาณ 16% ต่อปี'
    assert general_reply(advice, 'แนะนำการแบ่งเงินออมหน่อย') == advice
    # Personal balance guess without tool read must still be rejected!
    assert general_reply('ตอนนี้ยอดเงินในบัญชีของคุณเหลือ 50,000 บาทค่ะ', 'ตอนนี้ฉันมีเงินเท่าไหร่') != 'ตอนนี้ยอดเงินในบัญชีของคุณเหลือ 50,000 บาทค่ะ'
    # False write claim must still be rejected!
    assert general_reply('บันทึกค่ากาแฟ 80 บาทเรียบร้อยแล้วค่ะ', 'ช่วยจดกาแฟ 80 บาท') != 'บันทึกค่ากาแฟ 80 บาทเรียบร้อยแล้วค่ะ'


def test_polite_thai_capture_natural_cancel_and_memory_reach_llm(assistant):
    c, w, u, b, cid, wallet, cat, state, post, send = assistant
    # 1) Polite Thai capture with question marker "ได้ไหม?" must produce a real draft!
    state['responses'] = [tool('prepare_transaction', dict(intent='create', kind='expense', description='กาแฟ', amount=8000, account_id=wallet, category_id=cat))]
    reply = send('ซื้อกาแฟ 80 บาท เงินสด ได้ไหม?')
    assert 'กรุณาตรวจสอบ' in reply['content'] and '฿80.00' in reply['content']
    say(c, b, cid, 'ยกเลิก')

    # 2) Natural sentence starting with "ยกเลิก..." (when no pending action) must reach LLM!
    state['responses'] = [{'content': 'เข้าใจแล้วค่ะ ต้องการจดรายการยกเลิก Netflix หรือปรับรายการประจำคะ?'}]
    reply2 = send('ยกเลิกสมาชิก Netflix 299 บาทให้หน่อย')
    assert 'Netflix' in reply2['content']

    # 3) Natural "จำไว้ว่า..." that doesn't match regex preference must reach LLM!
    state['responses'] = [{'content': 'รับทราบค่ะ เงินเดือนออกทุกวันที่ 25 นะคะ'}]
    reply3 = send('จำไว้ว่าเงินเดือนออกวันที่ 25 นะ')
    assert 'วันที่ 25' in reply3['content']


# ---------------------------------------------------------------------------
# 3. All 7 Accounting Capability Upgrades
# ---------------------------------------------------------------------------

def test_capability_1_full_budgets_and_workspace_snapshot(assistant):
    c, w, u, b, cid, wallet, cat, state, post, send = assistant
    month = today().strftime('%Y-%m')
    cat2 = c.post(b + '/accounts', json={'name': 'บันเทิง', 'kind': 'expense'}).json()['id']
    c.put(b + f'/budgets/{month}/{cat}', json={'amount': 100000})
    post(25000, 'ข้าวกลางวัน')
    assert c.post(b + '/transactions', json=dict(kind='expense', description='ดูหนัง', amount=15000, account_id=wallet, category_id=cat2, occurred_on=today().isoformat(), idempotency_key=str(uuid.uuid4()))).status_code == 200
    c.post(b + '/goals', json=dict(name='กองทุนฉุกเฉิน', target=5000000, idempotency_key=str(uuid.uuid4())))
    with SessionLocal.begin() as db:
        room = db.get(Conversation, cid)
        job = SimpleNamespace(workspace_id=w, user_id=u.id, payload={'conversation_id': cid, 'text': 'ดูงบเดือนนี้'})
        res = fetch_read(db, room, job, json.dumps({'resource': 'budgets', 'period': month}))
        assert res['facts']['unbudgeted_expense'] == '150.00 บาท'
        assert res['budget_items'][0]['category_id'] == cat
        assert res['budget_items'][0]['remaining_satang'] == 75000
        snap = json.loads(workspace_snapshot(db, w, u.id, workspace_name='บัญชีส่วนตัว'))
        assert snap['workspace_name'] == 'บัญชีส่วนตัว'
        assert snap['current_month_budgets'] == 1
        assert snap['active_goals'][0]['name'] == 'กองทุนฉุกเฉิน'


def test_capability_2_reversal_cross_kind_edit_and_natural_target(assistant):
    c, w, u, b, cid, wallet, cat, state, post, send = assistant
    income_cat = next(a['id'] for a in c.get(b + '/accounts').json() if a['kind'] == 'income')
    e1 = post(9000, 'กาแฟผิดประเภท')
    e2 = post(5000, 'รายการจะยกเลิก')

    # Cross-kind edit (expense -> income) via natural selection (no "รายการที่ N" needed)
    state['responses'] = [
        tool('fetch_finance', {'resource': 'transactions', 'q': 'กาแฟผิดประเภท'}),
        tool('prepare_correction', {'entry_id': e1, 'mode': 'edit', 'changes': {'kind': 'income', 'category_id': income_cat}, 'reason': 'ลงผิดประเภทจริง ๆ เป็นรายรับ'}),
    ]
    rev = send('แก้รายการกาแฟผิดประเภทเป็นรายรับหน่อย')
    assert 'กรุณาตรวจสอบ' in rev['content']
    confirmed = say(c, b, cid, 'ยืนยัน')
    assert 'แก้ไข' in confirmed and 'เก็บประวัติเดิม' in confirmed
    assert c.get(b + '/transactions/' + e1).json()['status'] == 'corrected'
    assert c.get(b + '/transaction-report').json()['income'] == 9000

    # Void / reverse transaction (mode="reverse")
    state['responses'] = [
        tool('fetch_finance', {'resource': 'transactions', 'q': 'รายการจะยกเลิก'}),
        tool('prepare_correction', {'entry_id': e2, 'mode': 'reverse', 'reason': 'ลงซ้ำขอยกเลิก'}),
    ]
    rev2 = send('ช่วยยกเลิกรายการจะยกเลิกหน่อย')
    assert 'กลับรายการ' in rev2['content'] and 'กรุณาตรวจสอบ' in rev2['content']
    say(c, b, cid, 'ยืนยัน')
    assert c.get(b + '/transactions/' + e2).json()['status'] == 'reversed'
    assert c.get(b + '/transaction-report').json()['expense'] == 0


def test_capability_3_as_of_balances_analytics_insights_calendar_and_calculator(assistant, monkeypatch):
    from app import reporting, semantic_assistant
    from app.semantic_assistant import Window
    monkeypatch.setattr(reporting, 'today', lambda: date(2026, 10, 14))
    monkeypatch.setattr(semantic_assistant, 'today', lambda: date(2026, 10, 14))
    c, w, u, b, cid, wallet, cat, state, post, send = assistant
    income_cat = next(a['id'] for a in c.get(b + '/accounts').json() if a['kind'] == 'income')
    # Sep income 1000, Oct expense 250
    assert c.post(b + '/transactions', json=dict(kind='income', description='เงินเดือน', amount=100000, account_id=wallet, category_id=income_cat, occurred_on='2026-09-25', idempotency_key=str(uuid.uuid4()))).status_code == 200
    post(25000, 'ค่าอาหารตุลา', '2026-10-10')

    # Historical as-of balance (as of 2026-09-30 should be 1,000.00; current is 750.00)
    with SessionLocal.begin() as db:
        room = db.get(Conversation, cid)
        job = SimpleNamespace(workspace_id=w, user_id=u.id, payload={'conversation_id': cid, 'text': 'ยอด ณ สิ้น ก.ย.'})
        hist = fetch_read(db, room, job, json.dumps({'resource': 'balances', 'as_of': '2026-09-30'}))
        assert hist['facts']['net'] == '1,000.00 บาท'
        curr = fetch_read(db, room, job, json.dumps({'resource': 'balances'}))
        assert curr['facts']['net'] == '750.00 บาท'
        # Savings rate & 5-year range & insights
        sr = fetch_read(db, room, job, json.dumps({'resource': 'analytics', 'operation': 'summary', 'metric': 'savings_rate', 'period': {'start': '2022-01-01', 'end': '2026-10-14'}}))
        assert sr['facts']['savings_rate'] == '75.00%'
        ins = fetch_read(db, room, job, json.dumps({'resource': 'insights', 'period': 'เดือนนี้'}))
        assert ins['resource'] == 'insights' and 'facts' in ins

    # Rich Thai calendar expressions
    assert bounds(Window.model_validate(parse_calendar('ก.ย. 2569'))) == (date(2026, 9, 1), date(2026, 9, 30))
    assert bounds(Window.model_validate(parse_calendar('ไตรมาส 1 2569'))) == (date(2026, 1, 1), date(2026, 3, 31))
    assert bounds(Window.model_validate(parse_calendar('ปีนี้'))) == (date(2026, 1, 1), date(2026, 10, 14))
    assert bounds(Window.model_validate(parse_calendar('3 เดือนล่าสุด'))) == (date(2026, 8, 1), date(2026, 10, 14))

    # Deterministic calculator tool
    assert run_calc(json.dumps({'operation': 'evaluate', 'expression': '(15000 - 3250) / 4'}))['result'] == '2937.50'
    assert run_calc(json.dumps({'operation': 'percent_change', 'previous': 200, 'current': 250}))['change_percent'] == '25.00'
    assert run_calc(json.dumps({'operation': 'installment', 'principal': 12000, 'annual_rate_percent': 0, 'months': 12}))['monthly_payment'] == '1000.00'
    assert run_calc(json.dumps({'operation': 'goal_projection', 'target': 60000, 'saved': 10000, 'monthly_contribution': 5000}))['months_needed'] == 10
    assert run_calc(json.dumps({'operation': 'evaluate', 'expression': '__import__("os").system("id")'})).get('error')


def test_capability_4_allocate_goal_edit_recurring_and_lookups(assistant):
    c, w, u, b, cid, wallet, cat, state, post, send = assistant
    gid = c.post(b + '/goals', json=dict(name='MacBook', target=5000000, idempotency_key=str(uuid.uuid4()))).json()['id']
    rid = c.post(b + '/recurring', json=dict(description='ค่าเน็ต', kind='expense', amount=59900, account_id=wallet, category_id=cat, frequency='monthly', start_on=today().isoformat(), idempotency_key=str(uuid.uuid4()))).json()['id']

    state['responses'] = [
        tool('load_toolkit', {'toolkit': 'management'}),
        tool('prepare_management_plan', {
            'operations': [
                {'operation': 'allocate_goal', 'goal_id': gid, 'amount': 500000, 'kind': 'add', 'note': 'ออมเดือนนี้'},
                {'operation': 'edit_recurring', 'rule_id': rid, 'kind': 'expense', 'amount': 69900, 'description': 'ค่าเน็ตไฟเบอร์', 'account_id': wallet, 'category_id': cat},
            ]
        }),
    ]
    rev = send('ออมเข้าเป้า MacBook 5,000 และปรับค่าเน็ตเป็น 699')
    assert 'แผนจัดการ 2 ขั้นตอน' in rev['content']
    say(c, b, cid, 'ยืนยัน')
    assert c.get(b + '/goals').json()['items'][0]['allocated'] == 500000
    assert c.get(b + '/recurring').json()[0]['amount'] == 69900

    with SessionLocal() as db:
        room = db.get(Conversation, cid)
        gm = lookup_read(db, room, json.dumps({'queries': [{'resource': 'goal_movements', 'target_id': gid}]}))['results'][0]
        assert gm['items'][0]['signed_amount'] == 500000
        rh = lookup_read(db, room, json.dumps({'queries': [{'resource': 'recurring_history', 'target_id': rid}]}))['results'][0]
        assert rh['resource'] == 'recurring_history'


def test_capability_5_and_6_and_7_inbox_reconcile_and_opening_balance(assistant):
    c, w, u, b, cid, wallet, cat, state, post, send = assistant

    # Cap 7: Opening balance via prepare_transaction
    state['responses'] = [tool('prepare_transaction', dict(intent='create', kind='opening', description='ยอดตั้งต้นเงินสด', amount=500000, account_id=wallet))]
    rev = send('ตั้งยอดยกมาเงินสด 5,000 บาท')
    assert 'ยอดยกมา' in rev['content'] and '฿5,000.00' in rev['content']
    say(c, b, cid, 'ยืนยัน')
    assert next(a for a in c.get(b + '/accounts').json() if a['id'] == wallet)['balance'] == 500000

    # Cap 5: AI Inbox lookup + prepare_inbox_action (confirm)
    with SessionLocal.begin() as db:
        p = Proposal(workspace_id=w, description='สลิปค่าน้ำ', amount=12000, kind='expense', status='pending')
        db.add(p)
        db.flush()
        pid = p.id
    with SessionLocal() as db:
        room = db.get(Conversation, cid)
        found = lookup_read(db, room, json.dumps({'queries': [{'resource': 'inbox_proposals'}]}))['results'][0]
        assert found['items'][0]['id'] == pid
    state['responses'] = [
        tool('load_toolkit', {'toolkit': 'inbox'}),
        tool('prepare_inbox_action', {'items': [{'action': 'confirm', 'proposal_id': pid, 'account_id': wallet, 'category_id': cat}]}),
    ]
    rev_in = send('ยืนยันข้อเสนอค่าน้ำใน Inbox หน่อย')
    assert 'กรุณาตรวจสอบ' in rev_in['content'] and 'สลิปค่าน้ำ' in rev_in['content']
    say(c, b, cid, 'ยืนยัน')
    with SessionLocal() as db:
        assert db.get(Proposal, pid).status == 'confirmed'

    # Cap 6: Statement import lookup + reconcile_statement (using real CSV upload API!)
    csv_body = f'date,description,amount,type\n{today().isoformat()},รายการยังไม่ลง,350.00,expense\n{today().isoformat()},สลิปค่าน้ำ,120.00,expense\n'
    uploaded = c.post(b + '/imports/preview', files={'file': ('oct.csv', csv_body.encode(), 'text/csv')}, data={'account_id': wallet})
    assert uploaded.status_code == 200, uploaded.text
    imp_id = uploaded.json()['id']
    state['responses'] = [
        tool('load_toolkit', {'toolkit': 'statement'}),
        tool('reconcile_statement', {'import_id': imp_id}),
        {'content': 'พบ 1 รายการที่ยังไม่จับคู่ใน Statement ยอด 350.00 บาทค่ะ'},
    ]
    rec = send('ช่วยกระทบยอด statement ล่าสุดให้หน่อย')
    assert '350.00' in rec['content']
    tool_out = result(state['calls'][-1])
    assert tool_out['found'] is True and tool_out['counts']['new'] == 1 and tool_out['counts']['possible'] == 1
    assert any(r['type'] == 'statement' for r in rec['references'])


# ---------------------------------------------------------------------------
# 4. Adaptive Vision Pipeline (Standard 1-call vs Compact 2-stage retry cache)
# ---------------------------------------------------------------------------

def test_adaptive_vision_compact_caches_ocr_across_retries(actor, monkeypatch):
    from test_receipt_reader import extracted, image
    c, w, u, b, cid = setup(actor)
    accounts = c.get(b + '/accounts').json()
    wallet = next(a['id'] for a in accounts if a['kind'] == 'asset')
    cat = next(a['id'] for a in accounts if a['kind'] == 'expense')
    with SessionLocal.begin() as db:
        db.add(Provider(workspace_id=w, kind='ollama', model='qwen3:8b', task='chat', supports_images=True, retries=1, harness_profile='compact'))

    ocr_calls = 0
    chat_calls = 0
    real = httpx.Client

    def handler(req):
        nonlocal ocr_calls, chat_calls
        body = json.loads(req.content)
        if body.get('response_format', {}).get('json_schema', {}).get('name') == 'receipt_reading':
            ocr_calls += 1
            return extracted(paid_amount='100.00', date_text=today().isoformat())
        chat_calls += 1
        if chat_calls == 1:
            return httpx.Response(503, json={'error': 'transient'})
        return httpx.Response(200, json={'choices': [{'message': tool('prepare_transaction', dict(intent='create', kind='expense', description='อาหาร', amount=10000, account_id=wallet, category_id=cat))}]})

    monkeypatch.setattr(ai.httpx, 'Client', lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    c.post(b + f'/conversations/{cid}/images', files={'file': image()}, data={'text': 'จดจากสลิป'})
    while run_once():
        pass
    assert ocr_calls == 1 and chat_calls == 2
    assert 'กรุณาตรวจสอบ' in c.get(b + f'/conversations/{cid}/messages').json()[-1]['content']


# ---------------------------------------------------------------------------
# 5. Worker Concurrency Helpers & Redis Stop / Wakeup
# ---------------------------------------------------------------------------

def test_worker_scope_lock_key_wakeup_and_redis_stop(monkeypatch):
    chat_job = SimpleNamespace(id='j1', task='chat', payload={'conversation_id': 'room-1'})
    inbox_job = SimpleNamespace(id='j2', task='extract', payload={})
    assert _scope_lock_key(chat_job) == 'room:room-1'
    assert _scope_lock_key(inbox_job) == 'job:j2'

    called = []
    monkeypatch.setattr(worker.redis, 'blpop', lambda key, timeout=1: called.append((key, timeout)) or ('sf:wakeup', '1'))
    assert wait_for_wakeup(timeout=1.0) is True
    assert called == [('sf:wakeup', 1)]

    store = {}
    chat_stop._redis_backoff_until = 0.0
    monkeypatch.setattr(chat_stop.redis, 'set', lambda k, v, ex=None: store.__setitem__(k, v) or True)
    monkeypatch.setattr(chat_stop.redis, 'get', lambda k: store.get(k))
    monkeypatch.setattr(chat_stop.redis, 'publish', lambda *a, **kw: 1)
    chat_stop.signal_stop('job-xyz')
    with pytest.raises(chat_stop.Stopped):
        chat_stop.check(SimpleNamespace(id='job-xyz', task='chat', workspace_id='w', payload={'conversation_id': 'room-1'}), force=True)


# ---------------------------------------------------------------------------
# 6. Interactive Confirmation UX (Web Atomic Endpoints + Telegram Keyboards)
# ---------------------------------------------------------------------------

def test_web_interactive_draft_card_ui_state_and_atomic_action_endpoints(assistant):
    c, w, u, b, cid, wallet, cat, state, post, send = assistant
    # 1) Clarification choices exposed in /messages/page
    state['responses'] = [tool('prepare_transaction', dict(intent='create', kind='expense', description='หนังสือ', amount=18000, account_id=wallet))]
    send('จดหนังสือ 180')
    page = c.get(b + f'/conversations/{cid}/messages/page').json()
    assert page['clarification']['field'] == 'category_id'
    assert any(ch['value'] == 'อาหารและเครื่องดื่ม' for ch in page['clarification']['choices'])

    # 2) Pending action exposed in /messages/page + atomic confirm endpoint
    say(c, b, cid, 'อาหารและเครื่องดื่ม')
    page2 = c.get(b + f'/conversations/{cid}/messages/page').json()
    pa = page2['pending_action']
    assert pa and pa['id'] and pa['code'] and pa['expires_at']
    aid = pa['id']

    # Foreign workspace cannot confirm
    other_ws = c.post('/workspaces', json={'name': 'Other'}).json()['id']
    assert c.post(f'/workspaces/{other_ws}/conversations/{cid}/actions/{aid}/confirm').status_code == 404

    # Atomic confirm posts transaction once & clears pending_action
    ok = c.post(b + f'/conversations/{cid}/actions/{aid}/confirm')
    assert ok.status_code == 200 and 'บันทึกรายการเรียบร้อย' in ok.json()['message']
    assert count(w) == 1
    # Replay is idempotent — never double posts
    replay = c.post(b + f'/conversations/{cid}/actions/{aid}/confirm')
    assert replay.status_code == 200 and count(w) == 1

    # 3) Atomic cancel endpoint
    state['responses'] = [tool('prepare_transaction', dict(intent='create', kind='expense', description='ชาเขียว', amount=6500, account_id=wallet, category_id=cat))]
    send('จดชาเขียว 65')
    aid2 = c.get(b + f'/conversations/{cid}/messages/page').json()['pending_action']['id']
    cancelled = c.post(b + f'/conversations/{cid}/actions/{aid2}/cancel')
    assert cancelled.status_code == 200 and count(w) == 1
    assert c.get(b + f'/conversations/{cid}/messages/page').json()['pending_action'] is None


def test_telegram_inline_keyboard_delivery_and_callback_confirm(channel):
    from app.telegram_chat import deliver_once, resolve_callback
    c, w, u, b, wallet, cat, state, tid, capture, process = channel
    state['responses'] = [tool('prepare_transaction', dict(intent='create', kind='expense', amount=9500, description='ชานม', account_id=wallet, category_id=cat, occurred_on=today().isoformat()))]
    capture(1, 'จดชานม 95')
    process()

    captured_kwargs = []

    class KeyboardSender(Sender):
        async def send_message(self, tid_, text, **kwargs):
            captured_kwargs.append(kwargs)
            await super().send_message(tid_, text, **kwargs)

    bot = KeyboardSender()
    assert asyncio.run(deliver_once(bot))
    markup = captured_kwargs[0].get('reply_markup')
    assert markup is not None and markup.inline_keyboard
    confirm_cb = markup.inline_keyboard[0][0].callback_data
    assert confirm_cb.startswith('cb:confirm:')
    with SessionLocal.begin() as db:
        reply = resolve_callback(db, tid, 'cb-id-1', confirm_cb)
    assert 'บันทึกรายการเรียบร้อย' in reply
    assert len(c.get(b + '/transactions').json()) == 1


# ---------------------------------------------------------------------------
# 7. Harness Hardening & Small-Model Fixes (Phase 2 Regression Tests)
# ---------------------------------------------------------------------------

def test_stream_options_error_field_and_runtime_retry():
    from app.ai_errors import ensure_response
    resp = httpx.Response(
        400,
        json={'error': {'message': 'Unknown parameter: stream_options', 'param': 'stream_options'}},
    )
    with pytest.raises(ai.AIRequestError if hasattr(ai, 'AIRequestError') else Exception) as exc:
        ensure_response(resp)
    assert exc.value.field == 'stream_options'


def test_compact_vs_standard_instruction_and_draft_hints(actor):
    from app.assistant_context import instruction
    c, w, u = actor
    with SessionLocal() as db:
        compact_prompt = instruction(db, w, profile='compact')
        standard_prompt = instruction(db, w, profile='standard')
    assert 'Sequential Tool Calls' in compact_prompt
    assert 'load_toolkit' in compact_prompt
    assert 'description' in compact_prompt
    assert 'do not batch parallel calls' in compact_prompt
    assert 'Parallel & Efficient Reads' in standard_prompt
    tools = catalog_for_profile('compact', set(), has_images=False)
    pt = next(t for t in tools if t['function']['name'] == 'prepare_transaction')
    assert 'description' in pt['function']['parameters']['properties']['description']


def test_sse_null_type_thought_stripping_and_allow_unknown_tools():
    from app.assistant_response import completion, read_stream, visible, visible_stream_prefix
    assert visible('<thought>hidden</thought>คำตอบจริง') == 'คำตอบจริง'
    assert visible('<|thought|>secret<|thought|>ตอบ') == 'ตอบ'
    assert visible_stream_prefix('สวัสดี <thought>กำลังคิด') == 'สวัสดี '
    assert visible_stream_prefix('สวัสดี <|thought|>กำลังคิด') == 'สวัสดี '
    frames = [
        {'choices': [{'delta': {'tool_calls': [{'index': 0, 'id': 'c1', 'type': None, 'function': {'name': 'fetch_finance', 'arguments': '{"resource":'}}]}}]},
        {'choices': [{'delta': {'tool_calls': [{'index': 0, 'type': '', 'function': {'name': '', 'arguments': '"balances"}'}}]}, 'finish_reason': 'tool_calls'}]},
    ]
    sse_resp = httpx.Response(200, headers={'content-type': 'text/event-stream'}, text=''.join('data: ' + json.dumps(f) + '\n\n' for f in frames) + 'data: [DONE]\n\n')
    parsed = read_stream(sse_resp, SimpleNamespace(payload={}))
    assert parsed.tool_name == 'fetch_finance' and json.loads(parsed.draft) == {'resource': 'balances'}
    unknown = {'tool_calls': [{'id': 'u1', 'type': 'function', 'function': {'name': 'totally_unknown_tool', 'arguments': '{}'}}]}
    with pytest.raises(ValueError):
        completion(unknown)
    allowed = completion(unknown, allow_unknown_tools=True)
    assert allowed.tool_name == 'totally_unknown_tool'


def test_named_references_accepts_scoped_uuid_and_rejects_foreign_uuid(assistant):
    from app.chat_dialogue import named_references
    c, w, u, b, cid, wallet, cat, state, post, send = assistant
    other_ws = c.post('/workspaces', json={'name': 'Foreign WS'}).json()['id']
    foreign_wallet = next(a['id'] for a in c.get(f'/workspaces/{other_ws}/accounts').json() if a['kind'] == 'asset')
    with SessionLocal() as db:
        room = db.get(Conversation, cid)
        resolved = json.loads(named_references(db, room, json.dumps({'intent': 'create', 'kind': 'expense', 'account': wallet, 'category': cat})))
        assert resolved['account_id'] == wallet and resolved['category_id'] == cat
        with pytest.raises(ValueError):
            named_references(db, room, json.dumps({'intent': 'create', 'kind': 'expense', 'account': foreign_wallet}))
        with pytest.raises(ValueError):
            named_references(db, room, json.dumps({'intent': 'create', 'kind': 'expense', 'account': cat}))


def test_strict_numbers_compact_vs_standard_and_group_by_normalization(assistant):
    from app.assistant_data import natural, FetchArgumentError
    c, w, u, b, cid, wallet, cat, state, post, send = assistant
    post(12000, 'กาแฟ')
    with SessionLocal.begin() as db:
        room = db.get(Conversation, cid)
        job = SimpleNamespace(workspace_id=w, user_id=u.id, payload={'conversation_id': cid, 'text': 'สรุปรายจ่าย'})
        res = fetch_read(db, room, job, json.dumps({'resource': 'analytics', 'group_by': 'account'}))
        assert res['resource'] == 'analytics' and res['ranking'][0]['amount_satang'] == 12000
        with pytest.raises(FetchArgumentError) as exc:
            fetch_read(db, room, job, json.dumps({'resource': 'summary', 'group_by': 'account'}))
        assert any(i['field'] == 'resource' for i in exc.value.issues)
        # Compact strict_numbers blocks satang-confused / hallucinated THB amounts
        with pytest.raises(ValueError, match='unverified_amount'):
            natural(job, 'ยอดใช้จ่ายของคุณคือ 12,000.00 บาทค่ะ', strict_numbers=True)
        # Accepts verified amount and calculate outputs
        assert '120.00' in natural(job, 'ยอดใช้จ่ายคือ 120.00 บาทค่ะ', strict_numbers=True)
        job._calc_values = ['40.00']
        assert '40.00' in natural(job, 'ยอดใช้จ่าย 120 บาท เฉลี่ย 40.00 บาทค่ะ', strict_numbers=True)
        # Standard mode keeps relaxed Tiered Trust
        assert '999.00' in natural(job, 'ยอดสมมติเปรียบเทียบ 999.00 บาทค่ะ', strict_numbers=False)


def test_runtime_resets_structured_after_repair_and_guides_unloaded_toolkit(assistant):
    c, w, u, b, cid, wallet, cat, state, post, send = assistant
    state['responses'] = [
        tool('prepare_management_plan', {'operations': []}),
        {'content': 'กำลังโหลดเครื่องมือจัดการให้ค่ะ'},
    ]
    # First call fails with toolkit_not_loaded (repairable, not crash)
    reply = send('ช่วยจัดการเป้าหมายให้หน่อย')
    assert len(state['calls']) >= 2
    first_tool_msg = next(json.loads(m['content']) for m in state['calls'][1]['messages'] if m['role'] == 'tool')
    assert first_tool_msg['error'] == 'toolkit_not_loaded'
    assert 'load_toolkit' in first_tool_msg['message']


def test_ai_sandbox_uses_inlined_production_catalog():
    from app.ai_sandbox import Sandbox
    for case in ('balance', 'monthly', 'transaction', 'receipt'):
        tools = Sandbox(case, profile='compact').tools
        encoded = json.dumps(tools)
        assert '$ref' not in encoded and '$defs' not in encoded


# ---------------------------------------------------------------------------
# 8. Round 2 Normalization & Context-Aware Partial Draft Tests
# ---------------------------------------------------------------------------

def test_normalize_batch_inherits_shared_defaults_and_rejects_conflicts(assistant):
    from app.assistant_tools import validate_draft
    from app.chat_dialogue import resolve
    c, w, u, b, cid, wallet, cat, state, post, send = assistant
    with SessionLocal.begin() as db:
        room = db.get(Conversation, cid)
        shared_batch = json.dumps({
            'intent': 'create',
            'kind': 'expense',
            'account_id': wallet,
            'category_id': cat,
            'occurred_on': today().isoformat(),
            'transactions': [
                {'description': 'ข้าว', 'amount': 5500},
                {'description': 'น้ำ', 'amount': 2000},
            ],
        })
        assert validate_draft(db, room, 'prepare_transaction', shared_batch) is None
        reply = resolve(db, room, u.id, shared_batch)
        assert '2 รายการ' in reply and '฿55.00' in reply and '฿20.00' in reply

        # Root amount/description mixed with batch MUST still fail closed!
        mixed_amount = json.dumps({
            'intent': 'create',
            'amount': 7500,
            'transactions': [
                {'kind': 'expense', 'description': 'ข้าว', 'amount': 5500},
                {'kind': 'expense', 'description': 'น้ำ', 'amount': 2000},
            ],
        })
        err1 = validate_draft(db, room, 'prepare_transaction', mixed_amount)
        assert err1 and err1['issues'][0]['field'] == 'transactions'

        # Conflicting shared field between root and item MUST still fail closed!
        conflict = json.dumps({
            'intent': 'create',
            'kind': 'expense',
            'transactions': [
                {'kind': 'income', 'description': 'ข้าว', 'amount': 5500},
                {'kind': 'expense', 'description': 'น้ำ', 'amount': 2000},
            ],
        })
        err2 = validate_draft(db, room, 'prepare_transaction', conflict)
        assert err2 and err2['issues'][0]['field'] == 'transactions'
    assert c.get(b + '/transaction-report').json()['total'] == 0


def test_single_item_merges_duplicate_root_fields_and_rejects_conflicts(assistant):
    from app.assistant_tools import validate_draft
    from app.chat_dialogue import resolve
    c, w, u, b, cid, wallet, cat, state, post, send = assistant
    with SessionLocal.begin() as db:
        room = db.get(Conversation, cid)
        dup_single = json.dumps({
            'intent': 'create',
            'kind': 'expense',
            'description': 'กาแฟ',
            'amount': 8000,
            'account_id': wallet,
            'category_id': cat,
            'transactions': [
                {'kind': 'expense', 'description': 'กาแฟ', 'amount': 8000, 'account_id': wallet, 'category_id': cat},
            ],
        })
        assert validate_draft(db, room, 'prepare_transaction', dup_single) is None
        reply = resolve(db, room, u.id, dup_single)
        assert 'กรุณาตรวจสอบ' in reply and '฿80.00' in reply

        conflict = json.dumps({
            'intent': 'create',
            'amount': 8000,
            'transactions': [
                {'kind': 'expense', 'description': 'กาแฟ', 'amount': 9000, 'account_id': wallet, 'category_id': cat},
            ],
        })
        err = validate_draft(db, room, 'prepare_transaction', conflict)
        assert err and err['issues'][0]['field'] == 'transactions'
    assert c.get(b + '/transaction-report').json()['total'] == 0


def test_promises_partial_draft_context_aware():
    from app.assistant_contract import promises_partial_draft
    assert promises_partial_draft('รบกวนขอรายละเอียดเพิ่มเติม:\n1. จำนวนเงิน\n2. บัญชี\n3. หมวดหมู่', 'กินข้าวเมื่อกี้ ช่วยจดหน่อย') is True
    assert promises_partial_draft('รบกวนขอรายละเอียดเพิ่มเติม: จำนวนเงิน และบัญชี', 'เดือนนี้ใช้ไปเท่าไหร่') is False
    assert promises_partial_draft('กฎ 50/30/20 แบ่งจำนวนเงินเป็น 3 ส่วน', 'อธิบายกฎ 50/30/20 หน่อย') is False


# ---------------------------------------------------------------------------
# 9. Round 3 Fixes: State-Trap Prevention, Missing Description & Receipt Retry
# ---------------------------------------------------------------------------

def test_incompatible_other_account_blocked_and_no_followup_trap(assistant):
    from app.assistant_tools import validate_draft
    from app.chat_dialogue import resolve
    c, w, u, b, cid, wallet, cat, state, post, send = assistant
    with SessionLocal.begin() as db:
        room = db.get(Conversation, cid)
        bad_exp = json.dumps({'intent': 'create', 'kind': 'expense', 'description': 'ข้าว', 'amount': 5000, 'account_id': wallet, 'category_id': cat, 'other_account_id': wallet})
        err1 = validate_draft(db, room, 'prepare_transaction', bad_exp)
        assert err1 and err1['issues'][0]['field'] == 'other_account_id'
        bad_trf = json.dumps({'intent': 'create', 'kind': 'transfer', 'description': 'โอน', 'amount': 5000, 'account_id': wallet, 'category_id': cat})
        err2 = validate_draft(db, room, 'prepare_transaction', bad_trf)
        assert err2 and err2['issues'][0]['field'] == 'category_id'
        # Direct resolve() clears stale other_account_id so follow-up never loops
        msg = resolve(db, room, u.id, bad_exp)
        assert 'รายรับรายจ่ายใช้หมวดหมู่' in msg
        assert 'other_account_id' not in room.capture_context['ai_followup']['draft']
        follow = json.dumps({'intent': 'create', 'continue_draft': True, 'category_id': cat})
        reply = resolve(db, room, u.id, follow)
        assert 'กรุณาตรวจสอบ' in reply and '฿50.00' in reply
    assert c.get(b + '/transaction-report').json()['total'] == 0


def test_compact_missing_description_rechecked_once(assistant):
    c, w, u, b, cid, wallet, cat, state, post, send = assistant
    state['responses'] = [
        tool('prepare_transaction', {'intent': 'create', 'continue_draft': False, 'kind': 'expense', 'amount': 8000, 'account_id': wallet, 'category_id': cat}),
        tool('prepare_transaction', {'intent': 'create', 'continue_draft': False, 'kind': 'expense', 'description': 'กาแฟ', 'amount': 8000, 'account_id': wallet, 'category_id': cat}),
    ]
    reply = send('เมื่อกี้ซื้อกาแฟ 80 บาท จ่ายเงินสด ช่วยจดให้หน่อย')
    assert 'กรุณาตรวจสอบ' in reply['content'] and 'กาแฟ' in reply['content'] and '฿80.00' in reply['content']
    tool_msg = json.loads(state['calls'][1]['messages'][-1]['content'])
    assert tool_msg['error'] == 'check_missing_description'
    assert tool_msg['issues'] == [{'field': 'description', 'code': 'missing'}]


def test_receipt_retry_never_downgrades_valid_partial_reading(actor, monkeypatch):
    import time
    from app import receipt_reader
    from test_receipt_reader import image
    c, w, u = actor
    responses = [
        json.dumps(dict(currency='THB', paid_amount=None, paid_label='จำนวนเงินที่ชำระ', gross_amount=None, subsidy_or_discount=None, fee=None, date_text='๑๘ พ.ย. ๖๙', merchant='ร้านอาหาร', kind='expense', is_receipt=True)),
        json.dumps(dict(currency='unknown', paid_amount=None, paid_label=None, gross_amount=None, subsidy_or_discount=None, fee=None, date_text=None, merchant=None, kind='unknown', is_receipt=False)),
    ]
    real = httpx.Client
    def handler(req):
        return httpx.Response(200, json={'choices': [{'message': {'content': responses.pop(0)}}]})
    with SessionLocal.begin() as db:
        p = Provider(workspace_id=w, kind='ollama', model='gemma4:e4b', task='extract', supports_images=True, retries=0)
        db.add(p)
        db.flush()
        pid = p.id
    # Run receipt_reader.read in a separate read session after committing Provider so
    # PostgreSQL ai_usage.tracked_stream()'s independent billing lock on workspaces never self-deadlocks.
    with SessionLocal() as db:
        p = db.get(Provider, pid)
        job = SimpleNamespace(workspace_id=w, user_id=u.id, task='extract', payload={})
        img_obj = SimpleNamespace(id='att-1', data=image()[1])
        with real(transport=httpx.MockTransport(handler)) as client:
            res = receipt_reader.read(db, job, p, client, 'http://ollama.local/v1', {}, {}, img_obj, time.monotonic() + 60)
    assert res['document']['is_receipt'] is True
    assert res['document']['occurred_on'] == '2026-11-18'
    assert res['document']['paid_satang'] is None


# ---------------------------------------------------------------------------
# 9. v0.3.1 Streaming Thought Split, Smart Guardrails & Partial Preservation
# ---------------------------------------------------------------------------

def test_streaming_thought_holdback_dual_channel_and_tool_preamble_reset(monkeypatch):
    from app import chat_stream
    from app.assistant_response import read_stream, split_thought_blocks, visible

    events = []
    monkeypatch.setattr(chat_stream, 'publish', lambda job, kind, **kw: events.append((kind, kw)))

    # 1. Token-by-token <think> tag never leaks "<" or "<thi" into delta
    tokens = ['<', 'thi', 'nk>', 'คิด', 'วิเคราะห์', '</thi', 'nk>', 'คำตอบ', 'จริง']
    frames = [{'choices': [{'delta': {'content': t}}]} for t in tokens] + [
        {'choices': [{'delta': {}, 'finish_reason': 'stop'}]},
    ]
    sse = ''.join('data: ' + json.dumps(f) + '\n\n' for f in frames) + 'data: [DONE]\n\n'
    reply = read_stream(httpx.Response(200, headers={'content-type': 'text/event-stream'}, text=sse), SimpleNamespace(payload={}, _stream_thoughts=True))
    assert reply.content == 'คำตอบจริง'
    deltas = [kw['text'] for k, kw in events if k == 'delta']
    thoughts = [kw['text'] for k, kw in events if k == 'thought']
    assert ''.join(deltas) == 'คำตอบจริง'
    assert all('<' not in d for d in deltas)
    assert ''.join(thoughts) == 'คิดวิเคราะห์'
    assert any(k == 'progress' and kw.get('stage') == 'thinking' for k, kw in events)

    # 2. All other thought dialects + template-prefilled orphan </think>
    assert visible('<thinking>hidden</thinking>สรุป') == 'สรุป'
    assert visible('<|channel>thought\nplan<channel|>ตอบจริง') == 'ตอบจริง'
    assert visible('prefilled reasoning text\n</think>\n\nคำตอบสุดท้าย') == 'คำตอบสุดท้าย'
    vis, th = split_thought_blocks('prefilled reasoning</think>คำตอบ', streaming=True)
    assert vis == 'คำตอบ' and th == 'prefilled reasoning'

    # 3. Structured reasoning_content emits thought while encrypted details stay hidden
    events.clear()
    frames2 = [
        {'choices': [{'delta': {'reasoning_content': 'ตรวจยอด ', 'reasoning_details': [{'type': 'reasoning.encrypted', 'data': 'SECRET_BLOB'}]}}]},
        {'choices': [{'delta': {'content': 'ยอดพร้อมแล้ว'}, 'finish_reason': 'stop'}]},
    ]
    sse2 = ''.join('data: ' + json.dumps(f) + '\n\n' for f in frames2) + 'data: [DONE]\n\n'
    reply2 = read_stream(httpx.Response(200, headers={'content-type': 'text/event-stream'}, text=sse2), SimpleNamespace(payload={}, _stream_thoughts=True))
    assert reply2.content == 'ยอดพร้อมแล้ว'
    assert ''.join(kw['text'] for k, kw in events if k == 'thought') == 'ตรวจยอด '
    assert 'SECRET_BLOB' not in json.dumps(events, ensure_ascii=False)

    # 4. Preamble text followed by tool_calls immediately emits reset_draft
    events.clear()
    frames3 = [
        {'choices': [{'delta': {'content': 'เดี๋ยวขอเช็คข้อมูลให้นะคะ'}}]},
        {'choices': [{'delta': {'tool_calls': [{'index': 0, 'id': 'c1', 'type': 'function', 'function': {'name': 'fetch_finance', 'arguments': '{"resource":"balances"}'}}]}, 'finish_reason': 'tool_calls'}]},
    ]
    sse3 = ''.join('data: ' + json.dumps(f) + '\n\n' for f in frames3) + 'data: [DONE]\n\n'
    reply3 = read_stream(httpx.Response(200, headers={'content-type': 'text/event-stream'}, text=sse3), SimpleNamespace(payload={}))
    assert reply3.tool_name == 'fetch_finance'
    assert any(k == 'reset_draft' for k, _ in events)


def test_smart_guardrail_allows_advice_blocks_satang_and_wrong_ledger(assistant):
    from app.assistant_data import natural, ProseValidationError
    c, w, u, b, cid, wallet, cat, state, post, send = assistant
    post(12050, 'กาแฟ')
    with SessionLocal.begin() as db:
        room = db.get(Conversation, cid)
        job = SimpleNamespace(workspace_id=w, user_id=u.id, payload={'conversation_id': cid, 'text': 'ขอครบๆ และแนวทางหน่อย'})
        fetch_read(db, room, job, json.dumps({'resource': 'summary'}))

        # Advice with target/budget baht figures & rounded summary passes Smart Guardrail in compact mode
        advice_reply = (
            'เดือนนี้คุณมีรายจ่ายรวม 120.50 บาท (ประมาณ 121 บาท)\n\n'
            'แนวทางแนะนำ:\n'
            '- แนะนำเก็บออมเดือนละ 5,000 บาท\n'
            '- ลองตั้งงบค่าอาหารไว้ที่ 3,000 บาทต่อเดือน\n'
            '- หากลดกาแฟวันละ 60 บาท จะช่วยประหยัดเพิ่มได้มากค่ะ'
        )
        out = natural(job, advice_reply, strict_numbers=True)
        assert '5,000 บาท' in out and '3,000 บาท' in out

        # Satang 100x confusion is STILL blocked with structured error
        with pytest.raises(ProseValidationError, match='unverified_amount') as err_satang:
            natural(job, 'เดือนนี้ใช้ไป 12,050.00 บาทค่ะ', strict_numbers=True)
        assert err_satang.value.reason == 'satang_confusion'

        # Wrong anchored ledger claim is STILL blocked
        with pytest.raises(ProseValidationError, match='unverified_amount') as err_ledger:
            natural(job, 'รายจ่ายเดือนนี้ของคุณคือ 9,999.00 บาทค่ะ', strict_numbers=True)
        assert err_ledger.value.reason == 'ledger_mismatch'


def test_claims_execution_and_review_no_false_positives_on_advice():
    from app.semantic_assistant import claims_execution
    from app.assistant_contract import claims_review

    for safe_text in [
        'จากข้อมูลที่คุณบันทึกไว้แล้วเดือนนี้มี 7 รายการค่ะ',
        'หลังบันทึกรายจ่ายครบแล้ว ลองสรุปดูทุกสัปดาห์นะคะ',
        'แนะนำให้ตั้งงบและจดบันทึกรายจ่ายทุกวัน เมื่อทำต่อเนื่องแล้วจะเห็นภาพชัด',
        'การโอนเงินที่เกิดขึ้นแล้วในเดือนนี้ถือเป็นการย้ายกระเป๋า',
        'You have saved 5,000 THB this month (20% savings rate).',
        'Total amount saved so far is 25,000 THB.',
    ]:
        assert claims_execution(safe_text) is False, safe_text

    for unsafe_text in [
        'ฉันบันทึกให้เรียบร้อยแล้วค่ะ',
        'บันทึกค่ากาแฟสำเร็จ',
        'I have saved the transaction for you.',
        'Entry deleted successfully.',
    ]:
        assert claims_execution(unsafe_text) is True, unsafe_text

    assert claims_review('ถ้าอยากให้ช่วยตั้งงบ บอกได้เลยนะคะ แล้วค่อยพิมพ์ยืนยันภายหลัง') is False
    assert claims_review('หากข้อมูลถูกต้อง พิมพ์ ยืนยัน เพื่อบันทึกได้เลยค่ะ') is True


def test_output_limit_preserves_partial_answer_with_notice_and_targeted_prose_repair(assistant):
    c, w, u, b, cid, wallet, cat, state, post, send = assistant
    post(12000, 'กาแฟ')

    # 1. output_limit with usable partial text (via SSE stream) preserves the streamed answer + appends actionable notice
    long_partial = (
        'สรุปภาพรวมการเงินของคุณตอนนี้ค่ะ รายจ่ายเดือนนี้อยู่ที่ 120.00 บาท '
        'แนวทางแนะนำคือลองตั้งงบค่าอาหารไว้ที่ 3,000 บาทต่อเดือน และแบ่งออมเดือนละ 5,000 บาท'
    )
    sse_cut = (
        'data: ' + json.dumps({'choices': [{'delta': {'content': long_partial}}]}) + '\n\n'
        + 'data: ' + json.dumps({'choices': [{'delta': {}, 'finish_reason': 'length'}]}) + '\n\n'
    )
    state['responses'] = [
        tool('fetch_finance', {'resource': 'summary'}),
        httpx.Response(200, headers={'content-type': 'text/event-stream'}, text=sse_cut),
    ]
    reply = send('ขอครบๆ และแนวทางหน่อย')
    assert '3,000 บาท' in reply['content']
    assert 'output tokens' in reply['content'] or 'max_tokens' in reply['content']

    # 2. output_limit with empty visible text (cut inside <think>) returns SQL fallback + explicit notice
    state['responses'] = [
        tool('fetch_finance', {'resource': 'summary'}),
        httpx.Response(200, json={'choices': [{'message': {'content': '<think>กำลังคิดยาวมากจนเต็มเพดาน'}, 'finish_reason': 'length'}]}),
    ]
    reply2 = send('สรุปยอดเดือนนี้แบบละเอียด')
    assert 'สรุปยอดช่วง' in reply2['content']
    assert 'max_tokens' in reply2['content']

    # 3. Prose repair sends targeted feedback naming offending satang amount in system instruction without assistant prefill
    state['responses'] = [
        tool('fetch_finance', {'resource': 'summary'}),
        {'content': 'เดือนนี้รายจ่ายของคุณคือ 12,000.00 บาทค่ะ'},
        {'content': 'เดือนนี้รายจ่ายของคุณคือ 120.00 บาทค่ะ แนะนำเก็บออมเดือนละ 2,000 บาทนะคะ'},
    ]
    reply3 = send('สรุปรายจ่ายกับแนวทาง')
    assert '120.00 บาท' in reply3['content'] and '2,000 บาท' in reply3['content']
    repair_msgs = state['calls'][-1]['messages']
    assert repair_msgs[0]['role'] == 'system'
    assert '12,000.00' in repair_msgs[0]['content']
    assert repair_msgs[-1]['role'] == 'tool'


def test_diagnostics_whitelists_and_extended_timeout_bounds():
    from app.ai_diagnostics import record
    from app.schemas import ProviderInput

    job = SimpleNamespace()
    record(job, 'tool', tool='calculate', status='ok')
    record(job, 'tool', tool='reconcile_statement', status='ok')
    record(job, 'tool', tool='prepare_inbox_action', status='ok')
    record(job, 'tool', tool='fetch_finance', status='ok', resources=['insights', 'inbox_proposals', 'statements'])
    recorded_tools = [e.get('tool') for e in job._diagnostic_events]
    assert {'calculate', 'reconcile_statement', 'prepare_inbox_action', 'fetch_finance'} <= set(recorded_tools)
    assert job._diagnostic_events[-1]['resources'] == ['insights', 'inbox_proposals', 'statements']

    assert ProviderInput(kind='ollama', model='gemma4:e4b', task='chat', timeout_seconds=300).timeout_seconds == 300
    with pytest.raises(Exception):
        ProviderInput(kind='ollama', model='gemma4:e4b', task='chat', timeout_seconds=301)




