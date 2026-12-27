"""Unified Hybrid Assistant Runtime: Standard (parallel, KV-cache-safe, live streaming) & Compact (small-model adapter).

All writes remain in the authenticated confirmation endpoint. Runtime validation
is pure; business validation and frozen review creation run after this returns.
"""
import json
import re
import time
import httpx
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select
from .models import Conversation, Message, ChatAction
from .ledger import get_scoped
from .ai_parameters import parameters
from .ai_usage import tracked_stream
from .ai_errors import ensure_response, AIRequestError
from .assistant_response import AssistantReply, completion_choice, read_stream, assistant_message, request_messages, MAX_RESPONSE_BYTES
from .ai_diagnostics import record
from . import chat_stream
from .chat_stop import check as check_stop


def publish(job, kind, **data):
    return chat_stream.publish(job, kind, **data)
from .assistant_tools import catalog_for_profile, Toolkit, validate_draft, canonical_read
from .assistant_limits import REQUESTS, READS
from .harness_profile import capabilities

READ_ONLY_TOOLS = frozenset({'fetch_finance', 'lookup_workspace', 'calculate', 'reconcile_statement'})
DRAFT_TOOLS = frozenset({'prepare_transaction', 'prepare_correction', 'prepare_management_plan', 'prepare_inbox_action'})
_NO_STREAM_OPTIONS_PROVIDERS: set[str] = set()


def converse(db, job, p, client, url, headers, extensions, messages, deadline, read_budget, sandbox=None):
    room = sandbox.room if sandbox else (getattr(job, '_room_snapshot', None) or get_scoped(db, Conversation, job.workspace_id, job.payload['conversation_id']))
    if not sandbox:
        from .assistant_data import authorize
        authorize(db, job, room)

    caps = capabilities(p)
    room_has_image = True if sandbox else bool(
        db.scalar(
            select(Message.id)
            .where(Message.workspace_id == room.workspace_id, Message.conversation_id == room.id, Message.role == 'user', Message.attachment_id.is_not(None))
            .limit(1)
        )
    )
    turns = list(messages)
    from . import assistant_evidence as evidence
    from .semantic_assistant import Scope, general_reply
    from .assistant_contract import claims_review, promises_partial_draft, PARTIAL_REPAIR, REPAIR, UNPREPARED

    task = Scope(('mutation' if sandbox.case in ('transaction', 'followup', 'receipt') else 'query') if sandbox else 'conversation', '')

    receipt_planned = False
    capture_checked = False
    description_checked = False
    repair_base = None
    reference_ids = caps.static_full_catalog
    repaired = False
    repairs = 0
    prose_repairs = 0
    stage = 'thinking'
    active = set(getattr(job, '_assistant_toolkits', []))
    from .receipt_reader import current as receipt_current
    receipt_document = (getattr(job, '_receipt_reading', None) or {}).get('document') or receipt_current(room, getattr(job, '_receipt_id', None))
    if receipt_document and receipt_document.get('is_receipt'):
        active.add('receipt_answer')
    pending = (room.capture_context or {}).get('review_action_id')
    if pending and not sandbox:
        action = db.get(ChatAction, pending)
        if action and action.workspace_id == room.workspace_id and action.conversation_id == room.id and action.status == 'pending' and action.payload.get('type') == 'management':
            active.add('management')

    # Standard profile builds the tool catalog ONCE at turn start so KV/prompt caching stays hot.
    static_tools = sandbox.tools if sandbox else (
        catalog_for_profile('standard', active=active, has_images=room_has_image, include_uuids=True)
        if caps.static_full_catalog
        else None
    )

    queued = []
    batched_ids = set()
    merged_batches = {}
    require_tool = False
    structured = False
    native_failed = False
    repair_batch = False
    provider_key = str(getattr(p, 'id', '') or '')
    include_usage_supported = provider_key not in _NO_STREAM_OPTIONS_PROVIDERS
    TOOLKIT_BY_TOOL = {
        'prepare_management_plan': 'management',
        'prepare_correction': 'corrections',
        'prepare_inbox_action': 'inbox',
        'reconcile_statement': 'statement',
    }

    def active_tools():
        if static_tools is not None:
            return static_tools
        return catalog_for_profile('compact', active=active, has_images=room_has_image, include_uuids=reference_ids)

    def feedback(answer, result):
        batch = merged_batches.pop(answer.call_id, None)
        if batch:
            turns.append(assistant_message(batch))
            for call in batch.calls:
                turns.append({'role': 'tool', 'tool_call_id': call.call_id, 'content': json.dumps(result, ensure_ascii=False)})
            return
        if answer.call_id not in batched_ids:
            turns.append(assistant_message(answer))
        turns.append({'role': 'tool', 'tool_call_id': answer.call_id, 'content': json.dumps(result, ensure_ascii=False)})

    def invalid(answer, result):
        nonlocal repairs, stage, require_tool, repair_base, repair_batch
        stage = 'repairing'
        if answer.tool_name == 'fetch_finance' and result.get('error') == 'balance_filters':
            require_tool = True
        if answer.tool_name == 'prepare_transaction':
            require_tool = True
            try:
                items = json.loads(answer.draft).get('transactions')
                if isinstance(items, list) and 2 <= len(items) <= 10:
                    repair_batch = True
            except (ValueError, AttributeError, TypeError):
                pass
            if not sandbox:
                from .assistant_tools import repair_seed
                repair_base = repair_seed(db, room, answer.draft, result) or repair_base
        repairs += 1
        record(job, 'tool', tool=answer.tool_name, status='invalid', issues=result.get('issues', []))
        publish(job, 'progress', stage='repairing')
        feedback(answer, result)

    def checked(answer):
        record(job, 'synthesis', status='ok')
        if sandbox:
            return AssistantReply(sandbox.finish(answer.content, getattr(job, '_read_cache', {})))
        if getattr(job, '_direct_evidence', None) or getattr(job, '_read_cache', None):
            return AssistantReply(evidence.finish(db, room, job, task, answer.content, getattr(job, '_read_cache', {}), strict_numbers=(caps.name == 'compact')))
        return AssistantReply(general_reply(answer.content, job.payload.get('text', '')))

    def finish():
        record(job, 'synthesis', status='ok')
        publish(job, 'progress', stage='summarizing')
        if getattr(job, '_direct_evidence', None):
            from .assistant_data import fallback
            return AssistantReply(fallback(job))
        cache = getattr(job, '_read_cache', {})
        return AssistantReply(sandbox.finish('', cache) if sandbox else evidence.grounded(db, room, job, task, cache))

    def request(final=False):
        nonlocal structured, native_failed, include_usage_supported
        check_stop(job, True)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise AIRequestError('timeout')
        used = getattr(job, '_assistant_requests', 0)
        if used >= REQUESTS:
            raise AIRequestError('turn_limit')
        job._assistant_requests = used + 1

        tools = active_tools()
        if not final and caps.json_schema_fallback and not sandbox and require_tool:
            structured = True

        # Enable live incremental streaming for normal prose replies; suppress preview only
        # when using Compact JSON-schema wrapping (where raw stream bytes are JSON wrapper).
        job._suppress_preview = bool(structured and not final)
        job._stream_thoughts = bool(not sandbox and not job._suppress_preview and job.payload.get('conversation_id'))

        body = {'model': p.model, 'messages': request_messages(turns), **parameters(p), 'stream': True}
        if include_usage_supported and p.kind in ('openai', 'openrouter', 'groq', 'ollama', 'compatible'):
            body['stream_options'] = {'include_usage': True}
        if not final and structured:
            from .assistant_protocol import messages as protocol_messages, schema as protocol_schema
            body['messages'] = protocol_messages(turns, tools)
            body['response_format'] = {
                'type': 'json_schema',
                'json_schema': {'name': 'assistant_action', 'strict': True, 'schema': protocol_schema(tools, require_tool, repair_batch)},
            }
        elif not final:
            body.update(
                tools=tools,
                tool_choice='required' if require_tool else 'auto',
                parallel_tool_calls=bool(caps.parallel_tools),
            )
        publish(job, 'start')
        publish(job, 'progress', stage='summarizing' if (final or getattr(job, '_direct_evidence', None)) else stage)
        try:
            with tracked_stream(
                db, job, p, client, 'POST', url.rstrip('/') + '/chat/completions',
                headers=headers, extensions=extensions, json=body,
                timeout=httpx.Timeout(min(p.timeout_seconds, remaining), connect=5),
            ) as response:
                ensure_response(response)
                if 'text/event-stream' in response.headers.get('content-type', ''):
                    answer = read_stream(response, job, deadline=deadline, allow_unknown_tools=True)
                else:
                    raw = bytearray()
                    for chunk in response.iter_bytes():
                        check_stop(job)
                        if time.monotonic() > deadline:
                            raise AIRequestError('timeout')
                        raw.extend(chunk)
                        if len(raw) > MAX_RESPONSE_BYTES:
                            raise ValueError('Response too large')
                    parsed_raw = json.loads(bytes(raw))
                    choices = parsed_raw.get('choices') if isinstance(parsed_raw, dict) else None
                    if not isinstance(choices, list) or not choices:
                        raise ValueError('Empty choices')
                    answer = completion_choice(choices[0], allow_unknown_tools=True)
        except AIRequestError as error:
            if include_usage_supported and 'stream_options' in body and error.http_status in (400, 422) and error.field == 'stream_options':
                include_usage_supported = False
                if provider_key:
                    _NO_STREAM_OPTIONS_PROVIDERS.add(provider_key)
                return request(final)
            if (
                caps.json_schema_fallback and not final and not structured and not sandbox
                and (error.http_status == 500 or error.code == 'invalid_response')
                and not getattr(job, '_direct_evidence', None) and not getattr(job, '_read_cache', None)
            ):
                native_failed = True
                structured = True
                record(job, 'fallback', provider_id=p.id, status='limited', error=error.code)
                return request(final)
            raise
        except (ValueError, KeyError, TypeError, IndexError) as error:
            from .ai_usage import BudgetExceeded
            if isinstance(error, BudgetExceeded):
                raise
            if (
                caps.json_schema_fallback and not final and not structured and not sandbox
                and not getattr(job, '_direct_evidence', None) and not getattr(job, '_read_cache', None)
            ):
                native_failed = True
                structured = True
                record(job, 'fallback', provider_id=p.id, status='limited', error='invalid_response')
                return request(final)
            raise

        if not final and structured:
            from .assistant_protocol import reply as protocol_reply
            answer = protocol_reply(answer, tools, require_tool, 'structured_' + str(job._assistant_requests))
        return answer

    for _ in range(REQUESTS * 3):
        try:
            if queued:
                answer = queued.pop(0)
            else:
                batched_ids.clear()
                merged_batches.clear()
                answer = request()
            if answer.calls:
                batch = answer
                if all(c.tool_name == 'prepare_transaction' for c in batch.calls):
                    from .assistant_tools import merge_transaction_calls
                    try:
                        answer = AssistantReply('', merge_transaction_calls(batch.calls), 'prepare_transaction', batch.calls[0].call_id)
                        merged_batches[answer.call_id] = batch
                    except (ValueError, ValidationError):
                        answer = batch
                if answer is not batch:
                    pass
                elif any(c.tool_name not in READ_ONLY_TOOLS for c in batch.calls):
                    turns.append(assistant_message(batch))
                    batched_ids.update(c.call_id for c in batch.calls)
                    for call in answer.calls:
                        feedback(call, dict(error='sequential_required', message='Read-only tools may be batched in parallel. Prepare drafts separately after reading references.'))
                    repairs += 1
                    if repairs >= 2:
                        return finish()
                    continue
                else:
                    turns.append(assistant_message(batch))
                    batched_ids.update(c.call_id for c in batch.calls)
                    queued.extend(batch.calls)
                    answer = queued.pop(0)
        except (httpx.HTTPError, ValueError, KeyError, TypeError, IndexError, RuntimeError, OSError) as error:
            check_stop(job, True)
            if sandbox:
                raise
            direct = getattr(job, '_direct_evidence', None)
            from .assistant_data import identity, natural, fallback
            cache = getattr(job, '_read_cache', {})
            cached = bool(cache) and getattr(job, '_read_cache_actor', None) == identity(job)
            if not direct and not cached:
                from .ai_errors import diagnose
                err_code = diagnose(error)
                partial = (getattr(error, 'partial_text', '') or '').strip()
                cut_mid_number = bool(re.search(r'[0-9๐-๙][.,]?$', partial))
                if err_code in ('output_limit', 'timeout') and len(partial) >= 40 and not cut_mid_number:
                    verdict = general_reply(partial, job.payload.get('text', ''))
                    if verdict not in (evidence.UNVERIFIED, evidence.NO_WRITE) and not claims_review(verdict):
                        note = (
                            '\n\n---\n_หมายเหตุ: คำตอบถูกตัดเพราะถึงเพดาน output tokens ของโมเดล แนะนำเพิ่ม max_tokens หรือลดระดับ Thinking ในหน้าตั้งค่า AI_'
                            if err_code == 'output_limit'
                            else '\n\n---\n_หมายเหตุ: คำตอบถูกตัดเพราะเกินเวลารอ (Timeout) แนะนำเพิ่ม Timeout หรือลดระดับ Thinking ในหน้าตั้งค่า AI_'
                        )
                        record(job, 'synthesis', status='limited', error=err_code)
                        return AssistantReply(verdict + note)
                raise
            from .ai_errors import diagnose
            err_code = diagnose(error)
            record(job, 'provider_error', provider_id=p.id, error=err_code, status='failed')
            record(job, 'synthesis', status='limited', error=err_code)
            if direct:
                partial = (getattr(error, 'partial_text', '') or '').strip()
                if err_code in ('output_limit', 'timeout'):
                    # Do not persist a partial answer cut off mid-number (e.g. "1,2" truncated from "1,250.00").
                    cut_mid_number = bool(re.search(r'[0-9๐-๙][.,]?$', partial))
                    if len(partial) >= 40 and not cut_mid_number:
                        try:
                            validated = natural(job, partial, strict_numbers=(caps.name == 'compact'))
                            note = (
                                '\n\n---\n_หมายเหตุ: คำตอบถูกตัดเพราะถึงเพดาน output tokens ของโมเดล แนะนำเพิ่ม max_tokens หรือลดระดับ Thinking ในหน้าตั้งค่า AI_'
                                if err_code == 'output_limit'
                                else '\n\n---\n_หมายเหตุ: คำตอบถูกตัดเพราะเกินเวลารอ (Timeout) แนะนำเพิ่ม Timeout หรือลดระดับ Thinking ในหน้าตั้งค่า AI_'
                            )
                            return AssistantReply(validated + note)
                        except ValueError:
                            pass
                    note = (
                        '\n\n---\n_หมายเหตุ: โมเดลใช้ tokens เต็มเพดานระหว่างคิด/ตอบ จึงแสดงสรุปยอดจริงจากบัญชีแทน แนะนำเพิ่ม max_tokens หรือลดระดับ Thinking ในหน้าตั้งค่า AI_'
                        if err_code == 'output_limit'
                        else '\n\n---\n_หมายเหตุ: เกินเวลารอของโมเดลระหว่างสรุปคำตอบ จึงแสดงสรุปยอดจริงจากบัญชีแทน แนะนำเพิ่ม Timeout ในหน้าตั้งค่า AI_'
                    )
                    return AssistantReply(fallback(job) + note)
                return finish()
            if task.kind == 'mutation':
                return AssistantReply('ฉันอ่านข้อมูลที่เกี่ยวข้องได้แล้ว แต่ยังเตรียมร่างไม่สำเร็จค่ะ ยังไม่ได้บันทึกหรือแก้ข้อมูล')
            return AssistantReply(evidence.grounded(db, room, job, Scope('query', ''), cache))

        # Compact-only receipt decision fallback when small model replies in prose to a new receipt.
        if (
            not answer.tool_name and not receipt_planned and caps.decoupled_ocr
            and job.payload.get('attachment_id') and receipt_document and receipt_document.get('is_receipt')
        ):
            from .receipt_reader import plan as receipt_plan, explain
            receipt_planned = True
            decision = receipt_plan(db, room, job, p, client, url, headers, extensions, receipt_document, deadline)
            if decision.action == 'answer':
                return AssistantReply(explain(receipt_document))
            if decision.action == 'prepare':
                draft = decision.model_dump(mode='json', exclude_none=True, exclude={'action'})
                draft.update(intent='create', attachment_id=job.payload['attachment_id'])
                answer = AssistantReply('', json.dumps(draft, ensure_ascii=False), 'prepare_transaction', 'receipt_plan_' + str(job._assistant_requests))

        # --- PROSE FINALIZATION & TIERED TRUST GUARDRAILS ---
        if not answer.tool_name:
            partial_promise = not sandbox and promises_partial_draft(answer.content, job.payload.get('text', ''))
            if claims_review(answer.content) or partial_promise:
                if repaired:
                    return AssistantReply(UNPREPARED)
                repaired = True
                require_tool = True
                publish(job, 'reset_draft')
                publish(job, 'progress', stage='repairing')
                record(job, 'review_repair', status='invalid')
                turns.append({'role': 'system', 'content': PARTIAL_REPAIR if partial_promise else REPAIR})
                continue

            if not sandbox and not getattr(job, '_direct_evidence', None) and not getattr(job, '_read_cache', None):
                verdict = general_reply(answer.content, job.payload.get('text', ''))
                if verdict == evidence.UNVERIFIED:
                    repairs += 1
                    publish(job, 'reset_draft')
                    if repairs >= 2:
                        return AssistantReply(evidence.UNVERIFIED)
                    require_tool = True
                    publish(job, 'progress', stage='repairing')
                    turns.append({
                        'role': 'system',
                        'content': 'คำตอบก่อนหน้าระบุตัวเลขบัญชีส่วนตัวโดยยังไม่ได้อ่านจากฐานข้อมูล กรุณาเรียก fetch_finance หรือ lookup_workspace ก่อนตอบ ห้ามเดายอดส่วนตัว',
                    })
                    continue
                if verdict == evidence.NO_WRITE:
                    repairs += 1
                    publish(job, 'reset_draft')
                    if repairs >= 2:
                        return AssistantReply(evidence.NO_WRITE)
                    publish(job, 'progress', stage='repairing')
                    turns.append({
                        'role': 'system',
                        'content': 'ห้ามอ้างว่าบันทึกหรือแก้ไขข้อมูลสำเร็จแล้ว หากต้องการเปลี่ยนแปลงข้อมูลให้เรียกเครื่องมือ prepare_* เพื่อสร้างร่างให้ผู้ใช้ยืนยันก่อน',
                    })
                    continue
                record(job, 'synthesis', status='ok')
                return AssistantReply(verdict)

            if getattr(job, '_direct_evidence', None):
                from .assistant_data import natural, fallback
                try:
                    content = natural(job, answer.content, strict_numbers=(caps.name == 'compact'))
                except ValueError as err:
                    prose_repairs += 1
                    publish(job, 'reset_draft')
                    record(job, 'synthesis', status='invalid')
                    publish(job, 'progress', stage='repairing')
                    if prose_repairs >= 2:
                        return AssistantReply(
                            fallback(job)
                            + '\n\n---\n_หมายเหตุ: แสดงสรุปข้อมูลจริงจากบัญชีแทน เนื่องจากข้อความสรุปไม่ผ่านการตรวจสอบความถูกต้องของตัวเลขหรือเงื่อนไขความปลอดภัย_'
                        )
                    offending = getattr(err, 'offending', [])
                    reason = getattr(err, 'reason', '')
                    if str(err) == 'unverified_amount':
                        nums = ', '.join(offending) if offending else ''
                        detail = (
                            f'ตัวเลข ({nums} บาท) ในคำตอบก่อนหน้าดูเหมือนใช้หน่วยสตางค์แทนบาท'
                            if reason == 'satang_confusion' and nums
                            else f'ตัวเลขยอดบัญชี ({nums} บาท) ในคำตอบก่อนหน้าไม่ตรงกับข้อมูลจริงใน facts'
                            if nums
                            else 'จำนวนเงินบาทในคำตอบก่อนหน้าไม่ตรงกับ facts หรือผล calculate ที่อ่านมา'
                        )
                        correction = (
                            f'{detail} กรุณาอ้างยอดบาทจาก facts/calculate โดยตรง ห้ามแปลงหน่วยสตางค์ผิด '
                            '(ยังคงคำอธิบายและตัวเลขแนวทาง/เป้าหมายแนะนำได้ตามปกติ)'
                        )
                    elif reason == 'external_url':
                        correction = 'บอกผลที่ผู้ใช้ถามพร้อมยอดรวมจริงจากข้อมูลที่อ่านมาให้ชัดเจน และตัดลิงก์ URL ภายนอกออก โดยไม่อ้างว่าบันทึก/แก้ไขสำเร็จแล้ว'
                    else:
                        correction = 'บอกผลที่ผู้ใช้ถามพร้อมยอดรวมจริงจากข้อมูลที่อ่านมาให้ชัดเจน โดยไม่อ้างว่าบันทึก/แก้ไขสำเร็จแล้ว และไม่ใส่ลิงก์ URL ภายนอก'
                    turns.append({'role': 'system', 'content': correction})
                    continue
                record(job, 'synthesis', status='ok')
                return AssistantReply(content)

            if task.kind == 'mutation' and not re.search(r'ไหน|อะไร|เท่าไร|เท่าไหร่|\?', answer.content):
                if repaired:
                    return AssistantReply(UNPREPARED)
                repaired = True
                require_tool = True
                publish(job, 'reset_draft')
                publish(job, 'progress', stage='repairing')
                record(job, 'review_repair', status='invalid')
                turns.append({'role': 'system', 'content': REPAIR})
                continue

            return checked(answer)

        # Tool was called — reset require_tool and leave JSON-schema mode unless native API failed.
        require_tool = False
        if not native_failed:
            structured = False

        # --- TOOL EXECUTION ---
        active_names = {t['function']['name'] for t in active_tools()}
        if answer.tool_name not in active_names:
            if sandbox:
                sandbox.last_failure = 'wrong_tool'
                invalid(answer, dict(error='wrong_tool', message='Use only registered tools from the active catalog: ' + ', '.join(sorted(active_names))))
            else:
                kit_needed = TOOLKIT_BY_TOOL.get(answer.tool_name)
                if kit_needed and not caps.static_full_catalog:
                    invalid(answer, dict(
                        error='toolkit_not_loaded',
                        message=f'Call load_toolkit(toolkit="{kit_needed}") first before calling {answer.tool_name}.',
                    ))
                else:
                    invalid(answer, dict(
                        error='unknown_tool',
                        message='Use only registered tools from the active catalog: ' + ', '.join(sorted(active_names)),
                    ))
            if repairs >= 2:
                return finish()
            continue

        if answer.tool_name == 'calculate':
            from .assistant_calculator import run as run_calc
            stage = 'lookup'
            publish(job, 'progress', stage='lookup')
            result = run_calc(answer.draft)
            if result.get('error'):
                invalid(answer, result)
                if repairs >= 2:
                    return finish()
                continue
            calc_vals = list(getattr(job, '_calc_values', []))
            for k in ('result', 'exact', 'income', 'expense', 'net_savings', 'savings_rate_percent', 'delta', 'change_percent', 'principal', 'monthly_payment', 'total_payment', 'total_interest', 'target', 'saved', 'remaining', 'monthly_contribution'):
                v = result.get(k)
                if v is not None and isinstance(v, (str, int, float)):
                    calc_vals.append(str(v))
            job._calc_values = calc_vals
            record(job, 'tool', tool='calculate', status='ok')
            feedback(answer, result)
            continue

        if answer.tool_name == 'render_receipt':
            from .receipt_reader import explain
            try:
                if not receipt_document or json.loads(answer.draft) != {}:
                    raise ValueError('No receipt in scope')
                content = explain(receipt_document)
            except (ValueError, TypeError):
                invalid(answer, dict(error='invalid_arguments', message='render_receipt takes no arguments and requires a receipt in this room.'))
                if repairs >= 2:
                    return finish()
                continue
            record(job, 'tool', tool='render_receipt', status='ok')
            return AssistantReply(content)

        if answer.tool_name == 'fetch_finance':
            from .assistant_data import read as fetch, fallback, BalanceFilterConflict
            from .assistant_calendar import NeedInfo, argument_help
            if read_budget[0] >= READS:
                return AssistantReply(fallback(job)) if getattr(job, '_direct_evidence', None) else finish()
            stage = 'lookup'
            publish(job, 'progress', stage='lookup')
            try:
                result = sandbox.fetch(answer.draft, job) if sandbox else fetch(db, room, job, answer.draft)
            except (ValidationError, ValueError, HTTPException, NeedInfo) as error:
                from .tool_arguments import feedback as argument_feedback
                if sandbox:
                    sandbox.problem(error)
                invalid(
                    answer,
                    dict(
                        error='balance_filters' if isinstance(error, BalanceFilterConflict) else 'invalid_arguments',
                        **argument_help(),
                        **argument_feedback(error),
                    ),
                )
                if repairs >= 2:
                    return AssistantReply(fallback(job)) if getattr(job, '_direct_evidence', None) else AssistantReply('ฉันยังค้นข้อมูลส่วนนี้ไม่สำเร็จค่ะ อยากให้ดูบัญชีหรือช่วงไหนเป็นพิเศษคะ?')
                continue
            job._direct_finance_read = True
            if not sandbox and getattr(job, '_last_fetch_cached', False):
                counts = getattr(job, '_fetch_repeats', {})
                key = job._last_fetch_key
                counts[key] = counts.get(key, 0) + 1
                job._fetch_repeats = counts
                record(job, 'tool', tool=answer.tool_name, status='cached')
                if counts[key] >= 2:
                    return finish()
                feedback(answer, dict(cached=True, dataset_id=result['dataset_id'], facts=result.get('facts'), message='Already read in this turn. Synthesize the answer directly from these facts.'))
                continue
            record(job, 'tool', tool=answer.tool_name, status='ok', resources=[json.loads(answer.draft)['resource']])
            read_budget[0] += 1
            if not caps.static_full_catalog and result.get('items') is not None:
                active.add('corrections')
            feedback(answer, result)
            continue

        if answer.tool_name == 'reconcile_statement':
            if read_budget[0] >= READS:
                return finish()
            stage = 'lookup'
            publish(job, 'progress', stage='lookup')
            if not sandbox:
                from .assistant_data import authorize
                authorize(db, job, room)
            from .assistant_inbox_statement import reconcile
            result = reconcile(db, room, job, answer.draft)
            if result.get('error'):
                invalid(answer, result)
                if repairs >= 2:
                    return AssistantReply('ฉันยังตรวจสอบ Statement นี้ไม่สำเร็จค่ะ กรุณาระบุชื่อบัญชีเงินหรือรหัสชุดนำเข้าอีกครั้ง')
                continue
            read_budget[0] += 1
            record(job, 'tool', tool='reconcile_statement', status='ok')
            feedback(answer, result)
            continue

        if answer.tool_name == 'lookup_workspace':
            if read_budget[0] >= READS:
                return finish()
            cache = getattr(job, '_read_cache', None)
            if cache is None:
                from .assistant_data import identity
                cache = {}
                job._read_cache = cache
                job._read_cache_actor = identity(job)
            key = canonical_read(answer.tool_name, answer.draft)
            if key is not None and key in cache:
                record(job, 'tool', tool=answer.tool_name, status='cached')
                return finish()
            stage = 'lookup'
            publish(job, 'progress', stage='lookup')
            if not sandbox:
                from .assistant_data import authorize
                authorize(db, job, room)
            from .assistant_lookup import read as lookup
            result = sandbox.lookup(answer.draft) if sandbox else lookup(db, room, answer.draft)
            if result.get('error'):
                invalid(answer, result)
                if repairs >= 2:
                    return AssistantReply('ฉันยังค้นข้อมูลตามเงื่อนไขนี้ไม่สำเร็จค่ะ ช่วยระบุชื่อบัญชีหรือหมวดที่ต้องการอีกนิดได้ไหมคะ?')
                continue
            reference_ids = True
            from .assistant_data import remember_lookup
            bindings = remember_lookup(job, result)
            if bindings:
                result = {**result, **bindings}
            read_budget[0] += 1
            if key is not None:
                cache[key] = result
            record(job, 'tool', tool=answer.tool_name, status='ok', resources=[r.get('resource') for r in result.get('results', [])])
            if not sandbox:
                from .assistant_lookup import remember_pages
                remember_pages(room, answer.draft, result)
            from .finance_references import collect
            collect(job, result)
            feedback(answer, result)
            continue

        if answer.tool_name == 'load_toolkit':
            if sandbox:
                raise ValueError('Unexpected sandbox toolkit')
            try:
                kit = Toolkit.model_validate_json(answer.draft).toolkit
            except ValidationError as error:
                from .tool_arguments import issues
                invalid(answer, dict(error='invalid_arguments', issues=issues(error), message='เลือก toolkit: management, corrections, inbox, statement หรือ receipt'))
                if repairs >= 2:
                    return AssistantReply('ฉันยังเลือกเครื่องมือสำหรับงานนี้ไม่สำเร็จค่ะ บอกงานที่ต้องการอีกครั้งได้เลย')
                continue
            if kit == 'receipt':
                from .assistant_images import inspect
                try:
                    image = inspect(db, room, job, p)
                except ValueError:
                    invalid(answer, dict(error='invalid_arguments', message='No authorized available receipt, or this provider cannot read images.'))
                    if repairs >= 2:
                        return finish()
                    continue
                feedback(answer, dict(available=True, attachment_id=image['attachment_id'], untrusted=True))
                if 'receipt' not in active:
                    turns.append(image['message'])
                else:
                    return finish()
                active.add('receipt')
                record(job, 'tool', tool='load_toolkit', status='ok')
                continue
            if kit in active:
                feedback(answer, dict(available=True, toolkit=kit, message='Toolkit already loaded. Proceed with your tool call.'))
                continue
            active.add(kit)
            job._assistant_toolkits = sorted(active)
            record(job, 'tool', tool='load_toolkit', status='ok')
            feedback(answer, dict(available=True, toolkit=kit, message='Toolkit loaded. Proceed to prepare the draft.'))
            continue

        # --- DRAFT TOOLS (prepare_transaction, prepare_correction, prepare_management_plan, prepare_inbox_action) ---
        if answer.tool_name in DRAFT_TOOLS:
            publish(job, 'progress', stage='checking_draft')
            if answer.tool_name == 'prepare_transaction' and not sandbox:
                from .chat_dialogue import named_references
                try:
                    if repair_base:
                        from .assistant_tools import merge_repair
                        answer.draft = merge_repair(answer.draft, repair_base, room=room)
                    answer.draft = named_references(db, room, answer.draft)
                except json.JSONDecodeError:
                    invalid(answer, dict(error='invalid_arguments', issues=[dict(field='arguments', code='invalid_json')], message='Fix malformed JSON arguments using the tool schema. Never ask the user for JSON.'))
                    if repairs >= 2:
                        return AssistantReply(UNPREPARED)
                    continue
                except ValidationError as error:
                    from .tool_arguments import issues
                    invalid(answer, dict(error='invalid_arguments', issues=issues(error), message='Fix these fields using the tool schema. Never ask the user for JSON or satang.'))
                    if repairs >= 2:
                        return AssistantReply(UNPREPARED)
                    continue
                except ValueError as error:
                    from .tool_arguments import feedback as argument_feedback
                    invalid(answer, {**argument_feedback(error), 'error': 'invalid_reference', 'message': 'Use exact existing name strings (or scoped IDs) from workspace_reference_names without mixing accounts and categories. If unknown/ambiguous or user wants to choose, omit that reference and resubmit the partial draft.'})
                    if repairs >= 2:
                        return AssistantReply('ฉันยังจับคู่บัญชีหรือหมวดนี้ไม่ได้ค่ะ ช่วยระบุชื่อที่ต้องการอีกนิด ยังไม่ได้บันทึกข้อมูล')
                    continue
            problem = sandbox.validate(answer.tool_name, answer.draft) if sandbox else validate_draft(db, room, answer.tool_name, answer.draft)
            if problem:
                invalid(answer, problem)
                if repairs >= 2:
                    if problem.get('error') == 'invalid_source':
                        if any(issue.get('code') == 'unknown_reference' for issue in problem.get('issues', [])):
                            return AssistantReply('ไม่พบรูปนี้ในบทสนทนาของคุณค่ะ ยังไม่ได้บันทึก')
                        return AssistantReply('แหล่งรูปของร่างยังไม่ตรงกันค่ะ ยังไม่ได้บันทึกข้อมูล กรุณาเลือกหรือส่งรูปที่ต้องการอีกครั้ง')
                    prefix = {
                        'prepare_correction': 'ยังเตรียมการแก้ไขหรือยกเลิกรายการไม่ได้',
                        'prepare_management_plan': 'ยังเตรียมแผนนี้ไม่ได้',
                        'prepare_inbox_action': 'ยังเตรียมคำสั่งจัดการ Inbox ไม่ได้',
                    }.get(answer.tool_name, 'ยังเตรียมรายการนี้ไม่ได้')
                    return AssistantReply(prefix + 'ค่ะ ข้อมูลร่างยังไม่ครบหรือไม่ตรง ช่วยระบุรายละเอียดเพิ่มเติมอีกนิดนะคะ ยังไม่ได้เปลี่ยนข้อมูล')
                continue
            if answer.tool_name == 'prepare_transaction':
                from .chat_dialogue import Suggestion
                value = Suggestion.model_validate_json(answer.draft)
                if caps.unsourced_amount_guard and not sandbox:
                    from .assistant_amount_source import without_unsourced_amounts
                    grounded_val = without_unsourced_amounts(db, room, job, value)
                    if grounded_val is not value:
                        value = grounded_val
                        answer.draft = value.model_dump_json(exclude_unset=True, exclude_none=True)
                if (
                    caps.draft_completion_helper and not sandbox and not capture_checked and value.intent != 'chat'
                    and value.amount is None and value.transactions is None and not value.continue_draft
                    and not job.payload.get('attachment_id')
                    and re.search(r'(?:[0-9๐-๙][0-9๐-๙,.]*\s*(?:บาท|THB)|฿\s*[0-9๐-๙])', job.payload.get('text', ''), re.I)
                ):
                    capture_checked = True
                    invalid(answer, dict(error='check_missing_amount', issues=[dict(field='amount', code='missing')], message='User message contains currency amounts but draft omitted amount. Include the stated amount in satang if present.'))
                    continue
                if (
                    caps.draft_completion_helper and not sandbox and not description_checked and value.intent != 'chat'
                    and value.description is None and value.transactions is None and not value.continue_draft
                    and not job.payload.get('attachment_id')
                    and value.amount is not None
                    and (value.account_id is not None or value.account is not None)
                    and (value.category_id is not None or value.category is not None)
                    and len((job.payload.get('text', '') or '').strip()) >= 4
                ):
                    description_checked = True
                    invalid(answer, dict(error='check_missing_description', issues=[dict(field='description', code='missing')], message='Draft omitted description. Provide a concise Thai description of the item/purpose from the user message.'))
                    continue
                if caps.draft_completion_helper and not sandbox:
                    from .assistant_draft_completion import complete_draft
                    patch = complete_draft(db, room, job, p, client, url, headers, extensions, value, deadline)
                    if patch:
                        proposed = json.dumps({**json.loads(answer.draft), **patch})
                        if not validate_draft(db, room, answer.tool_name, proposed):
                            answer.draft = proposed
                if value.intent == 'chat':
                    if claims_review(value.reply or ''):
                        return AssistantReply(UNPREPARED)
                    return checked(AssistantReply(value.reply or 'อยากให้ช่วยดูเรื่องไหนคะ?'))
            record(job, 'tool', tool=answer.tool_name, status='ok')
            return answer

        # Unknown tool fallback
        invalid(answer, dict(error='unknown_tool', message='Use only registered tools from the catalog.'))
        if repairs >= 2:
            return finish()
    return finish()
