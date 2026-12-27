"""Durable chat cancellation with throttled Redis checks and singleton stop dispatcher."""
import threading
import time
from sqlalchemy import select
from .db import SessionLocal
from .models import ChatGeneration, Message, message_time
from .security import redis

_redis_lock = threading.Lock()
_redis_backoff_until = 0.0
_REDIS_CHECK_INTERVAL = 0.25


class Stopped(Exception):
    pass


def stop_channel(job_id: str) -> str:
    return 'sf:chat-stop:' + str(job_id)


def stop_key(job_id: str) -> str:
    return 'sf:chat-stop-flag:' + str(job_id)


def _redis_available() -> bool:
    with _redis_lock:
        return time.monotonic() >= _redis_backoff_until


def _mark_redis_down():
    global _redis_backoff_until
    with _redis_lock:
        _redis_backoff_until = time.monotonic() + 30.0


def signal_stop(job_id: str):
    """Persist short-lived Redis stop flag and notify the worker stop dispatcher."""
    _dispatcher.notify_local(str(job_id))
    if not _redis_available():
        return
    try:
        pipe = redis.pipeline(transaction=False)
        pipe.set(stop_key(job_id), '1', ex=900)
        pipe.publish(stop_channel(job_id), 'stop')
        pipe.execute()
    except Exception:
        _mark_redis_down()


def _redis_stopped(job_id: str) -> bool | None:
    if not _redis_available():
        return None
    try:
        val = redis.get(stop_key(job_id))
        return bool(val)
    except Exception:
        _mark_redis_down()
        return None


class _StopDispatcher:
    """Single shared background listener replacing per-request daemon threads and pubsub sockets."""

    def __init__(self):
        self._lock = threading.Lock()
        self._active: dict[str, list[tuple[threading.Event, object]]] = {}
        self._stopped_local: dict[str, float] = {}
        self._started = False

    def _ensure_started(self):
        if self._started:
            return
        self._started = True
        threading.Thread(target=self._run, daemon=True, name='chat-stop-dispatcher').start()

    def register(self, job_id: str, response) -> threading.Event:
        done = threading.Event()
        key = str(job_id)
        now_m = time.monotonic()
        with self._lock:
            self._ensure_started()
            exp = self._stopped_local.get(key)
            if exp is not None:
                if exp > now_m:
                    try:
                        response.close()
                    except Exception:
                        pass
                    done.set()
                    return done
                self._stopped_local.pop(key, None)
            self._active.setdefault(key, []).append((done, response))
        # Close startup race window: check Redis stop flag immediately after registration.
        if _redis_stopped(key):
            self.notify_local(key)
            done.set()
        return done

    def unregister(self, job_id: str, done: threading.Event):
        key = str(job_id)
        done.set()
        with self._lock:
            entries = self._active.get(key)
            if not entries:
                return
            remaining = [(ev, resp) for ev, resp in entries if ev is not done]
            if remaining:
                self._active[key] = remaining
            else:
                self._active.pop(key, None)

    def notify_local(self, job_id: str):
        key = str(job_id)
        to_close = []
        now_m = time.monotonic()
        with self._lock:
            self._stopped_local[key] = now_m + 300.0
            # Bound local cache size.
            if len(self._stopped_local) > 256:
                self._stopped_local = {k: exp for k, exp in self._stopped_local.items() if exp > now_m}
            entries = self._active.get(key, [])
            for ev, resp in entries:
                if not ev.is_set():
                    to_close.append(resp)
        for resp in to_close:
            try:
                resp.close()
            except Exception:
                pass

    def is_locally_stopped(self, job_id: str) -> bool:
        key = str(job_id)
        with self._lock:
            exp = self._stopped_local.get(key)
            if exp is None:
                return False
            if exp <= time.monotonic():
                self._stopped_local.pop(key, None)
                return False
            return True

    def _poll_db_active(self):
        with self._lock:
            job_ids = [jid for jid, entries in self._active.items() if any(not ev.is_set() for ev, _ in entries)]
        if not job_ids:
            return
        try:
            with SessionLocal() as db:
                stopped_ids = db.scalars(
                    select(ChatGeneration.job_id).where(
                        ChatGeneration.job_id.in_(job_ids),
                        ChatGeneration.stop_requested.is_(True),
                    )
                ).all()
            for jid in stopped_ids:
                self.notify_local(jid)
        except Exception:
            pass

    def _run(self):
        pubsub = None
        last_db_poll = 0.0
        while True:
            try:
                with self._lock:
                    has_active = bool(self._active)
                if not has_active:
                    if pubsub is not None:
                        try:
                            pubsub.close()
                        except Exception:
                            pass
                        pubsub = None
                    time.sleep(0.15)
                    continue
                if pubsub is None and _redis_available():
                    try:
                        pubsub = redis.pubsub(ignore_subscribe_messages=True)
                        pubsub.psubscribe('sf:chat-stop:*')
                    except Exception:
                        _mark_redis_down()
                        pubsub = None
                if pubsub is not None:
                    try:
                        msg = pubsub.get_message(timeout=0.25)
                        if msg and msg.get('type') == 'pmessage':
                            ch = msg.get('channel')
                            ch_str = ch.decode() if isinstance(ch, bytes) else str(ch or '')
                            if ch_str.startswith('sf:chat-stop:'):
                                self.notify_local(ch_str[len('sf:chat-stop:'):])
                    except Exception:
                        _mark_redis_down()
                        try:
                            pubsub.close()
                        except Exception:
                            pass
                        pubsub = None
                else:
                    time.sleep(0.2)
                now_m = time.monotonic()
                poll_gap = 1.0 if pubsub is not None else 0.35
                if now_m - last_db_poll >= poll_gap:
                    last_db_poll = now_m
                    self._poll_db_active()
            except Exception:
                time.sleep(0.25)


_dispatcher = _StopDispatcher()


class _WatchHandle:
    def __init__(self, job_id: str | None, event: threading.Event):
        self._job_id = job_id
        self._event = event

    def set(self):
        if self._job_id is not None:
            _dispatcher.unregister(self._job_id, self._event)
        else:
            self._event.set()


def check(job, force=False):
    if getattr(job, 'task', None) != 'chat' or not job.payload.get('conversation_id'):
        return
    if _dispatcher.is_locally_stopped(job.id):
        raise Stopped()
    now_mono = time.monotonic()
    if not force and now_mono < getattr(job, '_redis_stop_checked_until', 0.0):
        return
    redis_flag = _redis_stopped(job.id)
    job._redis_stop_checked_until = now_mono + _REDIS_CHECK_INTERVAL
    if redis_flag is True:
        _dispatcher.notify_local(job.id)
        raise Stopped()
    if not force and now_mono < getattr(job, '_stop_checked_until', 0.0):
        return
    with SessionLocal() as db:
        requested = db.scalar(select(ChatGeneration.stop_requested).where(ChatGeneration.job_id == job.id))
    job._stop_checked_until = now_mono + (2.0 if redis_flag is not None else 0.35)
    if requested:
        _dispatcher.notify_local(job.id)
        raise Stopped()


def fence(db, job):
    if getattr(job, 'task', None) != 'chat' or not job.payload.get('conversation_id'):
        return
    control = db.scalar(
        select(ChatGeneration)
        .where(ChatGeneration.job_id == job.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if control and control.stop_requested:
        raise Stopped()


def stopped_message(db, wid, cid):
    db.add(
        Message(
            workspace_id=wid,
            conversation_id=cid,
            role='assistant',
            content='หยุดคำตอบแล้วค่ะ ยังไม่ได้บันทึกหรือแก้ข้อมูลจากคำขอนี้',
            created_at=message_time(db, wid, cid),
        )
    )


def watch(job, response):
    """Register response on the shared stop dispatcher (zero per-request threads/sockets)."""
    if getattr(job, 'task', None) != 'chat' or not job.payload.get('conversation_id'):
        return _WatchHandle(None, threading.Event())
    event = _dispatcher.register(job.id, response)
    return _WatchHandle(job.id, event)
