"""Durable, owner-scoped cancellation with Redis fast-path signaling and circuit breaker."""
import threading
import time
from sqlalchemy import select
from .db import SessionLocal
from .models import ChatGeneration, Message, message_time
from .security import redis

_redis_backoff_until = 0.0


class Stopped(Exception):
    pass


def stop_key(job_id: str) -> str:
    return 'sf:stop:' + str(job_id)


def stop_channel(job_id: str) -> str:
    return 'sf:stop-ch:' + str(job_id)


def _redis_available() -> bool:
    return time.monotonic() >= _redis_backoff_until


def _mark_redis_down():
    global _redis_backoff_until
    _redis_backoff_until = time.monotonic() + 30.0


def signal_stop(job_id: str):
    """Best-effort Redis fast-path notification; DB ChatGeneration remains authoritative."""
    if not _redis_available():
        return
    try:
        redis.set(stop_key(job_id), '1', ex=300)
        redis.publish(stop_channel(job_id), '1')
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


def check(job, force=False):
    if getattr(job, 'task', None) != 'chat' or not job.payload.get('conversation_id'):
        return
    now_mono = time.monotonic()
    redis_flag = _redis_stopped(job.id)
    if redis_flag is True:
        raise Stopped()
    if not force and now_mono < getattr(job, '_stop_checked_until', 0):
        return
    with SessionLocal() as db:
        requested = db.scalar(select(ChatGeneration.stop_requested).where(ChatGeneration.job_id == job.id))
    job._stop_checked_until = now_mono + (2.0 if redis_flag is not None else 0.35)
    if requested:
        raise Stopped()


def fence(db, job):
    if getattr(job, 'task', None) != 'chat' or not job.payload.get('conversation_id'):
        return
    control = db.scalar(select(ChatGeneration).where(ChatGeneration.job_id == job.id).with_for_update().execution_options(populate_existing=True))
    if control and control.stop_requested:
        raise Stopped()


def stopped_message(db, wid, cid):
    db.add(Message(workspace_id=wid, conversation_id=cid, role='assistant', content='หยุดคำตอบแล้วค่ะ ยังไม่ได้บันทึกหรือแก้ข้อมูลจากคำขอนี้', created_at=message_time(db, wid, cid)))


def watch(job, response):
    """Best-effort socket close via Redis Pub/Sub stop signal with low-frequency DB fallback."""
    event = threading.Event()
    if getattr(job, 'task', None) != 'chat' or not job.payload.get('conversation_id'):
        return event
    from types import SimpleNamespace
    control = SimpleNamespace(task='chat', id=job.id, payload={'conversation_id': job.payload['conversation_id']})

    def monitor():
        pubsub = None
        if _redis_available():
            try:
                pubsub = redis.pubsub(ignore_subscribe_messages=True)
                pubsub.subscribe(stop_channel(job.id))
            except Exception:
                _mark_redis_down()
                pubsub = None
        try:
            while not event.is_set():
                if pubsub is not None:
                    try:
                        msg = pubsub.get_message(timeout=0.5)
                        if msg and msg.get('type') == 'message':
                            try:
                                response.close()
                            except Exception:
                                pass
                            return
                    except Exception:
                        _mark_redis_down()
                        pubsub = None
                else:
                    if event.wait(0.35):
                        return
                try:
                    check(control, False)
                except Stopped:
                    try:
                        response.close()
                    except Exception:
                        pass
                    return
                except Exception:
                    pass
        finally:
            if pubsub is not None:
                try:
                    pubsub.close()
                except Exception:
                    pass

    threading.Thread(target=monitor, daemon=True, name='chat-stop-watch').start()
    return event
