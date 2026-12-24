"""Calendar transport adapter, not a grammar for user finance commands.

The model can pass date words directly. Calendar math stays on the backend;
unknown/ambiguous expressions never silently turn into the current month.
"""
import calendar
import re
from datetime import date, timedelta

DIGITS = str.maketrans('๐๑๒๓๔๕๖๗๘๙', '0123456789')
MODES = (
    'today', 'yesterday', 'month_to_date', 'current_month', 'previous_month',
    'current_week', 'previous_week', 'last_days', 'month', 'range', 'weekday',
)
ALIASES = {
    'this_month': 'current_month', 'thismonth': 'current_month', 'currentmonth': 'current_month', 'เดือนนี้': 'current_month',
    'last_month': 'previous_month', 'lastmonth': 'previous_month', 'previousmonth': 'previous_month', 'เดือนก่อน': 'previous_month', 'เดือนที่แล้ว': 'previous_month',
    'this_week': 'current_week', 'thisweek': 'current_week', 'currentweek': 'current_week', 'สัปดาห์นี้': 'current_week', 'อาทิตย์นี้': 'current_week',
    'last_week': 'previous_week', 'lastweek': 'previous_week', 'previousweek': 'previous_week', 'สัปดาห์ที่แล้ว': 'previous_week', 'สัปดาห์ก่อน': 'previous_week', 'อาทิตย์ก่อน': 'previous_week', 'อาทิตย์ที่แล้ว': 'previous_week',
    'วันนี้': 'today', 'เมื่อวาน': 'yesterday', 'เมื่อวานนี้': 'yesterday',
    'mtd': 'month_to_date', 'monthtodate': 'month_to_date', 'this_month_to_date': 'month_to_date', 'current_month_to_date': 'month_to_date',
    'this_month_so_far': 'month_to_date', 'since_start_of_month': 'month_to_date', 'since_the_start_of_this_month': 'month_to_date', 'since_month_start': 'month_to_date',
    'ตั้งแต่ต้นเดือนถึงวันนี้': 'month_to_date', 'ตั้งแต่ต้นเดือนจนถึงวันนี้': 'month_to_date', 'ตั้งแต่เริ่มเดือนมาจนตอนนี้': 'month_to_date',
    'ตั้งแต่เปิดเดือนมาจนตอนนี้': 'month_to_date', 'ตั้งแต่เริ่มเดือนถึงวันนี้': 'month_to_date', 'เดือนนี้ถึงวันนี้': 'month_to_date', 'ต้นเดือนถึงวันนี้': 'month_to_date',
    'custom': 'range', 'custom_range': 'range', 'date_range': 'range', 'absolute': 'range', 'between': 'range',
}
DATE = r'(?:\d{4}-\d{1,2}-\d{1,2}|\d{1,2}/\d{1,2}(?:/\d{2,4})?)'

THAI_MONTHS = {
    'มกราคม': 1, 'ม.ค.': 1, 'มค': 1,
    'กุมภาพันธ์': 2, 'ก.พ.': 2, 'กพ': 2,
    'มีนาคม': 3, 'มี.ค.': 3, 'มีค': 3,
    'เมษายน': 4, 'เม.ย.': 4, 'เมย': 4,
    'พฤษภาคม': 5, 'พ.ค.': 5, 'พค': 5,
    'มิถุนายน': 6, 'มิ.ย.': 6, 'มิย': 6,
    'กรกฎาคม': 7, 'ก.ค.': 7, 'กค': 7,
    'สิงหาคม': 8, 'ส.ค.': 8, 'สค': 8,
    'กันยายน': 9, 'ก.ย.': 9, 'กย': 9,
    'ตุลาคม': 10, 'ต.ค.': 10, 'ตค': 10,
    'พฤศจิกายน': 11, 'พ.ย.': 11, 'พย': 11,
    'ธันวาคม': 12, 'ธ.ค.': 12, 'ธค': 12,
}
EN_MONTHS = {
    'january': 1, 'jan': 1, 'february': 2, 'feb': 2, 'march': 3, 'mar': 3,
    'april': 4, 'apr': 4, 'may': 5, 'june': 6, 'jun': 6, 'july': 7, 'jul': 7,
    'august': 8, 'aug': 8, 'september': 9, 'sep': 9, 'sept': 9,
    'october': 10, 'oct': 10, 'november': 11, 'nov': 11, 'december': 12, 'dec': 12,
}
ALL_MONTHS = {**THAI_MONTHS, **EN_MONTHS}
MONTH_TOKEN_RE = '|'.join(re.escape(k) for k in sorted(ALL_MONTHS, key=len, reverse=True))


class NeedInfo(ValueError):
    def __init__(self, field):
        self.field = field
        super().__init__(field)


def current():
    from .reporting import today
    return today()


def key(value):
    return re.sub(r'[\s-]+', '_', value.strip().lower().translate(DIGITS))


def _norm_year(year: int) -> int:
    if year >= 2400:
        year -= 543
    if not 1900 <= year <= 9998:
        raise ValueError('year out of range')
    return year


def _quarter_range(year: int, quarter: int) -> dict:
    start_month = (quarter - 1) * 3 + 1
    end_month = start_month + 2
    end_day = calendar.monthrange(year, end_month)[1]
    return dict(mode='range', start=date(year, start_month, 1).isoformat(), end=date(year, end_month, end_day).isoformat())


def _rolling_months(count: int) -> dict:
    if not 1 <= count <= 60:
        raise ValueError('rolling months out of range')
    end = current()
    total_months = end.year * 12 + (end.month - 1) - (count - 1)
    start_year, start_month0 = divmod(total_months, 12)
    start = date(start_year, start_month0 + 1, 1)
    return dict(mode='range', start=start.isoformat(), end=end.isoformat())


def day(value):
    if isinstance(value, date):
        return value.isoformat()
    value = str(value).strip().translate(DIGITS)
    if re.fullmatch(r'\d{4}-\d{1,2}-\d{1,2}', value):
        year, month, number = map(int, value.split('-'))
    elif re.fullmatch(r'\d{1,2}/\d{1,2}(?:/\d{2,4})?', value):
        parts = list(map(int, value.split('/')))
        number, month = parts[:2]
        year = parts[2] if len(parts) == 3 else current().year
        if year < 100:
            raise ValueError('ambiguous calendar year')
    else:
        raise ValueError('unknown calendar date')
    if year >= 2400:
        year -= 543
    return date(year, month, number).isoformat()


def expression(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 120:
        raise ValueError('unknown calendar expression')
    text = value.strip().translate(DIGITS)
    text = re.sub(r'^(?:วันที่|วัน|date\s+)\s*', '', text, flags=re.I) if re.match(r'^(?:วันที่|วัน)\s*\d|^date\s+\d', text, re.I) else text
    normalized = key(text)
    if re.search(r'[ก-๙]', normalized) and normalized.replace('_', '') in ALIASES:
        normalized = normalized.replace('_', '')
    mode = ALIASES.get(normalized, normalized)
    if mode in MODES:
        return {'mode': mode}
    if normalized in ('week_to_date', 'this_week_so_far', 'wtd'):
        end = current()
        return dict(mode='range', start=(end - timedelta(days=end.weekday())).isoformat(), end=end.isoformat())
    # Year-to-date / full years
    if normalized in ('this_year', 'current_year', 'ytd', 'year_to_date', 'ปีนี้', 'ตั้งแต่ต้นปี', 'ต้นปีถึงวันนี้'):
        end = current()
        return dict(mode='range', start=date(end.year, 1, 1).isoformat(), end=end.isoformat())
    if normalized in ('last_year', 'previous_year', 'ปีที่แล้ว', 'ปีก่อน'):
        yr = current().year - 1
        return dict(mode='range', start=date(yr, 1, 1).isoformat(), end=date(yr, 12, 31).isoformat())
    yr_match = re.fullmatch(r'(?:ปี\s*(?:พ\.ศ\.|ค\.ศ\.)?\s*|year\s+)?(\d{4})', text, re.I)
    if yr_match:
        yr = _norm_year(int(yr_match[1]))
        return dict(mode='range', start=date(yr, 1, 1).isoformat(), end=date(yr, 12, 31).isoformat())
    # Quarters: ไตรมาส 1 [2569], Q1 [2026], 2026 Q2
    q_match = re.fullmatch(r'(?:ไตรมาส(?:ที่)?\s*|q)([1-4])(?:\s*(?:ปี\s*)?(\d{4}))?', text, re.I)
    if q_match:
        yr = _norm_year(int(q_match[2])) if q_match[2] else current().year
        return _quarter_range(yr, int(q_match[1]))
    q_rev = re.fullmatch(r'(\d{4})\s*[-]?\s*q([1-4])', text, re.I)
    if q_rev:
        return _quarter_range(_norm_year(int(q_rev[1])), int(q_rev[2]))
    # Rolling months: 3 เดือนล่าสุด, 6 เดือนย้อนหลัง, last 3 months
    rm_match = re.fullmatch(
        r'(?:last|past|previous)[_\s]+(\d{1,2})[_\s]+months?|(?:ย้อนหลัง[_\s]*(\d{1,2})[_\s]*เดือน|(\d{1,2})[_\s]*เดือน(?:ล่าสุด|ย้อนหลัง|ที่ผ่านมา))',
        text.lower(),
    )
    if rm_match:
        cnt = int(next(v for v in rm_match.groups() if v is not None))
        return _rolling_months(cnt)
    # Thai / English named month with optional year: ก.ย. 2569, ตุลาคม, oct 2026
    m_match = re.fullmatch(r'(?:เดือน\s*)?(' + MONTH_TOKEN_RE + r')(?:\s*(?:ปี\s*)?(\d{4}|\d{2}))?', text, re.I)
    if m_match:
        token = m_match[1].casefold()
        month_num = ALL_MONTHS[token]
        if m_match[2]:
            raw_yr = int(m_match[2])
            if len(m_match[2]) == 2:
                if token not in THAI_MONTHS:
                    raise ValueError('ambiguous two-digit year')
                raw_yr += 2500
            yr = _norm_year(raw_yr)
        else:
            yr = current().year
        return dict(mode='month', month=f'{yr:04}-{month_num:02}')
    if re.fullmatch(DATE, text):
        return dict(mode='range', start=day(text), end=day(text))
    if re.fullmatch(r'\d{4}-\d{2}', text):
        year, month = map(int, text.split('-'))
        year = year - 543 if year >= 2400 else year
        date(year, month, 1)
        return dict(mode='month', month=f'{year:04}-{month:02}')
    rolling = re.fullmatch(r'(?:last|past|previous)_(\d{1,4})_days?|ย้อนหลัง[_\s]*(\d{1,4})[_\s]*วัน|(\d{1,4})[_\s]*วันที่ผ่านมา|(\d{1,4})[_\s]*วันล่าสุด', normalized)
    if rolling:
        return dict(mode='last_days', days=int(next(v for v in rolling.groups() if v is not None)))
    interval = re.fullmatch(r'(?:from\s+|ตั้งแต่\s*)?(' + DATE + r')\s*(?:to|through|until|ถึง|จนถึง|\.\.)\s*(' + DATE + r')', text, re.I)
    if interval:
        return dict(mode='range', start=day(interval[1]), end=day(interval[2]))
    raise ValueError('unknown or ambiguous calendar expression')


def normalize(value):
    if value is None:
        return None
    if isinstance(value, str):
        return expression(value)
    if not isinstance(value, dict):
        return value
    data = dict(value)
    # Common model wrappers are accepted only in this exact, date-only shape.
    if set(data) == {'mode', 'value'} and key(str(data['mode'])) in ('relative', 'date', 'period'):
        return expression(data['value'])
    if not set(data) <= {'mode', 'days', 'month', 'start', 'end', 'weekday', 'relation'}:
        return data
    mode = data.get('mode')
    if mode is None and data.get('start') and data.get('end'):
        data['mode'] = 'range'
    elif isinstance(mode, str):
        normalized = key(mode)
        if normalized in ('date', 'single_date') and data.get('start'):
            data.update(mode='range', end=data.get('end') or data['start'])
        elif normalized in MODES:
            data['mode'] = normalized
        else:
            replacement = expression(mode)
            for name, chosen in replacement.items():
                if name != 'mode' and data.get(name) is not None and data[name] != chosen:
                    raise ValueError('conflicting calendar fields')
            data.update(replacement)
    if data.get('mode') in ('date', 'single_date') and data.get('start') and not data.get('end'):
        data.update(mode='range', end=data['start'])
    for field in ('start', 'end'):
        if data.get(field) is not None:
            data[field] = day(data[field])
    if data.get('month') and re.fullmatch(r'\d{4}-\d{2}', str(data['month'])):
        year, month = map(int, str(data['month']).split('-'))
        year = year - 543 if year >= 2400 else year
        data['month'] = f'{year:04}-{month:02}'
    return data


def schema():
    return dict(
        description='Calendar date words or {start,end}. Examples: สัปดาห์ที่แล้ว, เมื่อวาน, ก.ย. 2569, ไตรมาส 1, 3 เดือนล่าสุด, ปีนี้, 13/10, month to date, or {start:YYYY-MM-DD,end:YYYY-MM-DD}. Omit if no date requested.',
        anyOf=[
            dict(type='string', minLength=1, maxLength=120, examples=['สัปดาห์ที่แล้ว', 'เมื่อวาน', 'ก.ย. 2569', '3 เดือนล่าสุด', 'month to date']),
            dict(type='object', additionalProperties=False, properties=dict(start=dict(type='string', format='date'), end=dict(type='string', format='date')), required=['start', 'end']),
            dict(type='null'),
        ],
    )


def argument_help():
    return dict(
        calendar=dict(
            examples=['สัปดาห์ที่แล้ว', 'เมื่อวาน', 'ก.ย. 2569', 'ไตรมาส 1', '3 เดือนล่าสุด', 'ปีนี้', {'start': current().replace(day=1).isoformat(), 'end': current().isoformat()}],
            accepted_modes=list(MODES),
            message='Pass period as natural date words (e.g. เมื่อวาน, ก.ย. 2569, ไตรมาส 1, 3 เดือนล่าสุด) or {start, end} — do not use an invented period.mode.',
        )
    )


def mention(text):
    """Exactly one calendar mention; conflicting dates never pick the first."""
    if not isinstance(text, str) or len(text) > 16000:
        return None
    words = set(MODES) | set(ALIASES) | {'this_year', 'last_year', 'ปีนี้', 'ปีที่แล้ว', 'ปีก่อน', 'ytd'}
    fixed = []
    for word in sorted(words, key=len, reverse=True):
        token = re.escape(word).replace('_', r'[\s_-]+')
        if re.search(r'[a-z]', word):
            token = r'(?<![a-z])' + token + r'(?![a-z])'
        fixed.append(token)
    thai_month_pattern = r'(?:เดือน\s*)?(?:' + '|'.join(re.escape(k) for k in sorted(THAI_MONTHS, key=len, reverse=True)) + r')(?:\s*(?:ปี\s*)?(?:\d{4}|\d{2}))?'
    quarter_pattern = r'(?:ไตรมาส(?:ที่)?\s*|(?<![a-z])q)[1-4](?:\s*(?:ปี\s*)?\d{4})?'
    rolling_months_pattern = r'(?:last|past|previous)[\s_-]+\d{1,2}[\s_-]+months?|ย้อนหลัง\s*\d{1,2}\s*เดือน|\d{1,2}\s*เดือน(?:ล่าสุด|ย้อนหลัง|ที่ผ่านมา)'
    pattern = (
        r'(?<![\d/])' + DATE + r'\s*(?:to|through|until|ถึง|จนถึง|\.\.)\s*' + DATE + r'(?![\d/])'
        + r'|(?<![\d/])' + DATE + r'(?![\d/])'
        + r'|(?:last|past|previous)[\s_-]+\d{1,4}[\s_-]+days?|ย้อนหลัง\s*\d{1,4}\s*วัน|\d{1,4}\s*วัน(?:ที่ผ่านมา|ล่าสุด)'
        + r'|' + rolling_months_pattern
        + r'|' + quarter_pattern
        + r'|' + thai_month_pattern
        + r'|' + '|'.join(fixed)
    )
    value = text.translate(DIGITS)
    matches = list(re.finditer(pattern, value, re.I))
    if len(matches) != 1:
        return None
    match = matches[0]
    try:
        result = expression(match[0])
    except ValueError:
        return None
    return dict(value=result, start=match.start(), end=match.end())


def hint(text):
    found = mention(text)
    return found['value'] if found else None


def date_only(text):
    found = mention(text)
    if not found:
        return False
    rest = text[:found['start']] + text[found['end']:]
    return bool(re.fullmatch(r'(?:\s|[?？,]|วันที่|date|ละ|ล่ะ|แล้ว|ค่ะ|ครับ|นะ|อะ|งั้น|แล้วก็)*', rest, re.I))


def parameters(model):
    result = model.model_json_schema()
    for field in ('period', 'compare_period'):
        if field in result.get('properties', {}):
            result['properties'][field] = schema()
    result.get('$defs', {}).pop('Window', None)
    if not result.get('$defs'):
        result.pop('$defs', None)
    return result
