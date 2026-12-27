"""Authenticator enrollment and session management under the user write lock."""
import base64
import hmac
import re
import secrets

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.orm import Session as DBSession

from .config import cipher
from .db import get_db
from .models import LinkCode, Session, TelegramLink, TwoFactor, User, Workspace, now
from .security import current_user, digest, locked_account, login_limit, session_hash, verify

router = APIRouter(prefix='/auth')
CODE_REQUIRED = 'กรอกรหัสจากแอปยืนยันตัวตนหรือรหัสสำรอง'
INVALID_CODE = 'รหัสยืนยันไม่ถูกต้อง หมดอายุ หรือถูกใช้แล้ว'


def totp(secret: bytes, counter: int, digits=6):
    signature = hmac.digest(secret, counter.to_bytes(8, 'big'), 'sha1')
    offset = signature[-1] & 15
    value = int.from_bytes(signature[offset:offset+4], 'big') & 0x7fffffff
    return str(value % (10 ** digits)).zfill(digits)


def accept_totp(factor: TwoFactor, code: str):
    if not re.fullmatch(r'[0-9]{6}', code):
        return False
    secret = cipher().decrypt(factor.encrypted_secret.encode('ascii'))
    current = now() // 30
    for counter in (current, current - 1, current + 1):
        if factor.last_counter is not None and counter <= factor.last_counter:
            continue
        if hmac.compare_digest(totp(secret, counter), code):
            factor.last_counter = counter
            return True
    return False


def accept_factor(factor: TwoFactor, code: str):
    code = code.strip()
    if accept_totp(factor, code):
        return True
    if not re.fullmatch(r'[a-fA-F0-9-]{24,27}', code):
        return False
    hashed = digest(code.replace('-', '').lower())
    matched = next((candidate for candidate in factor.recovery_codes if hmac.compare_digest(candidate, hashed)), None)
    if matched is None:
        return False
    factor.recovery_codes = [candidate for candidate in factor.recovery_codes if not hmac.compare_digest(candidate, hashed)]
    return True


def revoke_other_sessions(db, user_id, request):
    db.execute(delete(Session).where(Session.user_id == user_id, Session.token_hash != session_hash(request)))


class PasswordInput(BaseModel):
    password: str = Field(min_length=1, max_length=200)


class CodeInput(BaseModel):
    code: str = Field(min_length=1, max_length=40)


class DisableInput(PasswordInput, CodeInput):
    pass


@router.get('/two-factor')
def factor_status(user: User = Depends(current_user), db: DBSession = Depends(get_db, scope='function')):
    factor = db.get(TwoFactor, user.id)
    enabled = factor is not None and factor.enabled_at is not None
    return {'enabled': enabled, 'recovery_codes_remaining': len(factor.recovery_codes) if enabled else 0}


@router.post('/two-factor/setup')
def setup_factor(data: PasswordInput, request: Request, user: User = Depends(current_user),
                 db: DBSession = Depends(get_db, scope='function')):
    login_limit('factor-setup:' + user.id)
    account = locked_account(db, user, request)
    if not verify(data.password, account.password):
        raise HTTPException(400, 'รหัสผ่านปัจจุบันไม่ถูกต้อง')
    factor = db.get(TwoFactor, user.id)
    if factor and factor.enabled_at is not None:
        raise HTTPException(409, 'เปิดการยืนยันสองขั้นตอนแล้ว')
    if factor is None:
        factor = TwoFactor(user_id=user.id, recovery_codes=[])
        db.add(factor)
    secret = secrets.token_bytes(20)
    factor.encrypted_secret = cipher().encrypt(secret).decode('ascii')
    factor.pending_until = now() + 600
    factor.pending_session = session_hash(request)
    return {'secret': base64.b32encode(secret).decode('ascii')}


@router.post('/two-factor/enable')
def enable_factor(data: CodeInput, request: Request, user: User = Depends(current_user),
                  db: DBSession = Depends(get_db, scope='function')):
    login_limit('factor-enable:' + user.id)
    locked_account(db, user, request)
    factor = db.get(TwoFactor, user.id)
    if (factor is None or factor.enabled_at is not None or factor.pending_session != session_hash(request)
            or not factor.pending_until or factor.pending_until <= now()):
        raise HTTPException(409, 'การตั้งค่าหมดอายุ กรุณาเริ่มใหม่จากอุปกรณ์นี้')
    if not accept_totp(factor, data.code.strip()):
        raise HTTPException(400, INVALID_CODE)
    codes = [secrets.token_hex(12) for _ in range(10)]
    factor.recovery_codes = [digest(code) for code in codes]
    factor.enabled_at = now()
    factor.pending_session = factor.pending_until = None
    revoke_other_sessions(db, user.id, request)
    return {'recovery_codes': ['-'.join(code[i:i+6] for i in range(0, len(code), 6)) for code in codes]}


@router.post('/two-factor/disable')
def disable_factor(data: DisableInput, request: Request, user: User = Depends(current_user),
                   db: DBSession = Depends(get_db, scope='function')):
    login_limit('factor-disable:' + user.id)
    account = locked_account(db, user, request)
    if not verify(data.password, account.password):
        raise HTTPException(400, 'รหัสผ่านปัจจุบันไม่ถูกต้อง')
    factor = db.get(TwoFactor, user.id)
    if factor is None or factor.enabled_at is None:
        raise HTTPException(409, 'ยังไม่ได้เปิดการยืนยันสองขั้นตอน')
    if not accept_factor(factor, data.code):
        raise HTTPException(400, INVALID_CODE)
    db.delete(factor)
    revoke_other_sessions(db, user.id, request)
    return {'ok': True}


@router.get('/sessions')
def sessions(request: Request, page: int = Query(1, ge=1, le=10000), user: User = Depends(current_user),
             db: DBSession = Depends(get_db, scope='function')):
    current = session_hash(request)
    items = db.scalars(select(Session).where(Session.user_id == user.id, Session.expires > now())
                       .order_by((Session.token_hash == current).desc(), Session.expires.desc(), Session.token_hash)
                       .offset((page - 1) * 30).limit(31)).all()
    return {'items': [dict(id=digest(item.token_hash), current=item.token_hash == current,
                          expires=item.expires, created_at=item.created_at, user_agent=item.user_agent)
                      for item in items[:30]], 'has_more': len(items) > 30}


@router.delete('/sessions/{sid}')
def revoke_session(sid: str, request: Request, user: User = Depends(current_user),
                   db: DBSession = Depends(get_db, scope='function')):
    locked_account(db, user, request)
    current = session_hash(request)
    if sid == digest(current):
        raise HTTPException(409, 'ใช้ออกจากระบบสำหรับอุปกรณ์นี้')
    active = db.scalars(select(Session).where(Session.user_id == user.id, Session.expires > now()))
    match = next((item for item in active if digest(item.token_hash) == sid), None)
    if match is None:
        raise HTTPException(404, 'ไม่พบเซสชัน')
    db.delete(match)
    return {'ok': True}


def _mask_telegram_id(telegram_id: str) -> str:
    raw = str(telegram_id or '')
    if len(raw) <= 4:
        return '****'
    return raw[:2] + '•' * max(2, len(raw) - 4) + raw[-2:]


@router.get('/telegram-links')
def telegram_links(user: User = Depends(current_user), db: DBSession = Depends(get_db, scope='function')):
    rows = db.execute(
        select(TelegramLink, Workspace.name)
        .join(Workspace, Workspace.id == TelegramLink.workspace_id)
        .where(TelegramLink.user_id == user.id)
        .order_by(Workspace.name, TelegramLink.workspace_id)
    ).all()
    return {
        'items': [
            {
                'workspace_id': link.workspace_id,
                'workspace_name': ws_name,
                'telegram_masked': _mask_telegram_id(link.telegram_id),
            }
            for link, ws_name in rows
        ]
    }


@router.delete('/telegram-links/{wid}')
def revoke_telegram_link(
    wid: str,
    request: Request,
    user: User = Depends(current_user),
    db: DBSession = Depends(get_db, scope='function'),
):
    locked_account(db, user, request)
    deleted = db.execute(
        delete(TelegramLink).where(TelegramLink.user_id == user.id, TelegramLink.workspace_id == wid)
    )
    db.execute(delete(LinkCode).where(LinkCode.user_id == user.id, LinkCode.workspace_id == wid))
    if deleted.rowcount == 0:
        raise HTTPException(404, 'ไม่พบการเชื่อมต่อ Telegram ในพื้นที่นี้')
    return {'ok': True}
