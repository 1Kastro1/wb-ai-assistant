from fastapi.testclient import TestClient
from app.main import app
from app.db import Session, LoginSession
from app.security import digest
import time


def login(client):
    response = client.post('/auth/login', json={'password': 'test-password-only-123'})
    assert response.status_code == 200
    client.headers['X-CSRF-Token'] = response.json()['csrf']


def test_revoke_other_sessions_keeps_current_and_unrelated_account(client):
    with TestClient(app, headers={'Origin': 'http://127.0.0.1:3000'}) as other:
        login(other)
        with Session() as db:
            db.add(LoginSession(id=digest('other-account-token'), user_id='member',
                                csrf='private-csrf', expires=int(time.time()) + 600))
            db.commit()
        info = client.get('/auth/sessions').json()
        assert info['active_count'] == 2
        assert set(info) == {'active_count', 'current_expires_at'}
        assert client.post('/auth/sessions/revoke-others', json={'current_password':'wrong'},
                           headers={'X-CSRF-Token':'wrong'}).status_code == 403
        assert client.post('/auth/sessions/revoke-others', json={'current_password':'wrong'}).status_code == 401
        assert other.get('/auth/session').status_code == 200
        response = client.post('/auth/sessions/revoke-others', json={'current_password':'test-password-only-123'})
        assert response.status_code == 200
        assert response.json()['revoked_count'] == 1
        assert response.json()['active_count'] == 1
        assert client.get('/auth/session').status_code == 200
        assert other.get('/auth/session').status_code == 401
        with Session() as db:
            assert db.get(LoginSession, digest('other-account-token')) is not None


def test_session_controls_require_authentication_and_reject_user_id(client):
    assert client.post('/auth/sessions/revoke-others', json={
        'current_password':'test-password-only-123','user_id':'other'}).status_code == 422
    client.cookies.clear()
    assert client.get('/auth/sessions').status_code == 401
    assert client.post('/auth/sessions/revoke-others', json={
        'current_password':'test-password-only-123'}).status_code == 401
