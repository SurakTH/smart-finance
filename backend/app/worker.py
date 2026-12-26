import logging
import threading
import time
from contextlib import contextmanager
from sqlalchemy import select, text
from .db import SessionLocal, engine
from .models import Job, Workspace
from .security import redis
from .ai import process_job
from .chat_stop import Stopped, check, stopped_message
from .ai_fence import Gone, Invalidated

logging.getLogger('httpx').setLevel(logging.WARNING)
logging.getLogger('httpcore').setLevel(logging.WARNING)


@contextmanager
def owned_connection():
    with engine.connect() as connection:
        try:
            yield connection
        finally:
            if connection.in_transaction():
                connection.rollback()
            if connection.dialect.name == 'postgresql':
                connection.execute(text('SELECT pg_advisory_unlock_all()'))
                connection.commit()


def _scope_lock_key(candidate):
    """Lock per room (chat) or per job (inbox/sandbox) so different rooms run concurrently.

    Final commit consistency is still guaranteed by ai.py's atomic Workspace FOR UPDATE
    + ai_epoch + membership + chat_stop.fence() gate.
    """
    cid = (candidate.payload or {}).get('conversation_id')
    if candidate.task == 'chat' and cid:
        return 'room:' + str(cid)
    return 'job:' + str(candidate.id)


def run_once():
    live = None
    try:
        with owned_connection() as connection, SessionLocal(bind=connection, autoflush=False) as db, db.begin():
            candidates = db.scalars(
                select(Job)
                .join(Workspace, Workspace.id == Job.workspace_id)
                .where(Job.status == 'pending', Workspace.archived_at.is_(None))
                .order_by(Job.created_at, Job.id)
                .limit(50)
            ).all()
            job = None
            for candidate in candidates:
                postgres = connection.dialect.name == 'postgresql'
                if postgres and not db.scalar(text('SELECT pg_try_advisory_lock(hashtextextended(:id, 0))'), {'id': candidate.id}):
                    continue
                scope_key = _scope_lock_key(candidate)
                if postgres and scope_key != 'job:' + str(candidate.id):
                    if not db.scalar(text('SELECT pg_try_advisory_lock(hashtextextended(:id, 0))'), {'id': scope_key}):
                        db.execute(text('SELECT pg_advisory_unlock(hashtextextended(:id, 0))'), {'id': candidate.id})
                        continue
                db.refresh(candidate)
                if candidate.status != 'pending':
                    if postgres:
                        db.execute(text('SELECT pg_advisory_unlock_all()'))
                    continue
                job = candidate
                break
            if not job:
                return False
            job._diagnostic_started = time.monotonic()
            cid = job.payload.get('conversation_id')
            if cid:
                live = (job.workspace_id, cid, job.id)
            try:
                with db.begin_nested():
                    if job.task == 'ai_test':
                        from .ai_sandbox import run
                        run(db, job)
                    else:
                        process_job(db, job)
            except Gone:
                db.expunge(job)
                return True
            except Invalidated as invalid:
                job.status = 'failed'
                job.error = invalid.code
                job.payload = {}
            except Stopped:
                if cid:
                    stopped_message(db, job.workspace_id, cid)
                job.status = 'cancelled'
                job.error = None
                job.payload = {}
            except Exception:
                try:
                    check(job, True)
                except Stopped:
                    if cid:
                        stopped_message(db, job.workspace_id, cid)
                    job.status = 'cancelled'
                    job.error = None
                    job.payload = {}
                else:
                    job.status = 'failed'
                    job.error = getattr(job, '_last_ai_error', 'processing_failed')
                    job.payload = {}
            from .ai_usage import recover
            recover(db, job)
            from .ai_diagnostics import finish
            finish(db, job)
            status = job.status
            db.flush()
        # Never announce completion before the transaction has actually committed.
        if live:
            notify(live, 'done' if status == 'done' else 'cancelled' if status == 'cancelled' else 'failed', job.error)
        return True
    except Exception:
        if live:
            notify(live, 'failed')
        raise


def notify(live, kind, error=None):
    import json
    from .chat_stream import channel
    from .chat_stop import _redis_available, _mark_redis_down
    if not _redis_available():
        return
    wid, cid, jid = live
    from .ai_errors import message
    try:
        redis.publish(
            channel(wid, cid),
            json.dumps({'kind': kind, 'job_id': jid, **({'message': message(error)} if kind == 'failed' else {})}, ensure_ascii=False),
        )
    except Exception:
        _mark_redis_down()


def schedule_once(wid=None):
    from .recurring import generate_due
    with SessionLocal.begin() as db:
        return generate_due(db, wid=wid)


def cleanup_once():
    from .chat_privacy import cleanup
    from .email_recovery import cleanup as cleanup_mail
    with SessionLocal.begin() as db:
        cleanup_mail(db)
        from .ai_diagnostics import cleanup as cleanup_diagnostics
        cleanup_diagnostics(db)
        from .statement_imports import cleanup as cleanup_imports
        cleanup_imports(db)
        return cleanup(db)


def wait_for_wakeup(timeout: float = 1.0) -> bool:
    """Block on Redis sf:wakeup for near-instant job pickup; fall back to brief sleep."""
    try:
        item = redis.blpop('sf:wakeup', timeout=max(1, int(timeout)))
        return item is not None
    except Exception:
        time.sleep(min(0.25, timeout))
        return False


def _maintenance_loop(stop_event: threading.Event):
    """Run periodic cleanup, recurring due generation, and SMTP off the AI pickup thread."""
    next_schedule = 0.0
    while not stop_event.is_set():
        try:
            now_mono = time.monotonic()
            if now_mono >= next_schedule:
                next_schedule = now_mono + 30
                cleanup_once()
                schedule_once()
            from .email_recovery import deliver_once
            deliver_once()
        except Exception:
            pass
        stop_event.wait(1.0)


if __name__ == '__main__':
    import os
    from concurrent.futures import ThreadPoolExecutor
    from .worker_health import HEARTBEAT

    workers = max(1, min(8, int(os.getenv('AI_WORKERS', '2'))))
    HEARTBEAT.unlink(missing_ok=True)
    stop_event = threading.Event()
    threading.Thread(target=_maintenance_loop, args=(stop_event,), daemon=True, name='ai-maintenance').start()

    next_heartbeat = 0.0
    last_poll = None
    max_job_age = 720
    pending = {}
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix='ai-job') as pool:
        while True:
            try:
                worked = False
                for future in list(pending):
                    if future.done():
                        pending.pop(future)
                        try:
                            if future.result():
                                worked = True
                        except Exception:
                            pass
                        else:
                            last_poll = time.monotonic()
                current = time.monotonic()
                while len(pending) < workers:
                    pending[pool.submit(run_once)] = current
                if (
                    current >= next_heartbeat
                    and last_poll is not None
                    and current - last_poll < max_job_age
                    and all(current - started < max_job_age for started in pending.values())
                ):
                    HEARTBEAT.touch()
                    next_heartbeat = current + 5
                if not worked:
                    wait_for_wakeup(timeout=1.0)
            except Exception:
                time.sleep(1.0)
