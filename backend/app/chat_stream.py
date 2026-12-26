"""Ephemeral Pub/Sub previews. Only committed Message rows are chat history."""
import asyncio
import anyio
import json
import time
from fastapi import HTTPException
from redis.asyncio import Redis as AsyncRedis
from starlette.concurrency import run_in_threadpool
from .config import REDIS_URL
from .db import SessionLocal
from .models import Session, Membership, Conversation, Workspace, now
from .security import digest, redis

MAX_TEXT = 16000
SSE_LIFETIME_SECONDS = 300
AUTH_CACHE_TTL_SECONDS = 5.0
ALLOWED_KINDS = frozenset({'start', 'delta', 'thought', 'progress', 'reset_draft', 'done', 'failed', 'stopping', 'cancelled'})


def channel(wid, cid):
    return 'sf:chat-live:' + wid + ':' + cid


def publish(job, kind, **data):
    from .chat_stop import _redis_available, _mark_redis_down
    cid = job.payload.get('conversation_id')
    if not cid or getattr(job, '_stream_disabled', False) or not _redis_available():
        return
    try:
        redis.publish(channel(job.workspace_id, cid), json.dumps(dict(kind=kind, job_id=job.id, **data), ensure_ascii=False))
    except Exception:
        _mark_redis_down()
        job._stream_disabled = True


def authorized(token, wid, cid):
    with SessionLocal() as db:
        session = db.get(Session, digest(token))
        if not session or session.expires <= now():
            raise HTTPException(401, 'กรุณาเข้าสู่ระบบ')
        ws = db.get(Workspace, wid)
        if not ws or ws.archived_at is not None:
            raise HTTPException(404, 'ไม่พบห้องสนทนา')
        if not db.get(Membership, (session.user_id, wid)):
            raise HTTPException(404, 'ไม่พบห้องสนทนา')
        c = db.get(Conversation, cid)
        from .chat_privacy import expired
        if not c or c.workspace_id != wid or c.user_id != session.user_id or expired(db, c):
            raise HTTPException(404, 'ไม่พบห้องสนทนา หรือหมดอายุแล้ว')


def frame(data):
    return 'data: ' + json.dumps(data, ensure_ascii=False) + '\n\n'


async def events(request, token, wid, cid):
    client = AsyncRedis.from_url(REDIS_URL, socket_connect_timeout=2, socket_timeout=2)
    sub = client.pubsub()
    try:
        await sub.subscribe(channel(wid, cid))
        yield frame({'kind': 'ready'})
        deadline = time.monotonic() + SSE_LIFETIME_SECONDS
        auth_valid_until = time.monotonic() + AUTH_CACHE_TTL_SECONDS
        while time.monotonic() < deadline and not await request.is_disconnected():
            now_mono = time.monotonic()
            if now_mono >= auth_valid_until:
                try:
                    await run_in_threadpool(authorized, token, wid, cid)
                except HTTPException:
                    yield frame({'kind': 'closed'})
                    return
                auth_valid_until = time.monotonic() + AUTH_CACHE_TTL_SECONDS
            item = await sub.get_message(ignore_subscribe_messages=True, timeout=1)
            if item and item['type'] == 'message':
                raw = item['data']
                if len(raw) > 100000:
                    continue
                data = json.loads(raw)
                kind = data.get('kind')
                if kind in ALLOWED_KINDS:
                    if kind in ('done', 'failed', 'cancelled') or time.monotonic() >= auth_valid_until:
                        try:
                            await run_in_threadpool(authorized, token, wid, cid)
                        except HTTPException:
                            yield frame({'kind': 'closed'})
                            return
                        auth_valid_until = time.monotonic() + AUTH_CACHE_TTL_SECONDS
                    yield frame(data)
            else:
                yield ': heartbeat\n\n'
            await asyncio.sleep(0.01)
        if not await request.is_disconnected():
            # Clean lifetime refresh so frontend silently reconnects without an error banner.
            yield frame({'kind': 'reconnect'})
    except Exception:
        yield frame({'kind': 'unavailable'})
    finally:
        with anyio.move_on_after(3, shield=True):
            try:
                await sub.aclose()
            finally:
                await client.aclose()


def read_completion(response, job, deadline=None):
    """Bounded OpenAI-compatible SSE reader with incremental delta publishing."""
    text = ''
    size = 0
    finished = False
    fields = []
    limit_at = deadline if deadline is not None else time.monotonic() + 60
    for line in response.iter_lines():
        from .chat_stop import check
        check(job)
        if time.monotonic() > limit_at:
            raise ValueError('Stream timeout')
        size += len(line.encode('utf-8')) + 1
        if size > 256000:
            raise ValueError('Response too large')
        if line.startswith('data:'):
            fields.append(line[5:].lstrip(' '))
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
                raise ValueError('Provider stream failed')
            choices = data.get('choices', [])
            if not isinstance(choices, list):
                raise ValueError('Invalid choices')
            if not choices:
                continue
            first = choices[0]
            if not isinstance(first, dict) or not isinstance(first.get('delta', {}), dict):
                raise ValueError('Invalid delta')
            if first.get('finish_reason') is not None:
                finished = True
            delta = first.get('delta', {}).get('content')
            if delta is None:
                continue
            if not isinstance(delta, str) or len(text) + len(delta) > MAX_TEXT:
                raise ValueError('Invalid response')
            text += delta
            if delta:
                publish(job, 'delta', text=delta, snapshot=False)
    if not finished or not text:
        raise ValueError('Interrupted or empty stream')
    return text
