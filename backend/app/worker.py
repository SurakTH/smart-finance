import logging
import threading
import time
from contextlib import contextmanager
from sqlalchemy import delete, select, text, update
from .db import SessionLocal, engine
from .models import Attachment, Conversation, EmailToken, Job, LinkCode, Message, Proposal, Session, TelegramDelivery, Workspace, now
from .security import redis
from .ai import process_job
from .chat_stop import Stopped, check, stopped_message
from .ai_fence import Gone, Invalidated

logger = logging.getLogger('smart_finance.worker')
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
        with owned_connection() as connection, SessionLocal(bind=connection, autoflush=False) as db:
            postgres = connection.dialect.name == 'postgresql'
            with db.begin():
                candidates = db.scalars(
                    select(Job)
                    .join(Workspace, Workspace.id == Job.workspace_id)
                    .where(Job.status == 'pending', Workspace.archived_at.is_(None))
                    .order_by(Job.created_at, Job.id)
                    .limit(200)
                ).all()
                job = None
                for candidate in candidates:
                    if postgres and not db.scalar(text('SELECT pg_try_advisory_lock(hashtextextended(:id, 0))'), {'id': candidate.id}):
                        continue
                    scope_key = _scope_lock_key(candidate)
                    if postgres and scope_key != 'job:' + str(candidate.id):
                        if not db.scalar(text('SELECT pg_try_advisory_lock(hashtextextended(:id, 0))'), {'id': scope_key}):
                            db.execute(text('SELECT pg_advisory_unlock(hashtextextended(:id, 0))'), {'id': candidate.id})
                            continue
                    fresh_cand = db.get(Job, candidate.id, populate_existing=True)
                    if not fresh_cand or fresh_cand.status != 'pending':
                        if postgres:
                            db.execute(text('SELECT pg_advisory_unlock_all()'))
                        continue
                    job = fresh_cand
                    break
            if not job:
                return False
            job_id = job.id
            job_wid = job.workspace_id
            job_task = job.task
            job_payload = dict(job.payload or {})
            job._diagnostic_started = time.monotonic()
            cid = job_payload.get('conversation_id')
            if cid:
                live = (job_wid, cid, job_id)
            if postgres:
                db.info['allow_idle_commit'] = True

            def _run_body():
                if job_task == 'ai_test':
                    from .ai_sandbox import run
                    run(db, job)
                else:
                    process_job(db, job)

            def _copy_ephemeral(src, dst):
                for attr in ('_usage_events', '_diagnostic_started', '_diagnostic_events', '_test_result'):
                    if hasattr(src, attr) and not hasattr(dst, attr):
                        setattr(dst, attr, getattr(src, attr))

            def _finalize_error(status_val, error_val, add_stopped_msg=False):
                from .ai_usage import recover
                from .ai_diagnostics import finish
                if db.in_transaction():
                    db.rollback()
                with db.begin():
                    ws_row = db.scalar(select(Workspace).where(Workspace.id == job_wid).with_for_update())
                    fresh = db.get(Job, job_id, populate_existing=True)
                    if fresh:
                        _copy_ephemeral(job, fresh)
                        if add_stopped_msg and cid and fresh.status == 'pending' and ws_row and ws_row.archived_at is None:
                            if db.get(Conversation, cid):
                                stopped_message(db, job_wid, cid)
                        fresh.status = status_val
                        fresh.error = error_val
                        fresh.payload = {}
                        recover(db, fresh)
                        finish(db, fresh)
                        return fresh, fresh.status, fresh.error
                    recover(db, job)
                    return None, status_val, error_val

            finalized = False
            status = 'failed'
            error = None
            try:
                if postgres:
                    _run_body()
                else:
                    with db.begin():
                        with db.begin_nested():
                            _run_body()
                        from .ai_usage import recover
                        from .ai_diagnostics import finish
                        recover(db, job)
                        finish(db, job)
                        status = job.status
                        error = job.error
                    if live:
                        notify(live, 'done' if status == 'done' else 'cancelled' if status == 'cancelled' else 'failed', error)
                    return True
            except Gone:
                if db.in_transaction():
                    db.rollback()
                from .ai_usage import recover
                with db.begin():
                    recover(db, job)
                if live:
                    notify(live, 'cancelled')
                return True
            except Invalidated as invalid:
                fresh, status, error = _finalize_error('failed', invalid.code)
                finalized = True
                if fresh:
                    job = fresh
            except Stopped:
                fresh, status, error = _finalize_error('cancelled', None, add_stopped_msg=True)
                finalized = True
                if fresh:
                    job = fresh
            except Exception as exc:
                if db.in_transaction():
                    db.rollback()
                from types import SimpleNamespace
                stopped = False
                try:
                    check(SimpleNamespace(id=job_id, task=job_task, payload=job_payload), True)
                except Stopped:
                    stopped = True
                if stopped:
                    fresh, status, error = _finalize_error('cancelled', None, add_stopped_msg=True)
                else:
                    logger.error('job_failed job_id=%s task=%s error=%s', job_id, job_task, exc.__class__.__name__)
                    fresh, status, error = _finalize_error('failed', getattr(job, '_last_ai_error', 'processing_failed'))
                finalized = True
                if fresh:
                    job = fresh

            db.info.pop('allow_idle_commit', None)
            if not finalized:
                from .ai_usage import recover
                from .ai_diagnostics import finish
                if db.in_transaction():
                    recover(db, job)
                    finish(db, job)
                    status = job.status
                    error = job.error
                    db.commit()
                else:
                    with db.begin():
                        fresh = db.get(Job, job_id) or job
                        _copy_ephemeral(job, fresh)
                        recover(db, fresh)
                        finish(db, fresh)
                        status = fresh.status
                        error = fresh.error
        # Never announce completion before the transaction has actually committed.
        if live:
            notify(live, 'done' if status == 'done' else 'cancelled' if status == 'cancelled' else 'failed', error)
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
    cutoff = now()
    with SessionLocal.begin() as db:
        cleanup_mail(db)
        from .ai_diagnostics import cleanup as cleanup_diagnostics
        cleanup_diagnostics(db)
        from .statement_imports import cleanup as cleanup_imports
        cleanup_imports(db)
        # Purge expired sessions, link codes, old terminal email tokens, and old Telegram deliveries.
        db.execute(delete(Session).where(Session.expires <= cutoff))
        db.execute(delete(LinkCode).where(LinkCode.expires <= cutoff))
        db.execute(
            delete(EmailToken).where(
                EmailToken.expires <= cutoff - 7 * 86400,
                EmailToken.delivery.in_(['sent', 'failed', 'cancelled']),
            )
        )
        db.execute(
            delete(TelegramDelivery).where(
                TelegramDelivery.created_at <= (cutoff - 30 * 86400) * 1000,
                TelegramDelivery.status.in_(['sent', 'failed', 'cancelled']),
            )
        )
        # Clear receipt blobs on rejected Inbox proposals older than 30 days (keep the audit row).
        db.execute(
            update(Proposal)
            .where(
                Proposal.status == 'rejected',
                Proposal.attachment_id.is_not(None),
                Proposal.created_at <= cutoff - 30 * 86400,
            )
            .values(attachment_id=None)
        )
        purged = cleanup(db)
        # Sweep truly unreferenced orphan Attachment binary blobs (bounded batch).
        # Uploads commit Attachment + Message/Job in one atomic DB transaction, so any
        # committed Attachment absent from Proposal, Message, and pending Job is orphaned.
        pending_aids = {
            (payload or {}).get('attachment_id')
            for payload in db.scalars(select(Job.payload).where(Job.status == 'pending')).all()
            if isinstance(payload, dict) and payload.get('attachment_id')
        }
        has_proposal = select(Proposal.id).where(Proposal.attachment_id == Attachment.id, Proposal.workspace_id == Attachment.workspace_id).exists()
        has_message = select(Message.id).where(Message.attachment_id == Attachment.id, Message.workspace_id == Attachment.workspace_id).exists()
        orphan_q = select(Attachment.id).where(~has_proposal, ~has_message).limit(200)
        orphan_ids = [aid for aid in db.scalars(orphan_q).all() if aid not in pending_aids]
        if orphan_ids:
            db.execute(delete(Attachment).where(Attachment.id.in_(orphan_ids)))
        return purged


def wait_for_wakeup(timeout: float = 1.0) -> bool:
    """Block on Redis sf:wakeup for near-instant job pickup; fall back to brief sleep."""
    from .chat_stop import _redis_available, _mark_redis_down
    if not _redis_available():
        time.sleep(min(0.25, timeout))
        return False
    try:
        item = redis.blpop('sf:wakeup', timeout=max(1, int(timeout)))
        return item is not None
    except Exception:
        _mark_redis_down()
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
        except Exception as exc:
            logger.error('maintenance_loop_error error=%s', exc.__class__.__name__)
        stop_event.wait(1.0)


if __name__ == '__main__':
    import os
    from concurrent.futures import ThreadPoolExecutor
    from .worker_health import HEARTBEAT

    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(name)s %(message)s')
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
                        except Exception as exc:
                            logger.error('worker_job_exception error=%s', exc.__class__.__name__)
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
            except Exception as exc:
                logger.error('worker_main_loop_error error=%s', exc.__class__.__name__)
                time.sleep(1.0)
