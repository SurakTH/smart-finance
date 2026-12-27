import asyncio
import io
import json
import os
import logging
import time
from aiogram import Bot, Dispatcher, F
from aiogram.enums import ChatAction
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import CommandStart, Command
from aiogram.types import (
    BotCommand,
    CallbackQuery,
    LinkPreviewOptions,
    MenuButtonCommands,
    Message as TGMessage,
)
from sqlalchemy import select, delete
from .db import SessionLocal
from .models import LinkCode, TelegramLink, Membership, Workspace, now
from .security import digest

dp = Dispatcher()
_ALLOWED_DOC_MIMES = frozenset({'image/jpeg', 'image/png', 'image/webp'})
_MAX_IMAGE_BYTES = 8 * 1024 * 1024
_STAGE_LABELS = {
    'thinking': '⏳ กำลังคิดและวิเคราะห์…',
    'reading_receipt': '🧾 กำลังอ่านสลิป…',
    'lookup': '🔎 กำลังค้นข้อมูลบัญชี…',
    'checking_draft': '📋 กำลังตรวจความถูกต้องของร่าง…',
    'repairing': '🔄 กำลังตรวจคำถามและเงื่อนไขอีกครั้ง…',
    'summarizing': '✍️ กำลังสรุปคำตอบ…',
}


class _BoundedBytesIO(io.BytesIO):
    """Enforce hard memory cap during bot.download() even when Telegram file_size is None."""
    def __init__(self, limit: int):
        super().__init__()
        self._limit = limit

    def write(self, b):
        if self.tell() + len(b) > self._limit:
            raise ValueError('image_too_large')
        return super().write(b)


class _RedactBotTokenFilter(logging.Filter):
    def __init__(self, token: str):
        super().__init__()
        self._token = token

    def filter(self, record: logging.LogRecord) -> bool:
        if self._token:
            record.msg = str(record.msg).replace(self._token, '<REDACTED>')
            if record.args:
                record.args = tuple(
                    str(a).replace(self._token, '<REDACTED>') if isinstance(a, str) else a
                    for a in (record.args if isinstance(record.args, tuple) else (record.args,))
                )
        return True


logger = logging.getLogger('smart_finance.bot')


def linked(db, telegram_id):
    link = db.get(TelegramLink, str(telegram_id))
    if not link:
        return None
    ws = db.scalar(select(Workspace).where(Workspace.id == link.workspace_id).with_for_update())
    if not ws or ws.archived_at is not None:
        return None
    link = db.scalar(select(TelegramLink).where(TelegramLink.telegram_id == str(telegram_id)).execution_options(populate_existing=True))
    return link if link and db.get(Membership, (link.user_id, link.workspace_id)) else None


def linked_readonly(db, telegram_id):
    """Authorize read-only slash commands without taking Workspace FOR UPDATE."""
    link = db.get(TelegramLink, str(telegram_id))
    if not link:
        return None
    ws = db.get(Workspace, link.workspace_id)
    if not ws or ws.archived_at is not None:
        return None
    return link if db.get(Membership, (link.user_id, link.workspace_id)) else None


async def _send_html(message: TGMessage, html_text: str, buttons=None):
    from .telegram_chat import build_inline_markup
    from .telegram_format import strip_html_tags
    markup = build_inline_markup(buttons)
    kwargs = dict(parse_mode='HTML', link_preview_options=LinkPreviewOptions(is_disabled=True))
    if markup is not None:
        kwargs['reply_markup'] = markup
    try:
        return await message.answer(html_text, **kwargs)
    except TelegramBadRequest:
        plain = strip_html_tags(html_text)[:4096]
        return await message.answer(plain, parse_mode=None, reply_markup=markup)
    except TypeError:
        return await message.answer(strip_html_tags(html_text)[:4096])


async def _edit_html(message: TGMessage, html_text: str, buttons=None):
    from .telegram_chat import build_inline_markup
    from .telegram_format import strip_html_tags
    markup = build_inline_markup(buttons)
    try:
        await message.edit_text(
            html_text,
            parse_mode='HTML',
            reply_markup=markup,
            link_preview_options=LinkPreviewOptions(is_disabled=True),
        )
    except TelegramBadRequest as exc:
        if 'message is not modified' in str(exc).lower():
            return
        try:
            await message.edit_text(strip_html_tags(html_text)[:4096], parse_mode=None, reply_markup=markup)
        except Exception:
            pass


async def _reply_view(message: TGMessage, renderer):
    if message.chat.type != 'private':
        return
    def _load():
        with SessionLocal() as db:
            link = linked_readonly(db, message.from_user.id)
            if not link:
                return None
            return renderer(db, link)
    result = await asyncio.to_thread(_load)
    if result is None:
        await message.answer('กรุณาเชื่อมต่อจากเว็บก่อนค่ะ (สร้างรหัสใน Settings แล้วส่ง /start รหัส)')
        return
    await _send_html(message, result[0], result[1])


@dp.message(CommandStart())
async def start(message: TGMessage):
    if message.chat.type != 'private':
        return
    parts = (message.text or '').split(maxsplit=1)
    if len(parts) != 2:
        from .telegram_commands import render_menu
        def _menu_run():
            with SessionLocal() as db:
                link = linked_readonly(db, message.from_user.id)
                return render_menu(db, link) if link else None
        menu_data = await asyncio.to_thread(_menu_run)
        if menu_data:
            await _send_html(message, menu_data[0], menu_data[1])
            return
        await message.answer('สร้างรหัสเชื่อมต่อจาก Settings บนเว็บ แล้วส่ง /start รหัส')
        return
    def _link_run():
        with SessionLocal.begin() as db:
            code = db.scalar(select(LinkCode).where(LinkCode.code_hash == digest(parts[1])))
            if code:
                db.scalar(select(Workspace).where(Workspace.id == code.workspace_id).with_for_update())
                code = db.scalar(select(LinkCode).where(LinkCode.code_hash == digest(parts[1])).with_for_update().execution_options(populate_existing=True))
            if not code or not db.get(Workspace, code.workspace_id) or db.get(Workspace, code.workspace_id).archived_at is not None or code.expires <= now() or not db.get(Membership, (code.user_id, code.workspace_id)):
                return False, None, None
            from .telegram_commands import render_menu
            db.execute(delete(TelegramLink).where(TelegramLink.telegram_id == str(message.from_user.id)))
            new_link = TelegramLink(telegram_id=str(message.from_user.id), workspace_id=code.workspace_id, user_id=code.user_id)
            db.add(new_link)
            db.delete(code)
            db.flush()
            menu_html, menu_buttons = render_menu(db, new_link)
            return True, menu_html, menu_buttons
    success, menu_html, menu_buttons = await asyncio.to_thread(_link_run)
    if not success:
        await message.answer('รหัสไม่ถูกต้องหรือหมดอายุ')
        return
    welcome = (
        '<b>เชื่อมต่อ Smart Finance เรียบร้อยแล้วค่ะ</b>\n'
        'คุยกับฉันได้เลย ส่งรูปสลิปได้ทั้งแบบรูปภาพและไฟล์ หรือพิมพ์ <code>/</code> เพื่อดูเมนูลัด '
        'ข้อความและรูปช่องทางนี้ผ่าน Telegram และทุกรายการเงินจะต้องยืนยันก่อนบันทึกเสมอ\n\n'
        + (menu_html or '')
    )
    await _send_html(message, welcome, menu_buttons)


@dp.message(Command('menu'))
async def cmd_menu(message: TGMessage):
    from .telegram_commands import render_menu
    await _reply_view(message, render_menu)


@dp.message(Command('balance'))
async def cmd_balance(message: TGMessage):
    from .telegram_commands import render_balance
    await _reply_view(message, render_balance)


@dp.message(Command('summary'))
async def cmd_summary(message: TGMessage):
    from .telegram_commands import render_summary
    parts = (message.text or '').split(maxsplit=1)
    scope = 'month' if len(parts) > 1 and parts[1].strip().lower() in ('month', 'm', 'เดือน', 'เดือนนี้') else 'today'
    await _reply_view(message, lambda db, link: render_summary(db, link, scope=scope))


@dp.message(Command('budget'))
async def cmd_budget(message: TGMessage):
    from .telegram_commands import render_budget
    await _reply_view(message, render_budget)


@dp.message(Command('recent'))
async def cmd_recent(message: TGMessage):
    from .telegram_commands import render_recent
    await _reply_view(message, lambda db, link: render_recent(db, link, page=1))


@dp.message(Command('inbox'))
async def cmd_inbox(message: TGMessage):
    from .telegram_commands import render_inbox
    await _reply_view(message, lambda db, link: render_inbox(db, link, index=0))


@dp.message(Command('workspace'))
async def cmd_workspace(message: TGMessage):
    from .telegram_commands import render_workspace_picker
    await _reply_view(message, render_workspace_picker)


@dp.message(Command('help'))
async def cmd_help(message: TGMessage):
    from .telegram_commands import render_help
    await _reply_view(message, render_help)


@dp.message(Command('stop'))
async def cmd_stop(message: TGMessage):
    if message.chat.type != 'private':
        return
    from .telegram_commands import stop_active_job
    from .chat_stop import signal_stop
    from .worker import notify
    def _run():
        with SessionLocal.begin() as db:
            link = linked_readonly(db, message.from_user.id)
            if not link:
                return None, None
            stopped, msg, meta = stop_active_job(db, link, defer_signal=True)
            return msg, meta if stopped else None
    msg, signal_meta = await asyncio.to_thread(_run)
    if signal_meta:
        signal_stop(signal_meta[2])
        notify(signal_meta, 'stopping')
    if msg is None:
        await message.answer('กรุณาเชื่อมต่อจากเว็บก่อนค่ะ')
        return
    await message.answer(msg)


@dp.message(Command('unlink'))
async def unlink(message: TGMessage):
    if message.chat.type != 'private':
        return
    def _unlink_run():
        with SessionLocal.begin() as db:
            db.execute(delete(TelegramLink).where(TelegramLink.telegram_id == str(message.from_user.id)))
    await asyncio.to_thread(_unlink_run)
    await message.answer('ยกเลิกการเชื่อมต่อแล้ว')


def text_capture(db, telegram_id, message_id, text):
    from .telegram_chat import submit
    return submit(db, telegram_id, message_id, text)


@dp.message(Command('new', 'reset'))
async def new_chat(message: TGMessage, bot: Bot):
    await capture(message, bot)


async def _handle_nav_callback(callback: CallbackQuery, data: str):
    from .telegram_commands import (
        act_inbox,
        render_balance,
        render_budget,
        render_help,
        render_inbox,
        render_menu,
        render_recent,
        render_summary,
        render_workspace_picker,
        stop_active_job,
        switch_workspace,
    )
    def _run_db():
        # cb:ws: switches TelegramLink without mutating the old workspace; avoid AB-BA Workspace FOR UPDATE deadlocks.
        is_write = data == 'cb:nav:new' or data.startswith('cb:inbox:')
        with SessionLocal.begin() as db:
            link = linked(db, callback.from_user.id) if is_write else linked_readonly(db, callback.from_user.id)
            if not link:
                return ('unlinked', '', '', None, None)
            toast = ''
            if data == 'cb:nav:menu':
                html_text, buttons = render_menu(db, link)
            elif data == 'cb:nav:balance':
                html_text, buttons = render_balance(db, link)
            elif data == 'cb:nav:summary:month':
                html_text, buttons = render_summary(db, link, scope='month')
            elif data == 'cb:nav:summary:today':
                html_text, buttons = render_summary(db, link, scope='today')
            elif data == 'cb:nav:budget':
                html_text, buttons = render_budget(db, link)
            elif data.startswith('cb:nav:recent:'):
                raw_page = data.rsplit(':', 1)[-1]
                html_text, buttons = render_recent(db, link, page=int(raw_page) if raw_page.isdigit() else 1)
            elif data.startswith('cb:nav:inbox:'):
                raw_idx = data.rsplit(':', 1)[-1]
                html_text, buttons = render_inbox(db, link, index=int(raw_idx) if raw_idx.isdigit() else 0)
            elif data == 'cb:nav:workspace':
                html_text, buttons = render_workspace_picker(db, link)
            elif data == 'cb:nav:help':
                html_text, buttons = render_help(db, link)
            elif data == 'cb:nav:new':
                from .telegram_chat import reset_room_silent
                toast = 'เริ่มบทสนทนาใหม่แล้วค่ะ'
                reset_room_silent(db, link)
                html_text, buttons = render_menu(db, link)
            elif data.startswith('cb:ws:'):
                target_wid = data[len('cb:ws:'):]
                toast, html_text, buttons = switch_workspace(db, link, target_wid)
            elif data.startswith('cb:inbox:'):
                parts = data.split(':', 3)
                if len(parts) != 4:
                    return ('noop', '', '', None, None)
                toast, html_text, buttons = act_inbox(db, link, parts[2], parts[3])
            elif data.startswith('cb:stop:'):
                target_job = data[len('cb:stop:'):].strip() or None
                stopped, toast, meta = stop_active_job(db, link, job_id=target_job, defer_signal=True)
                return ('stop', toast, str(stopped), None, meta if stopped else None)
            else:
                return ('noop', '', '', None, None)
            return ('render', toast, html_text, buttons, None)

    outcome, toast, payload_text, buttons, signal_meta = await asyncio.to_thread(_run_db)
    if signal_meta:
        from .chat_stop import signal_stop
        from .worker import notify
        signal_stop(signal_meta[2])
        notify(signal_meta, 'stopping')
    if outcome == 'unlinked':
        await callback.answer('กรุณาเชื่อมต่อจากเว็บก่อนค่ะ', show_alert=True)
        return
    if outcome == 'noop':
        await callback.answer()
        return
    if outcome == 'stop':
        await callback.answer(toast[:180] if toast else None)
        if payload_text == 'True':
            try:
                await callback.message.edit_text('⏹ กำลังหยุดคำตอบ...')
            except Exception:
                pass
        return
    await _edit_html(callback.message, payload_text, buttons)
    await callback.answer(toast[:180] if toast else None)


@dp.callback_query(F.data.startswith('cb:'))
async def inline_action(callback: CallbackQuery):
    if not callback.message or callback.message.chat.type != 'private':
        await callback.answer()
        return
    data = callback.data or ''
    if data.startswith(('cb:nav:', 'cb:ws:', 'cb:inbox:', 'cb:stop:')):
        await _handle_nav_callback(callback, data)
        return
    from .telegram_chat import resolve_callback
    def _run():
        with SessionLocal.begin() as db:
            return resolve_callback(db, callback.from_user.id, callback.id, data)
    result = await asyncio.to_thread(_run)
    # Only strip inline buttons if the callback actually resolved/consumed the action
    # (keep confirm buttons intact on transient "still delivering" rejections).
    transient_reject = isinstance(result, str) and (
        'ยังส่งข้อความทวนล่าสุดให้ไม่ครบ' in result or 'กรุณาเชื่อมต่อจากเว็บก่อน' in result
    )
    if not transient_reject:
        try:
            await callback.message.edit_reply_markup(reply_markup=None)
        except Exception:
            pass
    await callback.answer(result[:180] if result and len(result) < 180 else 'ดำเนินการแล้วค่ะ')


async def _finalize_stream_delivery(bot, tid: int, placeholder_mid: int, job_id: str, state: dict | None = None) -> bool:
    """Replace placeholder bubble with committed DB reply and mark outbox progress incrementally."""
    from aiogram.exceptions import TelegramRetryAfter
    from .telegram_chat import advance_stream_part, build_inline_markup, claim_for_job, release_stream_claim
    from .telegram_format import render_html_chunk
    item = await asyncio.to_thread(claim_for_job, job_id)
    if not item:
        return False
    delivery_id, target_tid, parts, buttons = item
    if target_tid != tid or not parts:
        await asyncio.to_thread(release_stream_claim, delivery_id, 2)
        return False
    markup = build_inline_markup(buttons)
    delivered_parts = 0
    try:
        first_is_last = len(parts) == 1
        first_html = render_html_chunk(parts[0], strip_alt_code=first_is_last and bool(buttons))
        edit_kwargs = dict(
            chat_id=tid,
            message_id=placeholder_mid,
            parse_mode='HTML',
            link_preview_options=LinkPreviewOptions(is_disabled=True),
            reply_markup=markup if first_is_last else None,
        )
        try:
            await bot.edit_message_text(first_html, **edit_kwargs)
        except TelegramBadRequest as exc:
            if 'message is not modified' not in str(exc).lower():
                await bot.edit_message_text(parts[0], **{**edit_kwargs, 'parse_mode': None})
        delivered_parts = 1
        if state is not None:
            state['kept_placeholder'] = True
        await asyncio.to_thread(advance_stream_part, delivery_id, delivered_parts, len(parts))
        for idx in range(1, len(parts)):
            is_last = idx == len(parts) - 1
            chunk_html = render_html_chunk(parts[idx], strip_alt_code=is_last and bool(buttons))
            send_kwargs = dict(
                parse_mode='HTML',
                request_timeout=60,
                link_preview_options=LinkPreviewOptions(is_disabled=True),
                reply_markup=markup if is_last else None,
            )
            try:
                await bot.send_message(tid, chunk_html, **send_kwargs)
            except TelegramBadRequest:
                await bot.send_message(tid, parts[idx], **{**send_kwargs, 'parse_mode': None})
            delivered_parts = idx + 1
            await asyncio.to_thread(advance_stream_part, delivery_id, delivered_parts, len(parts))
    except TelegramRetryAfter as exc:
        if delivered_parts == 0:
            await asyncio.to_thread(release_stream_claim, delivery_id, max(2, int(getattr(exc, 'retry_after', 2))))
        return False
    except Exception:
        if delivered_parts == 0:
            # Lower next_attempt so delivery_loop retries promptly instead of a 120s blackout.
            await asyncio.to_thread(release_stream_claim, delivery_id, 2)
        return False
    return True


async def _watch_job_stream(bot, tid: int, placeholder_mid: int, meta: dict):
    """Stream live typing/progress/deltas from Redis into placeholder bubble."""
    from redis.asyncio import Redis as AsyncRedis
    from .chat_stream import channel as stream_channel
    from .config import REDIS_URL
    from .telegram_chat import ACTIVE_STREAM_JOBS, build_inline_markup
    from .telegram_format import escape_html, render_html_chunk, strip_thought_blocks

    job_id = meta['job_id']
    wid = meta['workspace_id']
    cid = meta['conversation_id']
    stop_markup = build_inline_markup([[{'text': '⏹ หยุด', 'callback_data': f'cb:stop:{job_id}'}]])

    ACTIVE_STREAM_JOBS.add(job_id)
    delivered = False
    stopping = False
    delivery_state: dict = {'kept_placeholder': False}
    shared_client = dp.get('redis_client')
    owns_client = shared_client is None
    client = shared_client
    sub = None
    draft_text = ''
    status_label = _STAGE_LABELS['reading_receipt'] if meta.get('has_image') else _STAGE_LABELS['thinking']
    last_edit = 0.0
    last_typing = time.monotonic()
    last_rendered = status_label
    deadline = time.monotonic() + 600

    async def maybe_edit(force=False):
        nonlocal last_edit, last_rendered
        if stopping:
            return
        now_m = time.monotonic()
        if not force and now_m - last_edit < 1.2:
            return
        visible = strip_thought_blocks(draft_text).strip()
        if visible:
            preview = visible[:3400]
            content = render_html_chunk(preview, max_html=4040) + '\n\n<i>▌ กำลังพิมพ์...</i>'
        else:
            content = f'<i>{escape_html(status_label)}</i>'
        if content == last_rendered:
            return
        try:
            await bot.edit_message_text(
                content,
                chat_id=tid,
                message_id=placeholder_mid,
                parse_mode='HTML',
                reply_markup=stop_markup,
                link_preview_options=LinkPreviewOptions(is_disabled=True),
            )
            last_edit = now_m
            last_rendered = content
        except Exception:
            pass

    try:
        try:
            if client is None:
                client = AsyncRedis.from_url(REDIS_URL, socket_connect_timeout=2, socket_timeout=2)
            sub = client.pubsub()
            await sub.subscribe(stream_channel(wid, cid))
        except Exception:
            sub = None

        while time.monotonic() < deadline:
            if not stopping and time.monotonic() - last_typing >= 4.5:
                try:
                    await bot.send_chat_action(tid, ChatAction.TYPING)
                except Exception:
                    pass
                last_typing = time.monotonic()

            if sub is not None:
                try:
                    item = await sub.get_message(ignore_subscribe_messages=True, timeout=1.0)
                except Exception:
                    item = None
                if item and item.get('type') == 'message':
                    try:
                        payload = json.loads(item['data'])
                    except Exception:
                        payload = {}
                    if payload.get('job_id') == job_id:
                        kind = payload.get('kind')
                        if kind == 'stopping':
                            stopping = True
                            try:
                                await bot.edit_message_text(
                                    '⏹ กำลังหยุดคำตอบ...',
                                    chat_id=tid,
                                    message_id=placeholder_mid,
                                    reply_markup=None,
                                )
                            except Exception:
                                pass
                        elif kind == 'delta' and not stopping:
                            delta = payload.get('text') or ''
                            if payload.get('snapshot'):
                                draft_text = delta
                            else:
                                draft_text += delta
                            await maybe_edit()
                        elif kind == 'thought':
                            pass
                        elif kind == 'reset_draft' and not stopping:
                            draft_text = ''
                            await maybe_edit(force=True)
                        elif kind == 'progress' and not stopping:
                            stage = payload.get('stage') or ''
                            msg = _STAGE_LABELS.get(stage) or (payload.get('message') or '').strip()
                            if msg:
                                status_label = msg[:120]
                                if not strip_thought_blocks(draft_text).strip():
                                    await maybe_edit()
                        elif kind in ('done', 'failed', 'cancelled'):
                            if await _finalize_stream_delivery(bot, tid, placeholder_mid, job_id, delivery_state):
                                delivered = True
                            return
            else:
                await asyncio.sleep(1.5)

            # Fallback DB check catches missed Redis events or offline Redis.
            if await _finalize_stream_delivery(bot, tid, placeholder_mid, job_id, delivery_state) or delivery_state['kept_placeholder']:
                delivered = not delivery_state['kept_placeholder'] or delivered
                return
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.warning('stream_watcher_error job_id=%s error=%s', job_id, exc.__class__.__name__)
    finally:
        ACTIVE_STREAM_JOBS.discard(job_id)
        if not delivered and not delivery_state['kept_placeholder']:
            try:
                await bot.delete_message(tid, placeholder_mid)
            except Exception:
                try:
                    await bot.edit_message_reply_markup(chat_id=tid, message_id=placeholder_mid, reply_markup=None)
                except Exception:
                    pass
        if sub is not None:
            try:
                await sub.aclose()
            except Exception:
                pass
        if owns_client and client is not None:
            try:
                await client.aclose()
            except Exception:
                pass


@dp.message(F.text | F.photo | F.document)
async def capture(message: TGMessage, bot: Bot):
    if message.chat.type != 'private':
        return
    def _check_linked():
        with SessionLocal() as db:
            return linked_readonly(db, message.from_user.id) is not None
    if not await asyncio.to_thread(_check_linked):
        await message.answer('กรุณาเชื่อมต่อจากเว็บก่อนค่ะ')
        return
    data = None
    doc = getattr(message, 'document', None)
    if message.photo:
        if (message.photo[-1].file_size or 0) > _MAX_IMAGE_BYTES:
            await message.answer('รูปต้องไม่เกิน 8 MB')
            return
        buf = _BoundedBytesIO(_MAX_IMAGE_BYTES)
        try:
            await bot.download(message.photo[-1], destination=buf)
        except ValueError:
            await message.answer('รูปต้องไม่เกิน 8 MB')
            return
        data = buf.getvalue()
    elif doc is not None:
        if (getattr(doc, 'mime_type', '') or '').lower() not in _ALLOWED_DOC_MIMES:
            await message.answer('แชท Telegram รองรับเฉพาะไฟล์รูปสลิป JPG/PNG/WebP ค่ะ ส่วนไฟล์ Statement (.csv/.xlsx/.pdf) ให้นำเข้าที่หน้าเว็บเมนู Imports นะคะ')
            return
        if (getattr(doc, 'file_size', 0) or 0) > _MAX_IMAGE_BYTES:
            await message.answer('ไฟล์รูปต้องไม่เกิน 8 MB')
            return
        buf = _BoundedBytesIO(_MAX_IMAGE_BYTES)
        try:
            await bot.download(doc, destination=buf)
        except ValueError:
            await message.answer('ไฟล์รูปต้องไม่เกิน 8 MB')
            return
        data = buf.getvalue()

    from .telegram_chat import ACTIVE_STREAM_JOBS, build_inline_markup, submit_with_job
    text = (message.caption or '') if (message.photo or doc is not None) else (message.text or '')
    def _submit():
        with SessionLocal.begin() as db:
            return submit_with_job(db, message.from_user.id, message.message_id, text, data)
    reply, job_meta = await asyncio.to_thread(_submit)
    if reply == 'กรุณาเชื่อมต่อจากเว็บก่อน':
        await message.answer(reply, parse_mode=None)
        return
    if job_meta and hasattr(bot, 'send_chat_action') and hasattr(bot, 'edit_message_text'):
        # Claim active-stream ownership immediately BEFORE awaiting Telegram HTTP calls
        # so delivery_loop cannot race and duplicate fast replies.
        job_id = job_meta['job_id']
        ACTIVE_STREAM_JOBS.add(job_id)
        watcher_started = False
        try:
            try:
                action = ChatAction.UPLOAD_PHOTO if job_meta.get('has_image') else ChatAction.TYPING
                await bot.send_chat_action(message.from_user.id, action)
            except Exception:
                pass
            placeholder_text = '<i>🧾 กำลังอ่านสลิป...</i>' if job_meta.get('has_image') else '<i>⏳ กำลังคิด...</i>'
            stop_markup = build_inline_markup([[{'text': '⏹ หยุด', 'callback_data': f'cb:stop:{job_id}'}]])
            placeholder = await message.answer(placeholder_text, parse_mode='HTML', reply_markup=stop_markup)
            placeholder_mid = getattr(placeholder, 'message_id', None)
            if placeholder_mid:
                tasks = dp.get('stream_tasks')
                if tasks is None:
                    tasks = set()
                    dp['stream_tasks'] = tasks
                task = asyncio.create_task(_watch_job_stream(bot, message.from_user.id, placeholder_mid, job_meta))
                tasks.add(task)
                task.add_done_callback(tasks.discard)
                watcher_started = True
        except Exception:
            pass
        finally:
            if not watcher_started:
                ACTIVE_STREAM_JOBS.discard(job_id)


async def start_delivery(bot: Bot):
    from redis.asyncio import Redis as AsyncRedis
    from .config import REDIS_URL
    from .telegram_chat import delivery_loop
    from .telegram_commands import BOT_COMMANDS
    if hasattr(bot, 'set_my_commands'):
        try:
            await bot.set_my_commands([BotCommand(command=cmd, description=desc) for cmd, desc in BOT_COMMANDS])
        except Exception:
            pass
    if hasattr(bot, 'set_chat_menu_button'):
        try:
            await bot.set_chat_menu_button(menu_button=MenuButtonCommands())
        except Exception:
            pass
    try:
        dp['redis_client'] = AsyncRedis.from_url(REDIS_URL, socket_connect_timeout=2, socket_timeout=2, max_connections=32)
    except Exception:
        dp['redis_client'] = None
    dp['stream_tasks'] = set()
    dp['delivery_task'] = asyncio.create_task(delivery_loop(bot))


async def stop_delivery():
    tasks = list(dp.get('stream_tasks') or ())
    for task in tasks:
        task.cancel()
    for task in tasks:
        try:
            await task
        except asyncio.CancelledError:
            pass
    task = dp.get('delivery_task')
    if task:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
    redis_client = dp.get('redis_client')
    if redis_client is not None:
        try:
            await redis_client.aclose()
        except Exception:
            pass
        dp['redis_client'] = None


dp.startup.register(start_delivery)
dp.shutdown.register(stop_delivery)

if __name__ == '__main__':
    token = os.environ.get('TELEGRAM_BOT_TOKEN')
    if not token:
        raise SystemExit('Configure TELEGRAM_BOT_TOKEN before starting telegram profile')
    logging.basicConfig(level=logging.WARNING, format='%(asctime)s %(levelname)s %(name)s %(message)s')
    redact = _RedactBotTokenFilter(token)
    for handler in logging.getLogger().handlers:
        handler.addFilter(redact)
    logging.getLogger('aiogram').setLevel(logging.ERROR)
    logging.getLogger('aiohttp').setLevel(logging.ERROR)
    logging.getLogger('smart_finance.bot').setLevel(logging.INFO)
    asyncio.run(dp.start_polling(Bot(token)))
