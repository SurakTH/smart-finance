"""Separate visible replies from untrusted tool arguments and private reasoning."""
import json
import re
import time
from dataclasses import dataclass, field

MAX_PRIVATE_BYTES = 1_048_576
MAX_RESPONSE_BYTES = 16_777_216
MAX_TOOL_CALLS = 6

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


_THOUGHT_RE = re.compile(r'<think\b[^>]*>.*?(?:</think>|$)|<thought\b[^>]*>.*?(?:</thought>|$)|<\|thought\|>.*?(?:<\|thought\|>|$)', flags=re.S | re.I)
_THOUGHT_CLOSED_RE = re.compile(r'<think\b[^>]*>.*?</think>|<thought\b[^>]*>.*?</thought>|<\|thought\|>.*?<\|thought\|>', flags=re.S | re.I)
_THOUGHT_OPEN_RE = re.compile(r'<think\b|<thought\b|<\|thought\|>', flags=re.I)


def visible(text):
    return _THOUGHT_RE.sub('', text).strip()


def visible_stream_prefix(text):
    """Return the visible prefix safe to emit incrementally while streaming."""
    if _THOUGHT_OPEN_RE.search(text):
        cleaned = _THOUGHT_CLOSED_RE.sub('', text)
        match = _THOUGHT_OPEN_RE.search(cleaned)
        if match:
            cleaned = cleaned[:match.start()]
        return cleaned.lstrip()
    return text.lstrip()


def completion_choice(choice, allow_unknown_tools=False):
    from .ai_errors import AIRequestError
    if choice.get('finish_reason') == 'length':
        raise AIRequestError('output_limit')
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
    """Stream OpenAI-compatible SSE chunks with incremental delta publishing."""
    from .chat_stream import publish
    text = ''
    emitted = ''
    tools = {}
    tool_seen = False
    finished = False
    fields = []
    size = 0
    private = {}
    private_size = 0
    limit_at = deadline if deadline is not None else time.monotonic() + 90
    for line in response.iter_lines():
        from .chat_stop import check
        check(job)
        size += len(line.encode()) + 1
        if size > MAX_RESPONSE_BYTES or time.monotonic() > limit_at:
            raise ValueError('Stream limit')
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
            for key in ('reasoning_content', 'reasoning'):
                if delta.get(key) is not None:
                    if not isinstance(delta[key], str):
                        raise ValueError('Invalid continuation')
                    private[key] = private.get(key, '') + delta[key]
                    private_size += len(delta[key].encode())
            if delta.get('reasoning_details') is not None:
                details = delta['reasoning_details']
                if not isinstance(details, list):
                    raise ValueError('Invalid continuation')
                private.setdefault('reasoning_details', []).extend(details)
                private_size += len(json.dumps(details, ensure_ascii=False).encode())
                if len(private['reasoning_details']) > 1024:
                    raise ValueError('Continuation limit')
            if private_size > MAX_PRIVATE_BYTES:
                raise ValueError('Continuation limit')
            reason = choice.get('finish_reason')
            if reason is not None:
                if reason == 'length':
                    from .ai_errors import AIRequestError
                    raise AIRequestError('output_limit')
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
                tool_seen = True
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
                    shown = visible_stream_prefix(text)
                    if shown.startswith(emitted) and len(shown) > len(emitted):
                        chunk = shown[len(emitted):]
                        emitted = shown
                        publish(job, 'delta', text=chunk, snapshot=False)
                    elif shown and shown != emitted:
                        emitted = shown
                        publish(job, 'delta', text=shown, snapshot=True)
    if not finished:
        raise ValueError('Interrupted stream')
    message = {'content': text, **private}
    if tool_seen:
        if sorted(tools) != list(range(len(tools))):
            raise ValueError('Invalid tool indices')
        message['tool_calls'] = [{**v, 'id': v['id'] or 'call_sf_read_' + str(k)} for k, v in sorted(tools.items())]
    result = completion(message, allow_unknown_tools=allow_unknown_tools)
    if not result.content and result.draft is None and not result.calls:
        raise ValueError('Empty completion')
    return result
