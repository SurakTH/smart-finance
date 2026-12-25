"""Fail-closed answer boundary helpers. Model prose is never a financial execution receipt."""
import json
import re
from .models import now
from .semantic_assistant import Scope

UNVERIFIED = 'ฉันยังไม่มีข้อมูลบัญชีที่ตรวจสอบได้สำหรับคำตอบนี้ค่ะ ช่วยระบุบัญชี หมวด หรือช่วงวันที่ต้องการได้ไหมคะ? ยังไม่ได้บันทึกหรือแก้ข้อมูล'
NO_WRITE = 'ยังไม่ได้บันทึกหรือแก้ข้อมูลค่ะ ต้องมีร่างให้ตรวจและให้คุณยืนยันก่อน'


def success_claim(text):
    return bool(re.search(r'(?:บันทึก|แก้ไข|เปลี่ยน|ลบ|เพิ่ม|สร้าง|โอน|จ่าย|ปรับ|กลับรายการ).{0,65}(?:สำเร็จ|เรียบร้อย|แล้ว)|(?:saved|updated|deleted|recorded|transferred|reversed|added|done|completed)\b|เสร็จแล้ว|ดำเนินการ.{0,30}แล้ว|จัดให้แล้ว', text, re.I | re.S))


def financial_claim(text):
    return bool(re.search(r'เงิน|หนี้|ออม|งบประมาณ|วงเงิน|กำไร|ขาดทุน|บาท|สตางค์|฿|ยอด(?:เงิน|คงเหลือ|ใช้|ราย|รวม)|รายจ่าย|รายรับ|balance|spent|income|expense|money|debt', text, re.I))


def clean(text):
    return re.sub(r'[\\`*_{}\[\]()<>#!|~]', '', str(text)).replace('\n', ' ')[:300]


def money(n):
    return ('-' if n < 0 else '') + f'{abs(n) // 100:,}.{abs(n) % 100:02d}'


def grounded(db, room, job, task, cache):
    if task.error:
        return UNVERIFIED
    if task.kind == 'mutation':
        return NO_WRITE
    if getattr(job, '_direct_evidence', None):
        from .assistant_data import fallback
        return fallback(job)
    results = list((cache or {}).values())
    if not results:
        return UNVERIFIED
    result = results[-1]
    lines = ['ข้อมูลจากการค้น:']
    for row in result.get('results', [result]):
        summary = row.get('summary')
        if summary and 'net_satang' in summary:
            lines.append(
                f"- สินทรัพย์รวม: **{money(summary['assets_satang'])} บาท** · หนี้สินรวม: **{money(summary['liabilities_satang'])} บาท** · สุทธิ: **{money(summary['net_satang'])} บาท**"
            )
        for item in row.get('items', [])[:20]:
            label = clean(item.get('name') or item.get('description') or item.get('account_name') or '')
            fields = {'amount': 'จำนวนเงิน', 'balance_satang': 'ยอดคงเหลือ', 'target': 'เป้าหมาย', 'allocated': 'ออมแล้ว', 'spent': 'ใช้ไป', 'remaining': 'คงเหลือ'}
            values = [f'{title} {money(item[key])} บาท' for key, title in fields.items() if type(item.get(key)) is int]
            if item.get('occurred_on') and item.get('id'):
                from .assistant_render import transaction_line
                lines.append(transaction_line(item, item.get('number', len(lines))))
            elif label:
                lines.append('- ' + label + (': ' + ' · '.join(values) if values else ''))
        if row.get('has_more'):
            lines.append('ยังมีรายการถัดไป')
    return '\n'.join(lines) if len(lines) > 1 else 'ไม่พบรายการในขอบเขตที่ค้นค่ะ'


def finish(db, room, job, task, answer, cache, strict_numbers=False):
    from .semantic_assistant import general_reply
    if task.kind == 'mutation':
        if success_claim(answer):
            return NO_WRITE
        return answer if re.fullmatch(r'[^0-9๐-๙]{0,250}(?:ไหน|อะไร|เท่าไร|เท่าไหร่)[^0-9๐-๙]{0,80}', answer) else NO_WRITE
    if cache or getattr(job, '_direct_evidence', None):
        from .assistant_data import natural
        try:
            return natural(job, answer, strict_numbers=strict_numbers)
        except Exception:
            return grounded(db, room, job, task, cache)
    return general_reply(answer, job.payload.get('text', ''))
