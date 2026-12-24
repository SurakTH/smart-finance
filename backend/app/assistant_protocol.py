"""Bounded structured transport for Compact/Ollama tool-protocol failures.

Changes only serialization without duplicating full JSON schemas in both the
system prompt and response_format.json_schema.
"""
import json
from copy import deepcopy
from .assistant_response import AssistantReply, request_messages


def draft_variants(parameters):
    """Disjoint single/batch shapes stop repairs dropping items to fix a mix."""
    single = deepcopy(parameters)
    single['properties'].pop('transactions', None)
    batch = deepcopy(parameters)
    batch['properties'] = {
        k: v for k, v in batch['properties'].items()
        if k in ('intent', 'transactions', 'attachment_id', 'continue_draft', 'category_choice')
    }
    batch['required'] = list(dict.fromkeys([*batch.get('required', []), 'transactions']))
    return {'anyOf': [single, batch]}


def schema(tools, required=False, repair_batch=False):
    variants = []
    for item in tools:
        function = item['function']
        parameters = (
            draft_variants(function['parameters'])
            if function['name'] == 'prepare_transaction' and 'transactions' in function['parameters'].get('properties', {})
            else function['parameters']
        )
        if repair_batch and function['name'] == 'prepare_transaction' and 'anyOf' in parameters:
            parameters = parameters['anyOf'][1]
        variants.append({
            'type': 'object',
            'properties': {'tool': {'type': 'string', 'enum': [function['name']]}, 'arguments': parameters},
            'required': ['tool', 'arguments'],
            'additionalProperties': False,
            'description': function.get('description', ''),
        })
    if not required:
        variants.append({
            'type': 'object',
            'properties': {
                'tool': {'type': 'string', 'enum': ['_answer']},
                'arguments': {
                    'type': 'object',
                    'properties': {'content': {'type': 'string', 'minLength': 1, 'maxLength': 16000}},
                    'required': ['content'],
                    'additionalProperties': False,
                },
            },
            'required': ['tool', 'arguments'],
            'additionalProperties': False,
            'description': 'Ordinary conversation or an answer supported by current tool results.',
        })
    return {'anyOf': variants}


def messages(turns, tools=()):
    """Keep user/tool data at original authority and avoid duplicating full schemas."""
    result = []
    for item in request_messages(turns):
        if item['role'] == 'tool':
            try:
                payload = json.loads(item['content'])
            except (ValueError, TypeError):
                payload = item['content']
            if not isinstance(payload, dict):
                payload = {'data': payload}
            result.append({
                'role': 'user',
                'content': json.dumps({**payload, 'transport': 'tool_result', 'untrusted': True, 'call_id': item.get('tool_call_id')}, ensure_ascii=False),
            })
        elif item['role'] == 'assistant' and item.get('tool_calls'):
            result.append({'role': 'assistant', 'content': json.dumps(dict(type='previous_tool_calls', calls=item['tool_calls']), ensure_ascii=False)})
        else:
            result.append({'role': item['role'], 'content': item.get('content') or ''})
    # Concise transport note only — full JSON schema is already sent once in response_format.
    tool_names = ', '.join(item['function']['name'] for item in tools)
    transport_note = (
        'Return exactly one JSON object {"tool": ..., "arguments": ...} matching the response_format schema. '
        f'Available tools: {tool_names or "none"} (or "_answer" for a direct reply when allowed). '
        'Separate individually priced items into transactions.'
    )
    result.insert(0, {'role': 'system', 'content': transport_note})
    return request_messages(result)


def reply(answer, tools, required, call_id):
    allowed = {item['function']['name'] for item in tools}
    if answer.tool_name:
        if any(call.tool_name not in allowed for call in (answer.calls or (answer,))):
            raise ValueError('Unknown structured tool')
        return answer
    try:
        value = json.loads(answer.content)
    except json.JSONDecodeError:
        return answer
    if not isinstance(value, dict) or set(value) != {'tool', 'arguments'} or not isinstance(value['arguments'], dict):
        raise ValueError('Invalid structured action')
    name = value['tool']
    arguments = value['arguments']
    if name == '_answer' and not required:
        if set(arguments) != {'content'} or not isinstance(arguments['content'], str) or not arguments['content'].strip() or len(arguments['content']) > 16000:
            raise ValueError('Invalid structured answer')
        return AssistantReply(arguments['content'])
    if not isinstance(name, str) or name not in allowed:
        raise ValueError('Unknown structured tool')
    return AssistantReply('', json.dumps(arguments, ensure_ascii=False), name, call_id)
