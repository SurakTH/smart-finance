"""Separate visible replies from untrusted tool arguments and private reasoning."""
import json
import re
import time
from dataclasses import dataclass, field

MAX_PRIVATE_BYTES = 1_048_576
MAX_RESPONSE_BYTES = 16_777_216
MAX_TOOL_CALLS = 6
MAX_THOUGHT_STREAM = 12_000

ALLOWED_TOOLS = frozenset({
    'fetch_finance',
    'lookup_workspace',
    'calculate',
    'prepare_transaction',
    'prepare_correction',
    'prepare_management_plan',
    'prepare_inbox_action',
    'reconcile_statement',
    'load_toolkit',
    'render_receipt',
})


@dataclass
class AssistantReply:
    content: str
    draft: str | None = None
    tool_name: str | None = None
    call_id: str | None = None
    # Provider continuation state lives only in this request. Never persist,
    # publish, log or carry it to a different provider or conversation.
    continuation: dict | None = field(default=None, repr=False, compare=False)
    calls: tuple = field(default=(), repr=False, compare=False)


def private_fields(message):
    fields = {}
    for key in ('reasoning_content', 'reasoning'):
        if message.get(key) is not None:
            if not isinstance(message[key], str):
                raise ValueError('Invalid continuation')
            fields[key] = message[key]
    if message.get('reasoning_details') is not None:
        details = message['reasoning_details']
        if not isinstance(details, list) or len(details) > 1024 or any(not isinstance(d, dict) for d in details):
            raise ValueError('Invalid continuation')
        fields['reasoning_details'] = details
    if len(json.dumps(fields, ensure_ascii=False).encode()) > MAX_PRIVATE_BYTES:
        raise ValueError('Continuation limit')
    return fields


def assistant_message(answer):
    if answer.continuation:
        return answer.continuation
    if answer.tool_name:
        return {
            'role': 'assistant',
            'content': '',
            'tool_calls': [{'id': answer.call_id, 'type': 'function', 'function': {'name': answer.tool_name, 'arguments': answer.draft}}],
        }
    return {'role': 'assistant', 'content': answer.content}


def request_messages(messages):
    """Keep system instruction stable at messages[0] without reordering tool pairs."""
    systems = [m['content'] for m in messages if m['role'] == 'system']
    if any(not isinstance(content, str) for content in systems):
        raise ValueError('Invalid system instruction')
    prefix = [{'role': 'system', 'content': '\n\n'.join(systems)}] if systems else []
    return prefix + [m for m in messages if m['role'] != 'system']


_THOUGHT_PAIR_RE = re.compile(
    r'<think\b[^>]*>(?P<t1>.*?)</think>'
    r'|<thinking\b[^>]*>(?P<t2>.*?)</thinking>'
    r'|<thought\b[^>]*>(?P<t3>.*?)</thought>'
    r'|<\|thought\|>(?P<t4>.*?)(?:<\|/?thought\|>)'
    r'|<\|channel>thought\b[^>]*>(?P<t5>.*?)<channel\|>'
    r'|<\|channel>thought\s*(?P<t6>.*?)<channel\|>',
    flags=re.S | re.I,
)
_THOUGHT_OPEN_RE = re.compile(
    r'<think\b[^>]*>|<thinking\b[^>]*>|<thought\b[^>]*>|<\|thought\|>|<\|channel>thought(?:\b[^>]*>|\s*)',
    flags=re.I,
)
_THOUGHT_ORPHAN_CLOSE_RE = re.compile(
    r'</think>|</thinking>|</thought>|<\|/thought\|>|<channel\|>',
    flags=re.I,
)
_TAG_MARKERS = (
    '<think>', '</think>',
    '<thinking>', '</thinking>',
    '<thought>', '</thought>',
    '<|thought|>', '<|/thought|>',
    '<|channel>thought', '<channel|>',
)
_MAX_TAG_MARKER_LEN = max(len(m) for m in _TAG_MARKERS) + 8
_UNCLOSED_OPEN_TAG_RE = re.compile(r'<(?:think|thinking|thought)\s[^>]*$', flags=re.I)


def _trailing_tag_holdback(text: str) -> int:
    """Return how many trailing characters could be an incomplete thought tag."""
    if not text:
        return 0
    window_start = max(0, len(text) - _MAX_TAG_MARKER_LEN)
    idx = text.rfind('<', window_start)
    if idx == -1:
        return 0
    tail = text[idx:].lower()
    if any(m.startswith(tail) and len(tail) < len(m) for m in _TAG_MARKERS):
        return len(text) - idx
    if _UNCLOSED_OPEN_TAG_RE.fullmatch(tail):
        return len(text) - idx
    return 0


def split_thought_blocks(text: str, *, streaming: bool = False) -> tuple[str, str]:
    """Separate visible prose from inline thought blocks (handles all tag dialects + orphan closers)."""
    if not text:
        return '', ''
    thoughts: list[str] = []

    def _collect(match: re.Match) -> str:
        for grp in match.groups():
            if grp:
                thoughts.append(grp)
                break
        return ''

    cleaned = _THOUGHT_PAIR_RE.sub(_collect, text)

    # Handle template-prefilled orphan closing tag ONLY when no closed thought pair preceded it
    # (prevents stray/quoted </think> in visible prose from erasing preceding answer text).
    had_closed_pair = bool(thoughts)
    first_open = _THOUGHT_OPEN_RE.search(cleaned)
    first_close = _THOUGHT_ORPHAN_CLOSE_RE.search(cleaned)
    if not had_closed_pair and first_close and (first_open is None or first_close.start() < first_open.start()):
        orphan_thought = cleaned[:first_close.start()]
        if orphan_thought:
            thoughts.append(orphan_thought)
        cleaned = cleaned[first_close.end():]
        first_open = _THOUGHT_OPEN_RE.search(cleaned)
    elif had_closed_pair and first_close:
        cleaned = _THOUGHT_ORPHAN_CLOSE_RE.sub('', cleaned)
        first_open = _THOUGHT_OPEN_RE.search(cleaned)

    if first_open:
        open_thought = cleaned[first_open.end():]
        if streaming:
            hold = _trailing_tag_holdback(open_thought)
            if hold:
                open_thought = open_thought[:-hold]
        if open_thought:
            thoughts.append(open_thought)
        cleaned = cleaned[:first_open.start()]
    elif streaming:
        hold = _trailing_tag_holdback(cleaned)
        if hold:
            cleaned = cleaned[:-hold]

    visible_text = cleaned.lstrip() if streaming else cleaned.strip()
    thought_text = '\n'.join(t.strip() for t in thoughts if t.strip()) if not streaming else ''.join(thoughts).lstrip()
    return visible_text, thought_text


def visible(text):
    return split_thought_blocks(text, streaming=False)[0]


def visible_stream_prefix(text):
    """Return the visible prefix safe to emit incrementally while streaming."""
    return split_thought_blocks(text, streaming=True)[0]


def _extract_reasoning_details_text(details) -> str:
    parts = []
    for item in details:
        if not isinstance(item, dict):
            continue
        item_type = str(item.get('type') or '').lower()
        if 'encrypted' in item_type or 'signature' in item_type:
            continue
        for key in ('text', 'summary'):
            val = item.get(key)
            if isinstance(val, str) and val:
                parts.append(val)
                break
    return ''.join(parts)


def completion_choice(choice, allow_unknown_tools=False):
    from .ai_errors import AIRequestError
    if choice.get('finish_reason') == 'length':
        msg = choice.get('message') if isinstance(choice.get('message'), dict) else {}
        partial = visible(msg.get('content') or '') if isinstance(msg.get('content'), str) else ''
        raise AIRequestError('output_limit', partial_text=partial)
    return completion(choice['message'], allow_unknown_tools=allow_unknown_tools)


def completion(message, allow_unknown_tools=False):
    if not isinstance(message, dict):
        raise ValueError('Invalid message')
    content = message.get('content') or ''
    if not isinstance(content, str) or len(content) > 16000:
        raise ValueError('Invalid response')
    tools = message.get('tool_calls') or []
    if not isinstance(tools, list) or len(tools) > MAX_TOOL_CALLS:
        raise ValueError('Too many tools')
    if len(tools) > 1:
        calls = tuple(completion({'tool_calls': [tool]}, allow_unknown_tools=allow_unknown_tools) for tool in tools)
        if len({c.call_id for c in calls}) != len(calls):
            raise ValueError('Duplicate tool id')
        continuation = {
            'role': 'assistant',
            'content': content,
            'tool_calls': [c.continuation['tool_calls'][0] for c in calls],
            **private_fields(message),
        }
        return AssistantReply('', continuation=continuation, calls=calls)
    if not tools:
        if not visible(content):
            raise ValueError('Empty completion')
        return AssistantReply(visible(content), continuation={'role': 'assistant', 'content': content, **private_fields(message)})
    tool = tools[0]
    if not isinstance(tool, dict):
        raise ValueError('Invalid tool')
    function = tool.get('function', {})
    if not isinstance(function, dict):
        raise ValueError('Invalid function')
    fn_name = function.get('name')
    if tool.get('type') not in (None, '', 'function') or not isinstance(fn_name, str) or not re.fullmatch(r'[a-zA-Z0-9_.-]{1,100}', fn_name):
        raise ValueError('Unknown tool')
    if not allow_unknown_tools and fn_name not in ALLOWED_TOOLS:
        raise ValueError('Unknown tool')
    arguments = function.get('arguments')
    if not isinstance(arguments, str) or len(arguments) > 16000:
        raise ValueError('Invalid arguments')
    identifier = tool.get('id') or 'call_sf_read'
    if not isinstance(identifier, str) or not re.fullmatch(r'[a-zA-Z0-9_.:-]{1,100}', identifier):
        raise ValueError('Invalid tool id')
    continuation = {
        'role': 'assistant',
        'content': content,
        'tool_calls': [{'id': identifier, 'type': 'function', 'function': {'name': function['name'], 'arguments': arguments}}],
        **private_fields(message),
    }
    return AssistantReply('', arguments, function['name'], identifier, continuation)


def read_stream(response, job, deadline=None, allow_unknown_tools=False):
    """Stream OpenAI-compatible SSE chunks with separate thought & visible delta channels."""
    from .chat_stream import publish
    from .ai_errors import AIRequestError
    text = ''
    emitted = ''
    structured_thought = ''
    emitted_thought = ''
    thinking_stage_sent = False
    tools = {}
    tool_seen = False
    finished = False
    fields = []
    size = 0
    private = {}
    private_size = 0
    limit_at = deadline if deadline is not None else time.monotonic() + 90

    def emit_thought(inline_thought: str = ''):
        nonlocal emitted_thought, thinking_stage_sent
        if tool_seen or getattr(job, '_suppress_preview', False) or not getattr(job, '_stream_thoughts', False):
            return
        combined = (structured_thought + ('\n' if structured_thought and inline_thought else '') + inline_thought)[:MAX_THOUGHT_STREAM]
        if not combined:
            return
        if not thinking_stage_sent and not emitted:
            thinking_stage_sent = True
            publish(job, 'progress', stage='thinking')
        if combined.startswith(emitted_thought) and len(combined) > len(emitted_thought):
            chunk = combined[len(emitted_thought):]
            emitted_thought = combined
            publish(job, 'thought', text=chunk, snapshot=False)
        elif combined != emitted_thought:
            emitted_thought = combined
            publish(job, 'thought', text=combined, snapshot=True)

    import httpx
    try:
        for line in response.iter_lines():
            from .chat_stop import check
            check(job)
            size += len(line.encode()) + 1
            if size > MAX_RESPONSE_BYTES:
                raise ValueError('Stream limit')
            if time.monotonic() > limit_at:
                raise AIRequestError('timeout', partial_text=visible(text))
            if line.startswith('data:'):
                fields.append(line[5:].lstrip())
            elif line == '':
                if not fields:
                    continue
                raw = '\n'.join(fields)
                fields = []
                if raw == '[DONE]':
                    finished = True
                    break
                data = json.loads(raw)
                if not isinstance(data, dict) or 'error' in data:
                    raise ValueError('Invalid stream')
                choices = data.get('choices', [])
                if not isinstance(choices, list):
                    raise ValueError('Invalid choices')
                if not choices:
                    continue
                choice = choices[0]
                if not isinstance(choice, dict):
                    raise ValueError('Invalid choice')
                delta = choice.get('delta', {})
                if not isinstance(delta, dict):
                    raise ValueError('Invalid delta')
                thought_updated = False
                for key in ('reasoning_content', 'reasoning'):
                    if delta.get(key) is not None:
                        if not isinstance(delta[key], str):
                            raise ValueError('Invalid continuation')
                        private[key] = private.get(key, '') + delta[key]
                        private_size += len(delta[key].encode())
                        if len(structured_thought) < MAX_THOUGHT_STREAM and delta[key]:
                            structured_thought = (structured_thought + delta[key])[:MAX_THOUGHT_STREAM]
                            thought_updated = True
                if delta.get('reasoning_details') is not None:
                    details = delta['reasoning_details']
                    if not isinstance(details, list):
                        raise ValueError('Invalid continuation')
                    private.setdefault('reasoning_details', []).extend(details)
                    private_size += len(json.dumps(details, ensure_ascii=False).encode())
                    if len(private['reasoning_details']) > 1024:
                        raise ValueError('Continuation limit')
                    extracted = _extract_reasoning_details_text(details)
                    if extracted and len(structured_thought) < MAX_THOUGHT_STREAM:
                        structured_thought = (structured_thought + extracted)[:MAX_THOUGHT_STREAM]
                        thought_updated = True
                if private_size > MAX_PRIVATE_BYTES:
                    raise ValueError('Continuation limit')
                if thought_updated:
                    _, inline_thought = split_thought_blocks(text, streaming=True)
                    emit_thought(inline_thought)
                reason = choice.get('finish_reason')
                if reason is not None:
                    if reason == 'length':
                        raise AIRequestError('output_limit', partial_text=visible(text))
                    if reason not in ('stop', 'tool_calls'):
                        raise ValueError('Incomplete completion')
                    finished = True
                calls = delta.get('tool_calls') or []
                if not isinstance(calls, list) or len(calls) > MAX_TOOL_CALLS:
                    raise ValueError('Too many tools')
                for call in calls:
                    if not isinstance(call, dict):
                        raise ValueError('Invalid tool')
                    index = call.get('index', 0)
                    if type(index) is not int or not 0 <= index < MAX_TOOL_CALLS or call.get('type') not in (None, '', 'function'):
                        raise ValueError('Invalid tool')
                    entry = tools.setdefault(index, dict(type='function', id='', function=dict(name='', arguments='')))
                    if not tool_seen:
                        tool_seen = True
                        if emitted:
                            emitted = ''
                            publish(job, 'reset_draft')
                    if call.get('id'):
                        if not isinstance(call['id'], str):
                            raise ValueError('Invalid tool id')
                        entry['id'] += call['id']
                        if len(entry['id']) > 100:
                            raise ValueError('Tool id limit')
                    fn = call.get('function', {})
                    if not isinstance(fn, dict):
                        raise ValueError('Invalid function')
                    n = fn.get('name', '')
                    a = fn.get('arguments', '')
                    if not isinstance(n, str) or not isinstance(a, str):
                        raise ValueError('Invalid arguments')
                    entry['function']['name'] += n
                    entry['function']['arguments'] += a
                    if len(entry['function']['name']) > 100 or len(entry['function']['arguments']) > 16000:
                        raise ValueError('Tool limit')
                part = delta.get('content')
                if part is not None:
                    if not isinstance(part, str) or len(text) + len(part) > 16000:
                        raise ValueError('Content limit')
                    text += part
                    if not tool_seen and not getattr(job, '_suppress_preview', False):
                        shown, inline_thought = split_thought_blocks(text, streaming=True)
                        if inline_thought:
                            emit_thought(inline_thought)
                        if shown.startswith(emitted) and len(shown) > len(emitted):
                            chunk = shown[len(emitted):]
                            emitted = shown
                            publish(job, 'delta', text=chunk, snapshot=False)
                        elif shown != emitted:
                            emitted = shown
                            if shown:
                                publish(job, 'delta', text=shown, snapshot=True)
                            else:
                                publish(job, 'reset_draft')
    except httpx.TimeoutException:
        raise AIRequestError('timeout', partial_text=visible(text)) from None
    if not finished:
        raise ValueError('Interrupted stream')
    # Flush any final held-back characters (e.g. a trailing literal "<") once stream completes cleanly.
    if not tool_seen and not getattr(job, '_suppress_preview', False):
        final_shown, final_thought = split_thought_blocks(text, streaming=False)
        if final_thought:
            emit_thought(final_thought)
        if final_shown.startswith(emitted) and len(final_shown) > len(emitted):
            publish(job, 'delta', text=final_shown[len(emitted):], snapshot=False)
        elif final_shown and final_shown != emitted.rstrip():
            publish(job, 'delta', text=final_shown, snapshot=True)
    message = {'content': text, **private}
    if tool_seen:
        if sorted(tools) != list(range(len(tools))):
            raise ValueError('Invalid tool indices')
        message['tool_calls'] = [{**v, 'id': v['id'] or 'call_sf_read_' + str(k)} for k, v in sorted(tools.items())]
    result = completion(message, allow_unknown_tools=allow_unknown_tools)
    if not result.content and result.draft is None and not result.calls:
        raise ValueError('Empty completion')
    return result
