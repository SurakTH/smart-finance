import hashlib
import secrets
from fastapi import Depends, HTTPException, Request, Response
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError, InvalidHashError
from redis import Redis
from sqlalchemy.orm import Session as DBSession
from sqlalchemy import select
from .db import get_db
from .models import User, Session, Membership, Workspace, now
from . import config

hasher = PasswordHasher()
dummy_hash = hasher.hash(secrets.token_hex(32))
redis = Redis.from_url(config.REDIS_URL, socket_connect_timeout=2, socket_timeout=2)

def digest(text): return hashlib.sha256(text.encode()).hexdigest()

def verify(password, encoded):
    try: return hasher.verify(encoded, password)
    except (VerificationError, InvalidHashError): return False

def login_limit(identity):
    # Atomic increment + expiry, no raw IP/email in Redis keys or logs.
    key = 'login:' + digest(identity)
    try:
        count = redis.eval("local n=redis.call('INCR',KEYS[1]); if n==1 then redis.call('EXPIRE',KEYS[1],900) end; return n", 1, key)
    except Exception:
        raise HTTPException(503, 'ระบบจำกัดการเข้าสู่ระบบยังไม่พร้อม')
    if count > 15: raise HTTPException(429, 'กรุณารอ 15 นาทีก่อนลองใหม่')

def current_user(request: Request, db: DBSession = Depends(get_db, scope='function')):
    session = db.get(Session, session_hash(request))
    if not session or session.expires <= now(): raise HTTPException(401, 'กรุณาเข้าสู่ระบบ')
    return db.get(User, session.user_id)


def session_hash(request):
    return digest(request.cookies.get('sf_session', ''))


def locked_account(db, user, request):
    # Recheck the session after the user lock: password changes revoke waiting requests.
    locked = db.scalar(select(User).where(User.id == user.id).with_for_update().execution_options(populate_existing=True))
    session = db.get(Session, session_hash(request), populate_existing=True)
    if not session or session.user_id != user.id or session.expires <= now():
        raise HTTPException(401, 'กรุณาเข้าสู่ระบบใหม่')
    return locked


def issue_session(db, user_id: str, request: Request, response: Response):
    token = secrets.token_urlsafe(48)
    created_at = now()
    lifetime = 86400 * 7
    user_agent = request.headers.get('user-agent', '').strip()[:250].replace('\x00', '') or None
    # Keep active sessions bounded per user (prune oldest beyond 50).
    stale_tokens = db.scalars(
        select(Session.token_hash)
        .where(Session.user_id == user_id)
        .order_by(Session.expires.desc(), Session.token_hash)
        .offset(49)
    ).all()
    if stale_tokens:
        from sqlalchemy import delete
        db.execute(delete(Session).where(Session.token_hash.in_(stale_tokens)))
    db.add(Session(token_hash=digest(token), user_id=user_id, expires=created_at+lifetime,
                   created_at=created_at, user_agent=user_agent))
    response.set_cookie('sf_session', token, httponly=True, secure=config.COOKIE_SECURE,
                        samesite='strict', max_age=lifetime, path='/')

def workspace_member(wid: str, request: Request, user: User = Depends(current_user), db: DBSession = Depends(get_db, scope='function')):
    # Reads authorize against committed membership without waiting for inference.
    # Mutations still serialize authorization with membership/ledger changes.
    query=select(Workspace).where(Workspace.id==wid)
    if request.method not in ('GET','HEAD','OPTIONS'):query=query.with_for_update()
    ws=db.scalar(query)
    if not ws or ws.archived_at is not None:raise HTTPException(404,'พื้นที่ถูกเก็บเข้าคลัง หรือไม่พบพื้นที่')
    member = db.get(Membership, (user.id, wid))
    if not member: raise HTTPException(404, 'ไม่พบ workspace')
    return member

def owner(member: Membership = Depends(workspace_member)):
    if member.role != 'owner': raise HTTPException(403, 'เฉพาะเจ้าของ workspace')
    return member
