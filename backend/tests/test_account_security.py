import base64
import uuid

from fastapi.testclient import TestClient

from app import account_security, main
from app.bootstrap import create_user
from app.db import SessionLocal
from app.models import TwoFactor, now
from app.security import digest

PASSWORD = 'secure-test-password'
HEADERS = {'X-SF-Request': '1'}


def browser():
    return TestClient(main.app, base_url='https://testserver', headers=HEADERS)


def test_totp_uses_rfc_6238_sha1_vector():
    assert account_security.totp(b'12345678901234567890', 59 // 30, digits=8) == '94287082'


def test_two_factor_requires_current_session_and_rejects_replays(actor, monkeypatch):
    client, _, user = actor
    monkeypatch.setattr(account_security, 'login_limit', lambda _: None)
    current = now()
    monkeypatch.setattr(account_security, 'now', lambda: current)
    credentials = {'email': user.email, 'password': PASSWORD}
    base = '/auth/two-factor'
    with browser() as other, browser() as late:
        assert other.post('/auth/login', json=credentials).status_code == 200
        assert client.post(base+'/setup', json={'password': 'incorrect'}).status_code == 400
        setup = client.post(base+'/setup', json={'password': PASSWORD})
        assert setup.status_code == 200
        assert setup.headers['cache-control'] == 'no-store'
        encoded = setup.json()['secret']
        secret = base64.b32decode(encoded)
        code = account_security.totp(secret, current // 30)
        assert other.post(base+'/enable', json={'code': code}).status_code == 409
        active = client.post(base+'/enable', json={'code': code})
        assert active.status_code == 200
        keys = active.json()['recovery_codes']
        assert len(set(keys)) == 10
        assert other.get('/auth/me').status_code == 401
        assert client.get('/auth/me').status_code == 200
        with SessionLocal() as db:
            stored = db.get(TwoFactor, user.id)
            assert encoded not in stored.encrypted_secret
            assert stored.recovery_codes == [digest(key.replace('-', '')) for key in keys]
        challenge = late.post('/auth/login', json=credentials)
        assert challenge.status_code == 401 and challenge.json()['code'] == 'two_factor_required'
        assert 'set-cookie' not in challenge.headers
        assert late.post('/auth/login', json=credentials | {'code': code}).status_code == 401
        current += 30
        fresh = account_security.totp(secret, current // 30)
        assert late.post('/auth/login', json=credentials | {'code': fresh}).status_code == 200
        assert other.post('/auth/login', json=credentials | {'code': fresh}).status_code == 401
        assert other.post('/auth/login', json=credentials | {'code': keys[0]}).status_code == 200
        assert late.post('/auth/login', json=credentials | {'code': keys[0]}).status_code == 401
        assert client.get(base).json() == {'enabled': True, 'recovery_codes_remaining': 9}
        assert client.post(base+'/disable', json={'password': PASSWORD, 'code': keys[1]}).status_code == 200
        assert other.get('/auth/me').status_code == 401
        assert late.get('/auth/me').status_code == 401
        assert client.get(base).json() == {'enabled': False, 'recovery_codes_remaining': 0}
        assert other.post('/auth/login', json=credentials).status_code == 200


def test_session_management_is_private_and_revoke_keeps_current_session(actor):
    client, _, user = actor
    credentials = {'email': user.email, 'password': PASSWORD}
    with SessionLocal.begin() as db:
        foreign = create_user(db, uuid.uuid4().hex+'@test.local', PASSWORD)
    with browser() as paired, browser() as outside:
        assert paired.post('/auth/login', json=credentials, headers={'user-agent': 'Chrome Test Android'}).status_code == 200
        assert outside.post('/auth/login', json=credentials | {'email': foreign.email}).status_code == 200
        current, other = client.get('/auth/sessions').json()['items']
        assert current['current'] and not other['current']
        assert other['user_agent'] == 'Chrome Test Android'
        assert other['created_at'] <= other['expires']
        assert other['id'] != digest(paired.cookies.get('sf_session'))
        assert outside.delete('/auth/sessions/'+other['id']).status_code == 404
        assert client.delete('/auth/sessions/'+current['id']).status_code == 409
        assert client.delete('/auth/sessions/'+other['id']).status_code == 200
        assert paired.get('/auth/me').status_code == 401
        assert client.get('/auth/me').status_code == 200
