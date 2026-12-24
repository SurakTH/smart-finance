"""Telegram uses the web assistant boundary with Inline Keyboards; only reviewed user commands post money."""
import asyncio
import re
from uuid import uuid4, uuid5, NAMESPACE_URL
from sqlalchemy import select
from .db import SessionLocal
from .models import Conversation, Message, Job, TelegramDelivery, TelegramLink, Membership, Workspace, ChatAction, now, message_time

# Pending jobs stay silent; the durable outbox sends the actual AI reply.
ACK = ''


def submit(db, telegram_id, message_id, text, data=None):
    from .bot import linked
    from .main import enqueue, store_image
    from .chat_actions import handle, begin_request, bind_review
    from .chat_privacy import expired, erase
    from .assistant_contract import recovery_request
    from .chat_dialogue import available
    link = linked(db, telegram_id)
    if not link:
        return 'กรุณาเชื่อมต่อจากเว็บก่อน'
    prefix = f'telegram:{telegram_id}:{link.user_id}:{link.workspace_id}:'
    cid = link.conversation_id or str(uuid5(NAMESPACE_URL, prefix + 'room'))
    input_id = str(uuid5(NAMESPACE_URL, prefix + str(message_id) + ':input'))
    reply_id = str(uuid5(NAMESPACE_URL, prefix + str(message_id) + ':reply'))
    previous = db.get(Message, reply_id)
    if previous:
        room = db.get(Conversation, cid)
        if room and room.workspace_id == link.workspace_id and room.user_id == link.user_id and previous.conversation_id == room.id and previous.workspace_id == room.workspace_id and previous.role == 'assistant' and not expired(db, room):
            queue_message(db, link, room, previous)
            return previous.content
        return ACK
    c = db.get(Conversation, cid)
    if c and (c.workspace_id != link.workspace_id or c.user_id != link.user_id):
        c = None
    if c and expired(db, c):
        erase(db, c)
        c = None
    if not c:
        if link.conversation_id:
            cid = str(uuid4())
        c = Conversation(id=cid, workspace_id=link.workspace_id, user_id=link.user_id, title='Telegram · ผู้ช่วย AI', privacy='private')
        db.add(c)
        db.flush()
    link.conversation_id = c.id
    if len(text) > 4000:
        return queue_body(db, link, c, reply_id, 'ข้อความยาวเกิน 4,000 ตัวอักษร กรุณาแบ่งส่งนะคะ')
    if not data and re.fullmatch(r'/(?:new|reset)(?:@[A-Za-z0-9_]+)?', text.strip(), re.I):
        return reset(db, link, c, message_id, input_id, reply_id, text)
    if db.get(Message, input_id):
        return ACK
    c.updated_at = now()
    image = store_image(db, link.workspace_id, data)[0] if data else None
    db.add(Message(id=input_id, workspace_id=c.workspace_id, conversation_id=c.id, role='user', content=text, attachment_id=image.id if image else None, created_at=message_time(db, c.workspace_id, c.id)))
    db.flush()
    # Confirm delivery gate: never confirm a review whose outbox delivery hasn't completed.
    if not image and re.fullmatch(r'ยืนยัน(?:\s+[a-fA-F0-9]{8})?', text.strip()):
        review_id = (c.capture_context or {}).get('review_message_id')
        waiting = db.scalar(
            select(TelegramDelivery.id).where(
                TelegramDelivery.conversation_id == c.id,
                TelegramDelivery.workspace_id == c.workspace_id,
                TelegramDelivery.user_id == link.user_id,
                TelegramDelivery.reply_message_id == review_id,
                TelegramDelivery.status != 'sent',
            ).limit(1)
        ) if review_id else None
        if waiting:
            return queue_body(db, link, c, reply_id, 'ยังส่งข้อความทวนล่าสุดให้ไม่ครบค่ะ ยังไม่บันทึก รอข้อความทวนก่อน แล้วพิมพ์ ยืนยัน อีกครั้งนะคะ')
    recovery = None if image else recovery_request(db, c, link.user_id, text)
    if recovery and not available(db, c):
        recovery = None
    reply = None if (image or recovery) else handle(db, c, link.user_id, text, allow_model_dialogue=True)
    if reply is not None:
        message = Message(id=reply_id, workspace_id=c.workspace_id, conversation_id=c.id, role='assistant', content=reply, created_at=message_time(db, c.workspace_id, c.id))
        db.add(message)
        db.flush()
        bind_review(db, c, link.user_id, message)
        queue_message(db, link, c, message)
        return reply
    begin_request(db, c, link.user_id)
    job = enqueue(
        db, c.workspace_id, link.user_id, 'chat',
        {
            'conversation_id': c.id,
            'text': recovery.content if recovery else text,
            'routing': 'workspace',
            'user_message_id': input_id,
            **({'attachment_id': image.id} if image else {}),
            **({'repair_review': True, 'source_user_message_id': recovery.id} if recovery else {}),
        },
    )
    db.add(TelegramDelivery(id=job.id, job_id=job.id, workspace_id=c.workspace_id, conversation_id=c.id, user_id=link.user_id, telegram_id=str(telegram_id)))
    db.flush()
    return ACK


def resolve_callback(db, telegram_id, callback_id, data):
    """Resolve an inline button callback_data into a safe submit() call."""
    from .bot import linked
    from .chat_dialogue import clarification_choices
    link = linked(db, telegram_id)
    if not link:
        return 'กรุณาเชื่อมต่อจากเว็บก่อน'
    if re.fullmatch(r'cb:(confirm|cancel):([0-9a-fA-F]{8})', data or ''):
        m = re.fullmatch(r'cb:(confirm|cancel):([0-9a-fA-F]{8})', data)
        cmd = ('ยืนยัน ' if m[1] == 'confirm' else 'ยกเลิก ') + m[2].upper()
        return submit(db, telegram_id, f'cb:{callback_id}', cmd)
    m_pick = re.fullmatch(r'cb:pick:(\d+)', data or '')
    if m_pick and link.conversation_id:
        room = db.get(Conversation, link.conversation_id)
        if room and room.workspace_id == link.workspace_id and room.user_id == link.user_id:
            followup = (room.capture_context or {}).get('ai_followup') or {}
            if followup.get('expires', 0) > now() and followup.get('draft'):
                field = followup.get('field', '')
                target = followup['draft']
                if field.startswith('transactions.'):
                    parts = field.split('.')
                    if len(parts) == 3 and parts[1].isdigit() and int(parts[1]) < len(target.get('transactions') or []):
                        target = target['transactions'][int(parts[1])]
                        field = parts[2]
                opts = clarification_choices(db, room, target, field)
                idx = int(m_pick[1])
                if 0 <= idx < len(opts):
                    return submit(db, telegram_id, f'cb:{callback_id}', opts[idx].name)
        return 'ตัวเลือกนี้หมดอายุหรือเปลี่ยนไปแล้วค่ะ'
    return ''


def reset(db, link, old, message_id, input_id, reply_id, text):
    """Called under workspace lock: retire drafts/jobs, preserve history and ledger."""
    from .models import ChatGeneration
    old.capture_context = {'telegram_reset': str(message_id)}
    for action in db.scalars(select(ChatAction).where(ChatAction.workspace_id == old.workspace_id, ChatAction.conversation_id == old.id, ChatAction.user_id == link.user_id, ChatAction.status == 'pending')):
        action.status = 'cancelled'
    for job in db.scalars(select(Job).where(Job.workspace_id == old.workspace_id, Job.user_id == link.user_id, Job.status == 'pending', Job.payload['conversation_id'].as_string() == old.id)):
        control = db.get(ChatGeneration, job.id)
        if control:
            control.stop_requested = True
        job.status = 'cancelled'
    for delivery in db.scalars(select(TelegramDelivery).where(TelegramDelivery.workspace_id == old.workspace_id, TelegramDelivery.conversation_id == old.id, TelegramDelivery.user_id == link.user_id, TelegramDelivery.status == 'pending')):
        delivery.status = 'cancelled'
    db.add(Message(id=input_id, workspace_id=old.workspace_id, conversation_id=old.id, role='user', content=text, created_at=message_time(db, old.workspace_id, old.id)))
    room = Conversation(workspace_id=old.workspace_id, user_id=link.user_id, title='Telegram · ผู้ช่วย AI', privacy='private')
    db.add(room)
    db.flush()
    link.conversation_id = room.id
    reply = 'เริ่มบทสนทนาใหม่แล้วค่ะ เก็บประวัติเดิมไว้บนเว็บ ยกเลิกร่างและคำตอบที่ค้างในห้องเก่าแล้ว รายการเงินที่บันทึกไว้ยังอยู่ครบ คุยเรื่องใหม่ได้เลยค่ะ'
    message = Message(id=reply_id, workspace_id=room.workspace_id, conversation_id=room.id, role='assistant', content=reply, created_at=message_time(db, room.workspace_id, room.id))
    db.add(message)
    db.flush()
    queue_message(db, link, room, message)
    return reply


def queue_message(db, link, room, message):
    if not db.get(TelegramDelivery, message.id):
        db.add(TelegramDelivery(id=message.id, workspace_id=room.workspace_id, conversation_id=room.id, user_id=link.user_id, telegram_id=link.telegram_id, reply_message_id=message.id))


def queue_body(db, link, room, identifier, text):
    if not db.get(TelegramDelivery, identifier):
        db.add(TelegramDelivery(id=identifier, workspace_id=room.workspace_id, conversation_id=room.id, user_id=link.user_id, telegram_id=link.telegram_id, body=text))
    return text


def _buttons_for_reply(db, room, row):
    """Build inline keyboard rows for the final chunk of a pending review or clarification."""
    from .chat_dialogue import clarification_choices
    ctx = room.capture_context or {}
    if row.reply_message_id and ctx.get('review_message_id') == row.reply_message_id and ctx.get('review_action_id'):
        action = db.scalar(
            select(ChatAction).where(
                ChatAction.id == ctx['review_action_id'],
                ChatAction.workspace_id == room.workspace_id,
                ChatAction.conversation_id == room.id,
                ChatAction.user_id == room.user_id,
                ChatAction.status == 'pending',
                ChatAction.expires > now(),
            )
        )
        if action:
            return [[
                {'text': '✅ ยืนยันบันทึก', 'callback_data': f'cb:confirm:{action.code}'},
                {'text': '❌ ยกเลิก', 'callback_data': f'cb:cancel:{action.code}'},
            ]]
    followup = ctx.get('ai_followup') or {}
    if row.reply_message_id and followup.get('expires', 0) > now() and followup.get('draft'):
        latest_id = db.scalar(select(Message.id).where(Message.workspace_id == room.workspace_id, Message.conversation_id == room.id, Message.role == 'assistant').order_by(Message.created_at.desc(), Message.id.desc()).limit(1))
        if latest_id == row.reply_message_id:
            field = followup.get('field', '')
            target = followup['draft']
            if field.startswith('transactions.'):
                parts = field.split('.')
                if len(parts) == 3 and parts[1].isdigit() and int(parts[1]) < len(target.get('transactions') or []):
                    target = target['transactions'][int(parts[1])]
                    field = parts[2]
            opts = clarification_choices(db, room, target, field)
            if opts:
                buttons = [{'text': a.name[:32], 'callback_data': f'cb:pick:{i}'} for i, a in enumerate(opts[:6])]
                return [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
    return None


def claim():
    """Lease only committed terminal results. Recheck recipient permissions each part."""
    from .ai_errors import message as error_message
    from .chat_privacy import expired
    with SessionLocal.begin() as db:
        rows = db.scalars(
            select(TelegramDelivery)
            .outerjoin(Job, Job.id == TelegramDelivery.job_id)
            .where(
                TelegramDelivery.status == 'pending',
                TelegramDelivery.next_attempt <= now(),
                ((TelegramDelivery.job_id.is_(None)) | Job.status.in_(['done', 'failed', 'cancelled'])),
            )
            .order_by(TelegramDelivery.created_at, TelegramDelivery.id)
            .with_for_update(skip_locked=True, of=TelegramDelivery)
            .limit(20)
        ).all()
        for row in rows:
            job = db.get(Job, row.job_id) if row.job_id else None
            room = db.get(Conversation, row.conversation_id)
            link = db.get(TelegramLink, row.telegram_id)
            ws = db.get(Workspace, row.workspace_id)
            if not (
                ws and ws.archived_at is None and room and room.workspace_id == row.workspace_id
                and room.user_id == row.user_id and not expired(db, room)
                and (not row.job_id or (job and job.workspace_id == row.workspace_id and job.user_id == row.user_id))
                and link and link.workspace_id == row.workspace_id and link.user_id == row.user_id
                and (not link.conversation_id or link.conversation_id == room.id)
                and db.get(Membership, (row.user_id, row.workspace_id))
            ):
                row.status = 'cancelled'
                continue
            if not job and row.body is not None:
                body = row.body
            elif not job or job.status == 'done':
                reply = db.get(Message, row.reply_message_id) if row.reply_message_id else None
                if not (reply and reply.role == 'assistant' and reply.workspace_id == row.workspace_id and reply.conversation_id == row.conversation_id):
                    row.status = 'cancelled'
                    continue
                body = reply.content
            elif job.status == 'failed':
                body = error_message(job.error)
            else:
                body = 'คำขอก่อนหน้าหยุดแล้วค่ะ คุณส่งรายละเอียดล่าสุดมาได้เลย ยังไม่ได้บันทึกจากคำขอที่หยุดนี้ค่ะ'
            parts = [body[i:i + 3500] for i in range(0, len(body), 3500)] or ['ยังไม่มีคำตอบค่ะ ลองส่งใหม่อีกครั้งนะคะ']
            if row.part >= len(parts):
                row.status = 'sent'
                continue
            buttons = _buttons_for_reply(db, room, row) if row.part == len(parts) - 1 else None
            row.attempts += 1
            row.next_attempt = now() + 120
            return row.id, int(row.telegram_id), row.part, parts[row.part], len(parts), buttons
    return None


def completed(jid, part, total, failure=False, permanent=False, delay=10):
    with SessionLocal.begin() as db:
        row = db.scalar(select(TelegramDelivery).where(TelegramDelivery.id == jid).with_for_update())
        if not row or row.status != 'pending' or row.part != part:
            return
        if failure:
            row.status = 'failed' if permanent or row.attempts >= 5 else 'pending'
            row.next_attempt = now() + max(1, int(delay))
        else:
            row.part += 1
            row.attempts = 0
            row.next_attempt = now()
            if row.part >= total:
                row.status = 'sent'


async def deliver_once(bot):
    from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter
    from aiogram.types import LinkPreviewOptions, InlineKeyboardMarkup, InlineKeyboardButton
    item = await asyncio.to_thread(claim)
    if not item:
        return False
    if len(item) == 6:
        jid, tid, part, body, total, buttons = item
    else:
        jid, tid, part, body, total = item
        buttons = None
    markup = (
        InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=b['text'], callback_data=b['callback_data']) for b in row] for row in buttons])
        if buttons
        else None
    )
    try:
        kwargs = dict(parse_mode=None, request_timeout=60, link_preview_options=LinkPreviewOptions(is_disabled=True))
        if markup is not None:
            kwargs['reply_markup'] = markup
        await bot.send_message(tid, body, **kwargs)
    except TelegramForbiddenError:
        await asyncio.to_thread(completed, jid, part, total, True, True)
    except TelegramRetryAfter as exc:
        await asyncio.to_thread(completed, jid, part, total, True, False, exc.retry_after)
    except Exception:
        await asyncio.to_thread(completed, jid, part, total, True)
    else:
        await asyncio.to_thread(completed, jid, part, total)
    return True


async def delivery_loop(bot):
    while True:
        try:
            worked = await deliver_once(bot)
            await asyncio.sleep(0.1 if worked else 1)
        except Exception:
            await asyncio.sleep(2)
