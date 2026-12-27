"""Pure Telegram HTML formatting helpers, safe chunking, and UI primitives."""
from decimal import Decimal
import html
import re
from urllib.parse import urlparse
from . import config

_ALT_CODE_RE = re.compile(r'\n\nรหัสทางเลือก:\nยืนยัน [A-Fa-f0-9]{8}\n?$')
_THOUGHT_CLOSED_RE = re.compile(
    r'<think\b[^>]*>.*?</think>'
    r'|<thinking\b[^>]*>.*?</thinking>'
    r'|<thought\b[^>]*>.*?</thought>'
    r'|<\|thought\|>.*?<\|/?thought\|>'
    r'|<\|channel>thought\b[^>]*>.*?<channel\|>'
    r'|<\|channel>thought\s*.*?<channel\|>',
    re.DOTALL | re.IGNORECASE,
)
_THOUGHT_OPEN_RE = re.compile(
    r'(?:<think\b[^>]*>|<thinking\b[^>]*>|<thought\b[^>]*>|<\|thought\|>|<\|channel>thought(?:\b[^>]*>|\s*)).*$',
    re.DOTALL | re.IGNORECASE,
)
_THOUGHT_ORPHAN_CLOSE_RE = re.compile(
    r'^.*?(?:</think>|</thinking>|</thought>|<\|/thought\|>|<channel\|>)\s*',
    re.DOTALL | re.IGNORECASE,
)
_FENCED_CODE_RE = re.compile(r'```(?:[A-Za-z0-9_+-]+)?\n?(.*?)```', re.DOTALL)
_INLINE_CODE_RE = re.compile(r'`([^`\n]+)`')
_LINK_RE = re.compile(r'\[([^\[\]\n]+)\]\((https?://[^\s()]+)\)', re.IGNORECASE)
_HEADING_RE = re.compile(r'^#{1,6}\s+(.+)$', re.MULTILINE)
_BULLET_RE = re.compile(r'^[-*]\s+', re.MULTILINE)
_BOLD_RE = re.compile(r'\*\*([^*\n]+?)\*\*')
_STRIKE_RE = re.compile(r'~~([^~\n]+?)~~')
_ITALIC_RE = re.compile(r'(?<![\w*])\*([^*\n]+?)\*(?![\w*])')


def escape_html(text: str) -> str:
    return html.escape(str(text), quote=False)


def strip_thought_blocks(text: str) -> str:
    """Strip closed, orphan-closed, and trailing unclosed thinking/thought traces safely."""
    if not text:
        return ''
    from .assistant_response import split_thought_blocks
    visible, _thought = split_thought_blocks(text, streaming=True)
    return _THOUGHT_OPEN_RE.sub('', visible)


def strip_alt_code_block(text: str) -> str:
    return _ALT_CODE_RE.sub('', text)


def md_to_telegram_html(text: str, strip_alt_code: bool = False) -> str:
    """Convert common Markdown syntax to safe Telegram HTML.

    User, ledger, and model text is HTML-escaped before any tags are emitted,
    and code blocks / safe http(s) links are isolated with placeholders so
    markdown rules never corrupt literal code, URLs, or snake_case identifiers.
    """
    raw = strip_alt_code_block(text or '') if strip_alt_code else (text or '')
    placeholders: dict[str, str] = {}

    def hold_fenced(match: re.Match) -> str:
        key = f'\x00SFPRE{len(placeholders)}\x00'
        placeholders[key] = f'<pre>{escape_html(match.group(1).strip())}</pre>'
        return key

    def hold_inline(match: re.Match) -> str:
        key = f'\x00SFCODE{len(placeholders)}\x00'
        placeholders[key] = f'<code>{escape_html(match.group(1))}</code>'
        return key

    def hold_link(match: re.Match) -> str:
        label, url = match.group(1), match.group(2)
        if not url.lower().startswith(('https://', 'http://')):
            return match.group(0)
        key = f'\x00SFLINK{len(placeholders)}\x00'
        safe_url = html.escape(url, quote=True)
        placeholders[key] = f'<a href="{safe_url}">{escape_html(label)}</a>'
        return key

    raw = _FENCED_CODE_RE.sub(hold_fenced, raw)
    raw = _INLINE_CODE_RE.sub(hold_inline, raw)
    raw = _LINK_RE.sub(hold_link, raw)

    safe = escape_html(raw)
    # Strip redundant bold markers inside markdown headings to prevent invalid <b><b>...</b></b>.
    safe = _HEADING_RE.sub(lambda m: f"<b>{_BOLD_RE.sub(r'\1', m.group(1))}</b>", safe)
    safe = _BULLET_RE.sub('• ', safe)
    # Match only non-overlapping inline spans (avoid invalid cross-nested HTML tags).
    safe = _BOLD_RE.sub(lambda m: f'<b>{m.group(1)}</b>' if '<' not in m.group(1) and '>' not in m.group(1) else m.group(0), safe)
    safe = _STRIKE_RE.sub(lambda m: f'<s>{m.group(1)}</s>' if '<' not in m.group(1) and '>' not in m.group(1) else m.group(0), safe)
    safe = _ITALIC_RE.sub(lambda m: f'<i>{m.group(1)}</i>' if '<' not in m.group(1) and '>' not in m.group(1) else m.group(0), safe)

    for key, rendered in placeholders.items():
        safe = safe.replace(key, rendered)
    return safe


def strip_html_tags(text: str) -> str:
    """Convert Telegram HTML back to clean plain text for parse_mode=None fallback."""
    return html.unescape(re.sub(r'</?(?:b|i|s|u|code|pre|a(?:\s+[^>]*)?)>', '', text or '', flags=re.IGNORECASE))


def split_plain_chunks(text: str, limit: int = 3500) -> list[str]:
    """Split text into chunks of at most ``limit`` characters.

    Concatenating the returned chunks reproduces ``text`` losslessly.
    When newlines are present near the boundary, prefers breaking cleanly
    after a paragraph or line break.
    """
    if not text:
        return []
    if len(text) <= limit:
        return [text]
    chunks: list[str] = []
    pos = 0
    total = len(text)
    while pos < total:
        end = min(total, pos + limit)
        if end < total:
            # Prefer splitting on a clean paragraph or line break when it keeps >=50% full.
            floor = pos + max(1, limit // 2)
            para = text.rfind('\n\n', floor, end)
            if para != -1:
                end = para + 2
            else:
                nl = text.rfind('\n', floor, end)
                if nl != -1:
                    end = nl + 1
        chunks.append(text[pos:end])
        pos = end
    return chunks


def render_html_chunk(text: str, strip_alt_code: bool = False, max_html: int = 4096) -> str:
    """Render a chunk to Telegram HTML, falling back to entity-safe escaped text if too large."""
    rendered = md_to_telegram_html(text, strip_alt_code=strip_alt_code)
    if len(rendered) <= max_html:
        return rendered
    escaped = escape_html(strip_alt_code_block(text) if strip_alt_code else text)
    if len(escaped) <= max_html:
        return escaped
    truncated = escaped[:max_html]
    # Avoid slicing in the middle of an HTML entity (e.g. &amp; -> &am).
    amp = truncated.rfind('&')
    if amp != -1 and ';' not in truncated[amp:]:
        truncated = truncated[:amp]
    return truncated


def progress_bar(percent: int, width: int = 10) -> str:
    pct = int(percent)
    filled = max(0, min(width, round(pct * width / 100)))
    bar = '▓' * filled + '░' * (width - filled)
    icon = '🔴' if pct >= 100 else '🟡' if pct >= 80 else '🟢'
    return f'{icon} {bar} {pct}%'


def money_thb(satang: int, signed: bool = False) -> str:
    amount = Decimal(int(satang)) / Decimal(100)
    if signed:
        if satang > 0:
            return f'+฿{amount:,.2f}'
        if satang < 0:
            return f'-฿{abs(amount):,.2f}'
    return f'฿{amount:,.2f}'


def public_web_url(path: str = '') -> str | None:
    """Return an HTTPS URL safe for Telegram inline URL buttons, or None."""
    origin = (config.APP_ORIGIN or '').strip().rstrip('/')
    if not origin.startswith('https://'):
        return None
    parsed = urlparse(origin)
    host = (parsed.hostname or '').lower()
    if not host or host in ('localhost', '127.0.0.1', '0.0.0.0', '::1'):
        return None
    if path and not path.startswith('/'):
        path = '/' + path
    return origin + path
