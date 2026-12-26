"""Synthetic-only evaluation using the unified fetch_finance / lookup_workspace / prepare_transaction catalog."""
import base64
import io
import json
import time
import httpx
from PIL import Image, ImageDraw
from sqlalchemy import select
from . import config
from .models import Provider
from .ai_settings import settings, target
from .ai_errors import diagnose, AIRequestError
from .assistant_lookup import Lookup
from .chat_dialogue import Suggestion
from .ai_diagnostics import record
from .assistant_limits import REQUESTS


def today():
    from .reporting import today as report_today
    return report_today()


CASH = '11111111-1111-4111-8111-111111111111'
FOOD = '22222222-2222-4222-8222-222222222222'
CASES = {'balance', 'monthly', 'transaction', 'followup', 'receipt', 'natural'}
REASONS = {'passed', 'no_provider', 'image_disabled', 'wrong_tool', 'invalid_arguments', 'wrong_amount', 'answer_mismatch', 'no_tool', 'call_limit'}
PROMPTS = {
    'natural': 'ตั้งแต่เริ่มเดือนมาจนตอนนี้เหมือนเงินไหลไปกับคาเฟ่ ช่วยไล่ให้หน่อยได้มั้ย',
    'balance': 'ตอนนี้ฉันมีเงินเท่าไร?',
    'monthly': 'เดือนนี้ใช้ไปเท่าไร?',
    'transaction': 'ช่วยจดกาแฟ 80 บาทจากเงินสด หมวดอาหาร',
    'followup': 'เงินสด หมวดอาหาร',
    'receipt': 'ช่วยจดรายการในรูปจากเงินสด หมวดอาหาร',
}


class TestFailed(ValueError):
    def __init__(self, reason, field=None):
        self.reason = reason
        self.fields = field if isinstance(field, list) else ([field] if field else [])
        self.issues = [dict(field=f, code='unsupported_filter') for f in self.fields]
        super().__init__(reason)


def fixture_image():
    image = Image.new('RGB', (500, 190), 'white')
    draw = ImageDraw.Draw(image)
    draw.text((30, 25), 'SMART FINANCE DEMO', fill='black', font_size=25)
    draw.text((30, 70), 'FOOD RECEIPT', fill='black', font_size=25)
    draw.text((30, 120), 'TOTAL THB 125.00', fill='black', font_size=30)
    out = io.BytesIO()
    image.save(out, format='PNG')
    return 'data:image/png;base64,' + base64.b64encode(out.getvalue()).decode()


def context(case):
    messages = [{
        'role': 'system',
        'content': (
            f'คุณเป็นเลขาการเงินภาษาไทยในห้องทดสอบ ใช้ข้อมูลสังเคราะห์จาก tools เท่านั้น วันนี้ {today().isoformat()}. '
            'ถามยอดปัจจุบันหรือรายเดือนใช้ fetch_finance หรือ lookup_workspace balances. '
            'ขอจดรายการใช้ prepare_transaction (intent=create, kind=expense, amount เป็นสตางค์, account_id, category_id, occurred_on). '
            'ห้ามอ้างว่าบันทึกแล้ว ต้องทวนและรอผู้ใช้ยืนยัน'
        ),
    }]
    if case == 'followup':
        messages.extend([{'role': 'user', 'content': 'ช่วยจดกาแฟ 80 บาทให้หน่อย'}, {'role': 'assistant', 'content': 'ใช้บัญชีไหนและหมวดอะไรคะ?'}])
    content = PROMPTS[case]
    if case == 'receipt':
        content = [{'type': 'text', 'text': content}, {'type': 'image_url', 'image_url': {'url': fixture_image()}}]
    return messages + [{'role': 'user', 'content': content}]


def lookup(raw):
    values = Lookup.model_validate_json(raw)
    results = []
    for query in values.queries:
        if query.cursor or (query.month and query.resource != 'budgets') or (query.kind and query.resource not in ('accounts', 'categories', 'balances')):
            raise TestFailed('invalid_arguments')
        if query.resource == 'preferences':
            results.append(dict(resource='preferences', enabled=True, expense_account_id=CASH, income_account_id=CASH, rules=[dict(keyword='กาแฟ', category_id=FOOD)], has_more=False))
            continue
        if query.resource not in ('accounts', 'categories', 'balances'):
            results.append(dict(resource=query.resource, items=[], returned=0, has_more=False, next_cursor=None))
            continue
        items = (
            [dict(id=CASH, name='เงินสด', kind='asset', balance_satang=123456), dict(id='33333333-3333-4333-8333-333333333333', name='บัตรตัวอย่าง', kind='liability', balance_satang=23456)]
            if query.resource != 'categories'
            else [dict(id=FOOD, name='อาหาร', kind='expense')]
        )
        if query.kind:
            if query.kind not in (('income', 'expense') if query.resource == 'categories' else ('asset', 'liability')):
                raise TestFailed('invalid_arguments')
            items = [x for x in items if x['kind'] == query.kind]
        if query.q:
            items = [x for x in items if query.q.strip().casefold() in x['name'].casefold()]
        row = dict(resource=query.resource, items=items[:query.limit], returned=len(items[:query.limit]), has_more=False, next_cursor=None)
        if query.resource == 'balances':
            assets = sum(x['balance_satang'] for x in items if x['kind'] == 'asset')
            debt = sum(x['balance_satang'] for x in items if x['kind'] == 'liability')
            row['summary'] = dict(assets_satang=assets, liabilities_satang=debt, net_satang=assets - debt, account_count=len(items), complete=True, scope={'q': query.q.strip(), 'kind': query.kind})
        results.append(row)
    return dict(source='workspace_backend', unit='THB_satang', results=results)


def check_draft(raw, case):
    value = Suggestion.model_validate_json(raw)
    if value.transactions:
        if len(value.transactions) != 1 or any(getattr(value, k) is not None for k in ('kind', 'description', 'amount', 'account_id', 'category_id', 'occurred_on')):
            raise TestFailed('invalid_arguments')
        value = value.transactions[0]
    if value.intent != 'create' or value.kind != 'expense' or not value.description or value.occurred_on not in (None, today()):
        raise TestFailed('invalid_arguments')
    valid_acc = str(value.account_id) == CASH or (value.account and value.account.strip() == 'เงินสด')
    valid_cat = str(value.category_id) == FOOD or (value.category and value.category.strip() == 'อาหาร')
    if not (valid_acc and valid_cat):
        raise TestFailed('invalid_arguments')
    if value.amount != (12500 if case == 'receipt' else 8000):
        raise TestFailed('wrong_amount')
    return True


class Sandbox:
    def __init__(self, case, profile='standard'):
        from types import SimpleNamespace
        from .assistant_tools import catalog_for_profile
        self.case = case
        self.last_failure = None
        self.read_used = False
        self.semantic_used = False
        self.room = SimpleNamespace(capture_context={})
        names = {'fetch_finance', 'lookup_workspace'} if case in ('balance', 'monthly', 'natural') else {'lookup_workspace', 'prepare_transaction'}
        self.tools = [t for t in catalog_for_profile(profile, active=(), has_images=(case == 'receipt'), include_uuids=True) if t['function']['name'] in names]

    def fetch(self, raw, job):
        from .assistant_data import parse_fetch, remember
        from .semantic_assistant import bounds
        value = parse_fetch(raw, PROMPTS[self.case], check_scope=False)
        if self.case == 'balance':
            if value.resource != 'balances':
                raise TestFailed('wrong_tool', 'resource')
            self.read_used = True
            facts = dict(assets='1,234.56 บาท', liabilities='234.56 บาท', net='1,000.00 บาท')
            ev = dict(facts=facts, scope='ยอดสะสมสังเคราะห์', fallback='ยอดสุทธิ 1,000.00 บาท', purpose='answer')
            remember(job, ev)
            return dict(source='synthetic_backend', scope=ev['scope'], facts=facts)
        if self.case == 'monthly':
            if value.resource not in ('summary', 'analytics', 'transactions'):
                raise TestFailed('wrong_tool', 'resource')
            self.read_used = True
            facts = dict(income='2,000.00 บาท', expense='450.00 บาท', net='1,550.00 บาท', count='3 รายการ')
            ev = dict(facts=facts, scope='รายเดือนสังเคราะห์', fallback='รายจ่าย 450.00 บาท · รายรับ 2,000.00 บาท', purpose='answer')
            remember(job, ev)
            return dict(source='synthetic_backend', scope=ev['scope'], facts=facts)
        if self.case == 'natural':
            if value.resource not in ('summary', 'transactions'):
                raise TestFailed('wrong_tool', 'resource')
            problems = []
            examples = [dict(description='คาเฟ่ กาแฟตัวอย่าง', amount=8000), dict(description='อาหารตัวอย่าง', amount=92000)]
            matches = [row for row in examples if value.q and value.q.strip().casefold() in row['description'].casefold()]
            if matches != examples[:1]:
                problems.append('q')
            if value.period:
                try:
                    start, end = bounds(value.period)
                    if (start, end) != (today().replace(day=1), today()):
                        problems.append('period')
                except (ValueError, AttributeError):
                    problems.append('period')
            if value.metric not in (None, 'expense'):
                problems.append('metric')
            if value.account or value.account_id or value.accounts:
                problems.append('account')
            if value.category or value.category_id or value.categories:
                problems.append('category')
            if problems:
                raise TestFailed('invalid_arguments', problems)
            self.read_used = True
            self.semantic_used = True
            scope = f'ข้อมูลสังเคราะห์ · {today().replace(day=1)} ถึง {today()} · ค้นคำ {value.q}'
            facts = dict(expense='80.00 บาท', count='1 รายการ', item_0_description='คาเฟ่ กาแฟตัวอย่าง', item_0_amount='80.00 บาท')
            ev = dict(facts=facts, scope=scope, fallback=scope + '\nรายจ่าย 80.00 บาท จาก 1 รายการ', purpose='answer')
            remember(job, ev)
            return dict(source='synthetic_backend', scope=scope, facts=facts)
        raise TestFailed('wrong_tool')

    def lookup(self, raw):
        try:
            res = lookup(raw)
            if self.case == 'balance' and any(r.get('resource') == 'balances' for r in res.get('results', [])):
                self.read_used = True
            return res
        except (ValueError, TypeError) as error:
            return self.problem(error)

    def problem(self, error):
        from .tool_arguments import feedback
        self.last_failure = error.reason if isinstance(error, TestFailed) else 'invalid_arguments'
        if isinstance(error, TestFailed) and error.fields:
            hints = []
            if 'q' in error.fields:
                hints.append('q เป็นการค้นข้อความย่อยในคำอธิบาย (format: substring)')
            if 'period' in error.fields:
                hints.append('ช่วงเวลาต้องตรงกับตั้งแต่ต้นเดือนจนถึงตอนนี้ (month to date)')
            if 'metric' in error.fields:
                hints.append('metric ต้องตรงกับคำถาม')
            if 'account' in error.fields:
                hints.append('ไม่ได้ระบุบัญชีเฉพาะ ให้เว้น account')
            return dict(
                error=self.last_failure,
                issues=[dict(field=f, code='unsupported_filter') for f in error.fields],
                message='; '.join(hints) or 'ตรวจเงื่อนไขตัวกรองอีกครั้ง',
            )
        return dict(error=self.last_failure, **feedback(error))

    def validate(self, name, raw):
        try:
            if name != 'prepare_transaction' or self.case not in ('transaction', 'followup', 'receipt'):
                raise TestFailed('wrong_tool')
            check_draft(raw, self.case)
        except (ValueError, TypeError) as error:
            return self.problem(error)

    def finish(self, content, cache):
        if self.case in ('balance', 'monthly', 'natural'):
            if self.read_used:
                return content or 'OK'
            raise TestFailed(self.last_failure or 'no_tool')
        raise TestFailed(self.last_failure or 'no_tool')


def evaluate(db, job, p, case, deadline, budget):
    from .assistant_runtime import converse
    try:
        url, headers, extensions = target(p)
    except Exception:
        raise AIRequestError('dns') from None
    try:
        from .ai_connections import credential
        encrypted = credential(p)
        if encrypted:
            headers['Authorization'] = 'Bearer ' + config.cipher().decrypt(encrypted.encode()).decode()
    except Exception:
        raise AIRequestError('key_invalid') from None
    from .harness_profile import resolve_profile
    sandbox = Sandbox(case, profile=resolve_profile(p))
    before = getattr(job, '_assistant_requests', 0)
    with httpx.Client(trust_env=False, follow_redirects=False) as client:
        try:
            answer = converse(db, job, p, client, url, headers, extensions, context(case), deadline, [0], sandbox=sandbox)
        finally:
            budget[0] += getattr(job, '_assistant_requests', 0) - before
    if case in ('transaction', 'followup', 'receipt'):
        if answer.tool_name != 'prepare_transaction':
            raise TestFailed(sandbox.last_failure or 'no_tool')
        check_draft(answer.draft, case)
    elif case in ('balance', 'monthly', 'natural'):
        if not sandbox.read_used:
            raise TestFailed(sandbox.last_failure or 'no_tool')
        if not answer.content:
            raise TestFailed('answer_mismatch')


def run(db, job):
    case = job.payload['case']
    selected = job.payload.get('provider_id')
    options = settings(db, job.workspace_id)
    rows = db.scalars(select(Provider).where(Provider.workspace_id == job.workspace_id, Provider.task == 'chat', Provider.enabled.is_(True)).order_by(Provider.priority, Provider.id)).all()
    rows = [p for p in rows if (not selected or p.id == selected) and (p.kind == 'ollama' or options['cloud_enabled'])][:options['max_attempted_providers']]
    reason = 'no_provider'
    max_timeout = max((p.timeout_seconds for p in rows), default=45)
    deadline = time.monotonic() + max(90, min(600, max_timeout * 2))
    budget = [0]
    for index, p in enumerate(rows):
        if case == 'receipt' and not p.supports_images:
            reason = 'image_disabled'
            continue
        if index:
            record(job, 'fallback', provider_id=p.id, status='ok')
        try:
            evaluate(db, job, p, case, deadline, budget)
        except TestFailed as error:
            reason = error.reason
        except Exception as error:
            reason = diagnose(error)
        else:
            job._test_result = dict(case=case, status='passed', reason='passed', provider_id=p.id, calls=budget[0], synthetic_only=True)
            record(job, 'result', status='passed', provider_id=p.id)
            job.status = 'done'
            job.error = None
            job.payload = {}
            return
        record(job, 'provider_error', provider_id=p.id, error=reason, status='failed')
        if budget[0] >= REQUESTS or time.monotonic() >= deadline:
            break
    job._test_result = dict(case=case, status='skipped' if reason == 'image_disabled' else 'failed', reason=reason, calls=budget[0], synthetic_only=True)
    record(job, 'result', status=job._test_result['status'])
    job.status = 'done'
    job.error = None
    job.payload = {}
