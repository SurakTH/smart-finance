"""Typed scope bounds, entity resolution, and Tiered Trust reply guards.

Legacy understand_request / respond_finance tools are retired; this module
provides the shared calendar bounds, scoped entity lookup, and Tiered Trust
guards for the unified fetch_finance harness.
"""
from dataclasses import dataclass, field
from datetime import date, timedelta
import re
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from .models import Account, now
from .reporting import month_bounds
from .assistant_calendar import NeedInfo


@dataclass
class Scope:
    kind: str
    text: str
    account: object | None = None
    category: object | None = None
    account_ids: list[str] = field(default_factory=list)
    category_ids: list[str] = field(default_factory=list)
    extra_labels: list[str] = field(default_factory=list)
    start: date | None = None
    end: date | None = None
    q: str = ''
    transaction_kind: str | None = None
    include_items: bool = False
    error: bool = False
    analysis: dict = field(default_factory=dict)


def today():
    from .reporting import today as report_today
    return report_today()


class Window(BaseModel):
    model_config = ConfigDict(extra='forbid')
    mode: Literal['today', 'yesterday', 'month_to_date', 'current_month', 'previous_month', 'current_week', 'previous_week', 'last_days', 'month', 'range', 'weekday']
    days: int | None = Field(default=None, ge=1, le=1826, strict=True)
    month: str | None = Field(default=None, pattern=r'^\d{4}-\d{2}$')
    start: date | None = None
    end: date | None = None
    weekday: int | None = Field(default=None, ge=0, le=6, strict=True)
    relation: Literal['past', 'upcoming'] | None = None


def bounds(value):
    current = today()
    mode = value.mode
    allowed = {'last_days': {'days'}, 'month': {'month'}, 'range': {'start', 'end'}, 'weekday': {'weekday', 'relation'}}.get(mode, set())
    if any(getattr(value, key) is not None and key not in allowed for key in ('days', 'month', 'start', 'end', 'weekday', 'relation')):
        raise ValueError('period fields conflict')
    if mode in ('today', 'yesterday'):
        start = end = current - timedelta(days=int(mode == 'yesterday'))
    elif mode == 'month_to_date':
        start, end = current.replace(day=1), current
    elif mode in ('current_month', 'previous_month'):
        day = current if mode == 'current_month' else current.replace(day=1) - timedelta(days=1)
        start, end = month_bounds(day.strftime('%Y-%m'))
    elif mode in ('current_week', 'previous_week'):
        start = current - timedelta(days=current.weekday() + 7 * int(mode == 'previous_week'))
        end = start + timedelta(days=6)
    elif mode == 'last_days':
        if value.days is None:
            raise ValueError('days missing')
        end = current
        start = end - timedelta(days=value.days - 1)
    elif mode == 'month':
        if not value.month:
            raise ValueError('month missing')
        start, end = month_bounds(value.month)
    elif mode == 'weekday':
        if value.weekday is None or value.relation is None:
            raise NeedInfo('period')
        offset = ((current.weekday() - value.weekday) % 7 or 7) if value.relation == 'past' else ((value.weekday - current.weekday()) % 7 or 7)
        start = end = current + timedelta(days=-offset if value.relation == 'past' else offset)
    else:
        if value.start is None or value.end is None:
            raise ValueError('range missing')
        start, end = value.start, value.end
    if not 2 <= start.year <= end.year <= 9998 or start > end or (end - start).days > 1826:
        raise ValueError('range exceeds bounds')
    return start, end


def entity(db, room, name, kinds, field_name):
    if name is None:
        return None
    rows = db.scalars(select(Account).where(Account.workspace_id == room.workspace_id, Account.name == name, Account.kind.in_(kinds)).limit(2)).all()
    if not rows:
        rows = db.scalars(select(Account).where(Account.workspace_id == room.workspace_id, Account.name.contains(name, autoescape=True), Account.kind.in_(kinds)).limit(2)).all()
    if len(rows) != 1:
        raise NeedInfo(field_name)
    return rows[0]


PERSONAL_LEDGER_CLAIM = re.compile(
    r'(?:ยอด(?:คงเหลือ|สุทธิ|เงิน|ใช้จ่าย|รายจ่าย|รายรับ)(?:ของคุณ|ปัจจุบัน|ในบัญชี|รวมของคุณ)|'
    r'(?:บัญชี|กระเป๋า|บัตร)ของคุณ(?:มี|เหลือ|มียอด)|'
    r'(?:เดือนนี้|สัปดาห์นี้|วันนี้|เมื่อวาน|ช่วงนี้)\s*คุณ(?:ใช้ไป|จ่ายไป|มีรายจ่าย|มีรายรับ|เหลือ)|'
    r'งบ(?:เดือนนี้)?(?:ของคุณ)?\s*(?:เหลือ|ใช้ไป|ตั้งไว้)|'
    r'\byour\s+(?:current\s+)?(?:balance|spending|expenses?|income|budget|net\s+worth)\s+(?:is|are|was|totals?)\b)',
    re.I,
)
PERSONAL_LEDGER_QUESTION = re.compile(
    r'(?:ตอนนี้(?:ฉัน|ผม|เรา)?มีเงินเท่า|ยอด(?:คงเหลือ|เงิน|บัญชี)(?:ตอนนี้|ปัจจุบัน|ฉัน|ผม|เรา)|'
    r'(?:เดือนนี้|เดือนที่แล้ว|เดือนก่อน|สัปดาห์นี้|สัปดาห์ที่แล้ว|วันนี้|เมื่อวาน)(?:ใช้ไป|จ่ายไป|รายจ่าย|รายรับ|งบ)|'
    r'งบ(?:เดือนนี้|หมวด).*(?:เหลือ|ใช้ไป)|'
    r'\b(?:my\s+(?:balance|spending|expenses?|income|budget)|how\s+much\s+did\s+i\s+spend)\b)',
    re.I,
)


def general_reply(text, context=''):
    """Tiered Trust guard for replies produced with ZERO read tools.

    - Conceptual finance advice / rules of thumb / loan math with digits (e.g.
      "กฎ 50/30/20", "สำรองฉุกเฉิน 6 เดือน", "ดอกเบี้ย 16%") are ALLOWED.
    - Hard-blocks false execution claims ("บันทึกเรียบร้อยแล้ว") and ungrounded
      claims asserting the user's own personal balances/spending/budgets.
    """
    from .assistant_response import visible
    from .assistant_evidence import UNVERIFIED, NO_WRITE
    value = visible(text)
    if claims_execution(value):
        return NO_WRITE
    has_amount = bool(re.search(r'(?:[0-9๐-๙][0-9๐-๙,.]*\s*(?:บาท|สตางค์|THB)|฿\s*[0-9๐-๙])', value, re.I))
    has_digit = bool(re.search(r'[0-9๐-๙]', value))
    if has_digit and PERSONAL_LEDGER_CLAIM.search(value):
        return UNVERIFIED
    if PERSONAL_LEDGER_QUESTION.search(context or '') and (has_amount or re.fullmatch(r'[0-9๐-๙.,+\-\s]+', value)):
        return UNVERIFIED
    return value


def clarification(db, room, field_name):
    if field_name in ('account', 'category'):
        kinds = ('asset', 'liability') if field_name == 'account' else ('income', 'expense')
        from .assistant_evidence import clean
        names = db.scalars(select(Account.name).where(Account.workspace_id == room.workspace_id, Account.kind.in_(kinds)).order_by(Account.name).limit(6)).all()
        return ('หมายถึงบัญชีไหนคะ?' if field_name == 'account' else 'หมายถึงหมวดไหนคะ?') + (' ในพื้นที่นี้มี ' + ', '.join(clean(n) for n in names) if names else '')
    return {'period': 'อยากให้ฉันดูช่วงไหนคะ?', 'description': 'อยากให้ดูเรื่องไหนเป็นพิเศษคะ?'}.get(field_name, 'อยากให้ฉันช่วยเรื่องไหนเพิ่มเติมคะ?')


def claims_execution(text):
    verbs = r'บันทึก|แก้ไข|ลบ|สร้างบัญชี|สร้างหมวด|เพิ่มรายการ|โอนเงิน|เปลี่ยนยอด|กลับรายการ'
    thai_pattern = rf'(?:{verbs})(?:(?!(?:{verbs})|[.!?\n]).){{0,45}}(?:สำเร็จ|เรียบร้อย|แล้ว)'
    for match in re.finditer('(?=(' + thai_pattern + '))', text, re.I):
        prefix = text[max(0, match.start() - 45):match.start()]
        clause = re.split(r'[.!?\n]|แต่(?:ตอนนี้|ล่าสุด|ปัจจุบัน)', prefix)[-1]
        if re.search(r'การ$', clause) and re.match(rf'(?:{verbs})ที่', text[match.start():]):
            continue
        if re.search(
            r'(?:ลอง|ควร|ถ้า|หาก|แนะนำ|ค่อย|ก่อนจะ|สามารถ|จะ|เพื่อ|หลัง(?:จาก)?|เมื่อ)[^.!?\n]{0,35}$'
            r'|(?:รายการ|ข้อมูล|ยอด|การโอนเงิน|สิ่ง)ที่(?:คุณ|ผู้ใช้|ระบบ)?(?:เคย|ได้|ยังไม่(?:ได้)?|ไม่ได้)?$'
            r'|(?:จาก|ตาม)ที่(?:คุณ|ผู้ใช้)?(?:เคย|ได้)?$'
            r'|(?:ยังไม่ได้|ไม่ได้|ไม่เคย|ยังไม่)$',
            clause,
        ):
            continue
        return True
    eng_pattern = (
        r'\b(?:(?:i\s+have|i\'ve|we\s+have|it\s+has\s+been|has\s+been|was|were|successfully|already|done[!,.]?\s+(?:i\s+have|i\'ve))\s+'
        r'(?:saved|updated|deleted|recorded|transferred|reversed|completed)\s+'
        r'(?:the\s+|your\s+|this\s+|that\s+|\d[\d,.]*\s*(?:thb|baht)?\s*)?(?:transaction|entry|record|expense|income|budget|goal|account|category|transfer|change|item|thb|baht)'
        r'|(?:transaction|entry|record|expense|income|budget|goal|account|category|transfer|change)\s+'
        r'(?:has\s+been\s+|was\s+|is\s+)?(?:saved|updated|deleted|recorded|transferred|reversed|completed|complete)'
        r'|(?:saved|updated|deleted|recorded|transferred|reversed|completed)\s+successfully)\b'
    )
    return bool(re.search(eng_pattern, text, re.I))
