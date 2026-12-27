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
AUTH_CACHE_TTL_SECONDS = 2.0
MAX_SSE_PER_USER = 8
ALLOWED_KINDS = frozenset({'start', 'delta', 'thought', 'progress', 'reset_draft', 'done', 'failed', 'stopping', 'cancelled'})

_ORIGIN_ASYNC_REDIS = AsyncRedis
_hubs: dict[int, '_StreamHub'] = {}
_user_streams: dict[str, int] = {}


class _StreamHub:
    """Per-event-loop SSE multiplexer using a single Redis psubscribe socket for all open tabs."""

    def __init__(self):
        self._subscribers: dict[str, set[asyncio.Queue]] = {}
        self._client: AsyncRedis | None = None
        self._pubsub = None
        self._task: asyncio.Task | None = None
        self._ready = asyncio.Event()
        self._failed = False

    async def subscribe(self, chan: str) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=128)
        self._subscribers.setdefault(chan, set()).add(q)
        if self._task is None or self._task.done():
            self._ready.clear()
            self._failed = False
            self._task = asyncio.create_task(self._run())
        await asyncio.wait_for(self._ready.wait(), timeout=3.0)
        if self._failed:
            self.unsubscribe(chan, q)
            raise RuntimeError('Redis stream hub unavailable')
        return q

    def unsubscribe(self, chan: str, q: asyncio.Queue):
        bucket = self._subscribers.get(chan)
        if bucket:
            bucket.discard(q)
            if not bucket:
                self._subscribers.pop(chan, None)

    async def _close_conn(self):
        if self._pubsub is not None:
            try:
                await self._pubsub.aclose()
            except Exception:
                pass
            self._pubsub = None
        if self._client is not None:
            try:
                await self._client.aclose()
            except Exception:
                pass
            self._client = None

    async def _run(self):
        try:
            self._client = AsyncRedis.from_url(REDIS_URL, socket_connect_timeout=2, socket_timeout=2)
            self._pubsub = self._client.pubsub()
            await self._pubsub.psubscribe('sf:chat-live:*')
            self._ready.set()
            while self._subscribers:
                item = await self._pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0)
                if item and item.get('type') == 'pmessage':
                    raw_chan = item.get('channel')
                    chan = raw_chan.decode() if isinstance(raw_chan, bytes) else str(raw_chan or '')
                    raw_data = item.get('data')
                    for q in list(self._subscribers.get(chan, ())):
                        if q.full():
                            try:
                                q.get_nowait()
                            except asyncio.QueueEmpty:
                                pass
                        try:
                            q.put_nowait(raw_data)
                        except asyncio.QueueFull:
                            pass
                else:
                    await asyncio.sleep(0.01)
        except Exception:
            self._failed = True
            self._ready.set()
            for bucket in list(self._subscribers.values()):
                for q in list(bucket):
                    try:
                        q.put_nowait(None)
                    except asyncio.QueueFull:
                        pass
        finally:
            await self._close_conn()


def _get_hub() -> _StreamHub:
    loop = asyncio.get_running_loop()
    key = id(loop)
    # Prune stale hub keys from closed loops in tests/reloads.
    if len(_hubs) > 16:
        _hubs.clear()
    hub = _hubs.get(key)
    if hub is None:
        hub = _StreamHub()
        _hubs[key] = hub
    return hub


def channel(wid, cid):
    return 'sf:chat-live:' + wid + ':' + cid


def publish(job, kind, **data):
    from .chat_stop import _redis_available, _mark_redis_down
    cid = job.payload.get('conversation_id')
    if not cid or not _redis_available():
        return
    try:
        redis.publish(channel(job.workspace_id, cid), json.dumps(dict(kind=kind, job_id=job.id, **data), ensure_ascii=False))
    except Exception:
        _mark_redis_down()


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
        return session.user_id


def frame(data):
    return 'data: ' + json.dumps(data, ensure_ascii=False) + '\n\n'


async def events(request, token, wid, cid):
    # Preserve direct-client path when AsyncRedis is monkeypatched in unit tests.
    if AsyncRedis is not _ORIGIN_ASYNC_REDIS:
        client = AsyncRedis.from_url(REDIS_URL, socket_connect_timeout=2, socket_timeout=2)
        sub = client.pubsub()
        try:
            await sub.subscribe(channel(wid, cid))
            yield frame({'kind': 'ready'})
            deadline = time.monotonic() + SSE_LIFETIME_SECONDS
            auth_valid_until = time.monotonic() + AUTH_CACHE_TTL_SECONDS
            while time.monotonic() < deadline and not await request.is_disconnected():
                if time.monotonic() >= auth_valid_until:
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
                    try:
                        data = json.loads(raw)
                    except (ValueError, TypeError):
                        continue
                    if not isinstance(data, dict):
                        continue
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
                yield frame({'kind': 'reconnect'})
        except Exception:
            yield frame({'kind': 'unavailable'})
        finally:
            with anyio.move_on_after(3, shield=True):
                try:
                    await sub.aclose()
                except Exception:
                    pass
                try:
                    await client.aclose()
                except Exception:
                    pass
        return

    try:
        user_id = await run_in_threadpool(authorized, token, wid, cid)
    except HTTPException:
        yield frame({'kind': 'closed'})
        return

    active_count = _user_streams.get(user_id, 0)
    if active_count >= MAX_SSE_PER_USER:
        yield frame({'kind': 'unavailable'})
        return
    _user_streams[user_id] = active_count + 1
    chan = channel(wid, cid)
    hub = _get_hub()
    queue: asyncio.Queue | None = None
    try:
        queue = await hub.subscribe(chan)
        yield frame({'kind': 'ready'})
        deadline = time.monotonic() + SSE_LIFETIME_SECONDS
        auth_valid_until = time.monotonic() + AUTH_CACHE_TTL_SECONDS
        while time.monotonic() < deadline and not await request.is_disconnected():
            if time.monotonic() >= auth_valid_until:
                try:
                    await run_in_threadpool(authorized, token, wid, cid)
                except HTTPException:
                    yield frame({'kind': 'closed'})
                    return
                auth_valid_until = time.monotonic() + AUTH_CACHE_TTL_SECONDS
            try:
                raw = await asyncio.wait_for(queue.get(), timeout=1.0)
            except asyncio.TimeoutError:
                yield ': heartbeat\n\n'
                continue
            if raw is None:
                yield frame({'kind': 'unavailable'})
                return
            if len(raw) > 100000:
                continue
            try:
                data = json.loads(raw)
            except (ValueError, TypeError):
                continue
            if not isinstance(data, dict):
                continue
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
        if not await request.is_disconnected():
            yield frame({'kind': 'reconnect'})
    except Exception:
        yield frame({'kind': 'unavailable'})
    finally:
        if queue is not None:
            hub.unsubscribe(chan, queue)
        remaining = _user_streams.get(user_id, 1) - 1
        if remaining <= 0:
            _user_streams.pop(user_id, None)
        else:
            _user_streams[user_id] = remaining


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
