"""Cached hybrid tool catalog (Standard static 8-tool vs Compact lean catalog) and pure preflight checks."""
import copy
from functools import lru_cache
import json
from pydantic import BaseModel, ConfigDict, ValidationError
from typing import Literal
from sqlalchemy import select
from .models import Account
from .tool_arguments import issues


class Toolkit(BaseModel):
    model_config = ConfigDict(extra='forbid')
    toolkit: Literal['management', 'corrections', 'inbox', 'statement', 'receipt']


STANDARD_TOOL_NAMES = (
    'prepare_transaction',
    'fetch_finance',
    'lookup_workspace',
    'calculate',
    'prepare_correction',
    'prepare_management_plan',
    'prepare_inbox_action',
    'reconcile_statement',
)

COMPACT_BASE_NAMES = (
    'prepare_transaction',
    'fetch_finance',
    'lookup_workspace',
    'calculate',
)


def _raw_tools_by_name():
    from .chat_dialogue import tool as tx_tool
    from .assistant_management import tool as management_tool
    from .assistant_finance import tools as correction_tools
    from .assistant_lookup import tool as lookup_tool
    from .assistant_data import tool as fetch_tool
    from .assistant_calculator import tool as calc_tool
    from .assistant_inbox_statement import inbox_tool, reconcile_tool
    items = [
        fetch_tool(),
        lookup_tool(),
        calc_tool(),
        tx_tool(),
        *correction_tools(),
        management_tool(),
        inbox_tool(),
        reconcile_tool(),
    ]
    return {item['function']['name']: item for item in items}


def all_tools():
    return list(_raw_tools_by_name().values())


def inline_schema(schema):
    """Expose complete item shapes to tool templates that don't resolve $ref."""
    definitions = schema.get('$defs', {})

    def visit(value, seen=()):
        if isinstance(value, list):
            return [visit(v, seen) for v in value]
        if not isinstance(value, dict):
            return value
        ref = value.get('$ref')
        if ref:
            name = ref.removeprefix('#/$defs/')
            if ref != '#/$defs/' + name or name not in definitions or name in seen:
                raise ValueError('Unsupported tool schema reference')
            return visit({**definitions[name], **{k: v for k, v in value.items() if k != '$ref'}}, (*seen, name))
        return {k: visit(v, seen) for k, v in value.items() if k not in ('$defs', 'discriminator')}

    return visit(schema)


def _simplify_schema(value):
    """Strip Pydantic title/default/nullable anyOf boilerplate across all tools to shrink prompt tokens."""
    if isinstance(value, list):
        return [_simplify_schema(v) for v in value]
    if not isinstance(value, dict):
        return value
    if 'anyOf' in value:
        choices = [v for v in value['anyOf'] if v != {'type': 'null'}]
        if len(choices) == 1:
            return _simplify_schema({**choices[0], **{k: v for k, v in value.items() if k != 'anyOf'}})
    return {k: _simplify_schema(v) for k, v in value.items() if k not in ('title', 'default')}


def draft_schema():
    """Clean prepare_transaction schema without legacy reply/chat distraction."""
    from .chat_dialogue import Suggestion

    schema = _simplify_schema(Suggestion.model_json_schema())
    for model in [schema, *schema.get('$defs', {}).values()]:
        props = model.get('properties', {})
        props.pop('reply', None)
        if 'intent' in props:
            props['intent'] = {'type': 'string', 'enum': ['create']}
        if 'description' in props:
            props['description']['description'] = 'Required concise Thai description of the item/purpose (e.g. "กาแฟ", "ค่าซักรีด", "ยอดยกมาธนาคาร"); no newlines.'
        if 'amount' in props:
            props['amount']['description'] = 'Integer SATANG: 60 baht=6000. Omit only if unknown. Separate prices => transactions array.'
        if 'account' in props:
            props['account']['description'] = 'Exact wallet name from workspace_reference_names (NOT UUID).'
        if 'transactions' in props:
            props['transactions']['description'] = 'Separate purchases (up to 10): [{description,amount,...}]. Omit root single-item fields.'
            item_props = props['transactions'].get('items', {}).get('properties', {})
            if 'kind' in item_props:
                item_props['kind']['description'] = 'Required per item: expense, income, transfer, card_payment, or opening.'
        if 'category' in props:
            props['category']['description'] = 'Existing category name. Omit when category_choice=ask or kind=opening/transfer/card_payment.'
        if 'continue_draft' in props:
            props['continue_draft']['description'] = 'true=amend current pending/partial draft keeping unchanged fields; false=new purchase.'
            model['required'] = list(dict.fromkeys([*model.get('required', []), 'continue_draft']))
        elif 'category_choice' in props:
            props['category_choice'].pop('description', None)
        order = (
            'intent', 'continue_draft', 'kind', 'description', 'amount', 'account',
            'category_choice', 'category', 'other_account', 'occurred_on',
            'transactions', 'attachment_id',
            'receipt_paid_satang', 'receipt_gross_satang', 'receipt_discount_satang',
            'receipt_fee_satang', 'receipt_date_readable',
            'account_id', 'category_id', 'other_account_id',
        )
        model['properties'] = {k: props[k] for k in order if k in props}
    return schema


def _compact_strip(value):
    if isinstance(value, dict):
        return {k: _compact_strip(v) for k, v in value.items() if k != 'title'}
    if isinstance(value, list):
        return [_compact_strip(v) for v in value]
    return value


@lru_cache(maxsize=64)
def _cached_catalog(profile: str, active_key: tuple[str, ...], has_images: bool, include_uuids: bool):
    by_name = _raw_tools_by_name()
    active = set(active_key)
    result = []
    if profile == 'standard':
        # Static immutable tool catalog for KV-cache preservation and zero discovery roundtrips.
        for name in STANDARD_TOOL_NAMES:
            result.append(copy.deepcopy(by_name[name]))
        if 'receipt_answer' in active:
            result.append({
                'type': 'function',
                'function': {
                    'name': 'render_receipt',
                    'description': 'Return structured receipt OCR summary (paid amount, gross, discount, fee, printed date) for image-only questions.',
                    'parameters': {'type': 'object', 'properties': {}, 'additionalProperties': False},
                },
            })
    else:
        names = list(COMPACT_BASE_NAMES)
        if 'management' in active:
            names.append('prepare_management_plan')
        if 'corrections' in active:
            names.append('prepare_correction')
        if 'inbox' in active:
            names.append('prepare_inbox_action')
        if 'statement' in active:
            names.append('reconcile_statement')
        for name in names:
            result.append(copy.deepcopy(by_name[name]))
        result.append({
            'type': 'function',
            'function': {
                'name': 'load_toolkit',
                'description': 'Load extra tools when needed: management (accounts/budgets/goals/recurring), corrections (edit/reverse saved transactions), inbox (confirm/reject AI Inbox), statement (CSV reconciliation), receipt (view original image).',
                'parameters': Toolkit.model_json_schema(),
            },
        })
        if 'receipt_answer' in active:
            result.append({
                'type': 'function',
                'function': {
                    'name': 'render_receipt',
                    'description': 'Explain the latest receipt: paid amount, gross, discount, fee, and printed date.',
                    'parameters': {'type': 'object', 'properties': {}, 'additionalProperties': False},
                },
            })

    for item in result:
        fn = item['function']
        if fn['name'] == 'prepare_transaction':
            fn['parameters'] = draft_schema()
        else:
            fn['parameters'] = _simplify_schema(fn['parameters'])
        fn['parameters'] = inline_schema(fn['parameters'])
    result = _compact_strip(result)
    if not include_uuids:
        result = name_first_tools(result)
    if not has_images:
        result = without_image_fields(result)
    return result


def catalog_for_profile(profile: str = 'standard', active=(), has_images: bool = True, include_uuids: bool = True):
    """Return a deep-copied cached tool catalog for the given profile."""
    # Standard profile keeps static UUIDs and never mutates mid-turn.
    if profile == 'standard':
        include_uuids = True
    return copy.deepcopy(_cached_catalog(profile, tuple(sorted(set(active))), bool(has_images), bool(include_uuids)))


def catalog(active=()):
    """Backward-compatible helper returning the Compact-style catalog."""
    return catalog_for_profile('compact', active=active, has_images=True, include_uuids=True)


def validate_draft(db, room, name, raw):
    from .chat_dialogue import Suggestion
    from .assistant_management import Plan
    from .assistant_finance import Correct
    from .assistant_inbox_statement import InboxActionPlan
    model = {
        'prepare_transaction': Suggestion,
        'prepare_management_plan': Plan,
        'prepare_correction': Correct,
        'prepare_inbox_action': InboxActionPlan,
    }[name]
    try:
        data = model.model_validate_json(raw)
    except ValidationError as error:
        return dict(error='invalid_arguments', issues=issues(error), message='แก้ช่องที่ระบุตาม schema แล้วส่งร่างใหม่ จำนวนเป็นจำนวนเต็มสตางค์ ไม่ต้องให้ผู้ใช้กรอก JSON')
    values = []
    if name == 'prepare_transaction':
        from .chat_dialogue import single_item, normalize_batch
        data = single_item(data)
        if data.continue_draft:
            from .chat_dialogue import continuing
            try:
                data = continuing(db, room, room.user_id, data)
            except ValueError:
                return dict(error='invalid_continuation', issues=[dict(field='continue_draft', code='invalid')], message='No unconfirmed draft exists in this room. Set continue_draft=false for a new entry, or use prepare_correction for a saved entry.')
        data = normalize_batch(data)
        if data.transactions is not None and (data.intent != 'create' or any(getattr(data, k) is not None for k in ('kind', 'description', 'amount', 'account_id', 'category_id', 'other_account_id', 'occurred_on'))):
            return dict(error='invalid_arguments', issues=[dict(field='transactions', code='invalid')], message='A transactions array is supplied. Keep separate items/prices and remove root single-item fields.')
        values = data.transactions if data.transactions is not None else [data]
        for item in values:
            if item.kind in ('income', 'expense') and (item.other_account_id is not None or item.other_account is not None):
                bad_field = 'other_account_id' if item.other_account_id is not None else 'other_account'
                return dict(error='invalid_arguments', issues=[dict(field=bad_field, code='invalid')], message='income/expense uses category, not other_account. Omit other_account/other_account_id and resubmit.')
            if item.kind in ('transfer', 'card_payment') and (item.category_id is not None or item.category is not None):
                bad_field = 'category_id' if item.category_id is not None else 'category'
                return dict(error='invalid_arguments', issues=[dict(field=bad_field, code='invalid')], message='transfer/card_payment uses other_account, not category. Omit category/category_id and resubmit.')
        source = str(data.attachment_id) if data.attachment_id else None
        sources = {str(item.attachment_id) for item in [data, *values] if item.attachment_id}
        if sources:
            from .models import Message
            owned = set(db.scalars(select(Message.attachment_id).where(Message.workspace_id == room.workspace_id, Message.conversation_id == room.id, Message.role == 'user', Message.attachment_id.in_(sources))))
            if sources - owned:
                return dict(error='invalid_source', issues=[dict(field='attachment_id', code='unknown_reference')], message='Attachment is not an authorized user image in this room. Omit attachment_id or use the room receipt reference.')
        if data.transactions is not None and any(item.attachment_id and str(item.attachment_id) != source for item in values):
            return dict(error='invalid_source', issues=[dict(field='attachment_id', code='invalid')], message='Put the single consistent attachment_id at the root of the batch.')
    elif name == 'prepare_correction':
        if data.mode == 'edit' and data.changes is None:
            return dict(error='invalid_arguments', issues=[dict(field='changes', code='missing')], message='mode="edit" requires changes; use mode="reverse" to void/delete the entry.')
        if data.changes is not None:
            values = [data.changes]
    elif name == 'prepare_inbox_action':
        values = data.items
    identifiers = {str(getattr(item, key)) for item in values for key in ('account_id', 'category_id', 'other_account_id') if getattr(item, key, None) is not None}
    if identifiers:
        owned = set(db.scalars(select(Account.id).where(Account.workspace_id == room.workspace_id, Account.id.in_(identifiers))))
        bad = [dict(field=key, code='unknown_reference') for key in ('account_id', 'category_id', 'other_account_id') if any(getattr(item, key, None) is not None and str(getattr(item, key)) not in owned for item in values)]
        if bad:
            return dict(error='invalid_reference', issues=bad, message='ID บัญชีหรือหมวดไม่อยู่ในพื้นที่นี้ ใช้ชื่อจริงจาก workspace context หรือ lookup_workspace')
    return None


def merge_transaction_calls(calls):
    """Several new draft calls form ONE atomic review, never separate writes."""
    from .chat_dialogue import Suggestion
    items = []
    attachments = set()
    for call in calls:
        data = Suggestion.model_validate_json(call.draft)
        if data.intent != 'create' or data.continue_draft:
            raise ValueError('Draft continuations must be sequential')
        if data.transactions is not None:
            if any(getattr(data, k) is not None for k in ('kind', 'description', 'amount', 'account', 'category', 'other_account', 'account_id', 'category_id', 'other_account_id', 'occurred_on')):
                raise ValueError('Mixed batch fields')
            values = data.transactions
        else:
            values = [data]
        if data.attachment_id:
            attachments.add(str(data.attachment_id))
        for item in values:
            if item.intent != 'create':
                raise ValueError('Not a draft')
            if data.category_choice == 'ask':
                item = item.model_copy(update={'category_choice': 'ask'})
            value = item.model_dump(mode='json', exclude_unset=True)
            value.pop('transactions', None)
            value.pop('continue_draft', None)
            if item.attachment_id:
                attachments.add(str(item.attachment_id))
            items.append(value)
    if len(items) > 10 or len(attachments) > 1:
        raise ValueError('Batch limit or conflicting receipt')
    result = dict(intent='create', transactions=items)
    if attachments:
        result['attachment_id'] = next(iter(attachments))
    return json.dumps(result, ensure_ascii=False)


def canonical_read(name, raw):
    from .assistant_lookup import Lookup
    from .assistant_calculator import CalcRequest
    from .assistant_inbox_statement import StatementReconcileQuery
    model = {'lookup_workspace': Lookup, 'calculate': CalcRequest, 'reconcile_statement': StatementReconcileQuery}.get(name)
    if model is None:
        return None
    try:
        value = model.model_validate_json(raw).model_dump(mode='json', exclude_defaults=True)
    except ValidationError:
        return None
    return name, json.dumps(value, sort_keys=True, ensure_ascii=False)


def repair_seed(db, room, raw, problem):
    """Keep valid fields of a failed SINGLE draft inside this turn only."""
    from .chat_dialogue import Suggestion, named_references
    from .models import Message
    try:
        value = json.loads(raw)
        if not isinstance(value, dict) or value.get('transactions') is not None:
            return None
        for issue in problem.get('issues', []):
            field = issue.get('field', '')
            if field not in Suggestion.model_fields:
                return None
            value.pop(field, None)
            for name in ('account', 'category', 'other_account'):
                if field in (name, name + '_id'):
                    value.pop(name, None)
                    value.pop(name + '_id', None)
        candidate = Suggestion.model_validate(value)
        if candidate.continue_draft:
            from .chat_dialogue import continuing
            try:
                continuing(db, room, room.user_id, candidate)
            except ValueError:
                value['continue_draft'] = False
        value = Suggestion.model_validate(value).model_dump(mode='json', exclude_unset=True)
        value = json.loads(named_references(db, room, json.dumps(value, ensure_ascii=False)))
        if validate_draft(db, room, 'prepare_transaction', json.dumps(value)):
            return None
        if value.get('attachment_id') and not db.scalar(select(Message.id).where(Message.workspace_id == room.workspace_id, Message.conversation_id == room.id, Message.role == 'user', Message.attachment_id == value['attachment_id']).limit(1)):
            return None
        return value
    except (ValueError, TypeError, ValidationError):
        return None


def merge_repair(raw, seed, room=None):
    """A repair may be a patch; never clear verified fields with empty defaults."""
    value = json.loads(raw)
    if not isinstance(value, dict) or value.get('transactions') is not None:
        return raw
    patch = {key: item for key, item in value.items() if item is not None}
    merged = dict(seed)
    for name in ('account', 'category', 'other_account'):
        if patch.get(name):
            merged.pop(name + '_id', None)
        if patch.get(name + '_id'):
            merged.pop(name, None)
    if patch.get('kind') and patch['kind'] != seed.get('kind'):
        for field in ('category', 'category_id', 'other_account', 'other_account_id'):
            if field not in patch:
                merged.pop(field, None)
    has_existing_draft = bool(
        room is not None and (
            ((room.capture_context or {}).get('ai_followup') or {}).get('draft')
            or (room.capture_context or {}).get('review_action_id')
        )
    )
    continue_val = bool(patch['continue_draft']) if ('continue_draft' in patch and has_existing_draft) else bool(seed.get('continue_draft'))
    return json.dumps({**merged, **patch, 'continue_draft': continue_val}, ensure_ascii=False)


_IMAGE_ONLY_FIELDS = (
    'attachment_id',
    'receipt_paid_satang',
    'receipt_gross_satang',
    'receipt_discount_satang',
    'receipt_fee_satang',
    'receipt_date_readable',
)


def without_image_fields(tools):
    """Do not advertise image provenance in a room that has never had an image."""
    tools = copy.deepcopy(tools)

    def visit(value):
        if isinstance(value, dict):
            if isinstance(value.get('properties'), dict):
                for field in _IMAGE_ONLY_FIELDS:
                    value['properties'].pop(field, None)
            if isinstance(value.get('required'), list):
                value['required'] = [x for x in value['required'] if x not in _IMAGE_ONLY_FIELDS]
            for child in value.values():
                visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)

    for item in tools:
        if item['function']['name'] == 'prepare_transaction':
            visit(item['function']['parameters'])
            item['function']['description'] += ' No image exists in this room: omit attachment_id.'
    return tools


def name_first_tools(tools):
    """Compact-mode helper: hide creation UUID fields until lookup_workspace runs."""
    tools = copy.deepcopy(tools)
    fields = {'account_id', 'category_id', 'other_account_id'}

    def visit(value):
        if isinstance(value, dict):
            props = value.get('properties')
            if isinstance(props, dict):
                for field in fields:
                    props.pop(field, None)
                if 'other_account' in props:
                    props['other_account']['description'] = 'Destination wallet ONLY for transfer/card_payment; omit for income/expense/opening.'
            if isinstance(value.get('required'), list):
                value['required'] = [x for x in value['required'] if x not in fields]
            for child in value.values():
                visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)

    for item in tools:
        if item['function']['name'] == 'prepare_transaction':
            visit(item['function']['parameters'])
            item['function']['description'] = item['function']['description'].replace(
                'Exact names or scoped UUIDs.',
                'Use exact names from workspace context; UUIDs become available after lookup_workspace.',
            )
    return tools
