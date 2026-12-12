"""Authenticated personal session controls, separated from the main API module."""
import time

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError, InvalidHashError
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, func, select

from .auth_throttle import login_blocked, record_failure
from .db import LoginSession, User
from .security import digest


class RevokeOtherSessions(BaseModel):
    model_config = ConfigDict(extra='forbid')
    current_password: str = Field(min_length=1, max_length=1024)


def session_summary(db, user_id, current_id, timestamp):
    current = db.get(LoginSession, current_id)
    if not current or current.user_id != user_id or current.expires <= timestamp:
        raise HTTPException(401, 'Войдите в приложение')
    count = db.scalar(select(func.count()).select_from(LoginSession).where(
        LoginSession.user_id == user_id, LoginSession.expires > timestamp))
    return {'active_count': count or 0, 'current_expires_at': current.expires}


def account_router(authorize, database, login_lock, login_attempts):
    router = APIRouter(prefix='/auth', tags=['account'])

    @router.get('/sessions')
    def sessions(request: Request, auth: dict = Depends(authorize), db=Depends(database)):
        return session_summary(db, auth['user_id'], digest(request.cookies.get('wb_session', '')), time.time())

    @router.post('/sessions/revoke-others')
    async def revoke_others(body: RevokeOtherSessions, request: Request,
                            auth: dict = Depends(authorize), db=Depends(database)):
        # Reuse the same bounded password-guessing budget as ordinary login.
        # Neither the username nor a session identifier is accepted from the client.
        async with login_lock:
            timestamp = time.time()
            current_id = digest(request.cookies.get('wb_session', ''))
            session_summary(db, auth['user_id'], current_id, timestamp)
            user = db.get(User, auth['user_id'])
            if not user or not user.enabled:
                raise HTTPException(401, 'Войдите в приложение')
            if login_blocked(login_attempts, user.username, timestamp):
                raise HTTPException(429, 'Слишком много попыток. Повторите через 5 минут')
            try:
                PasswordHasher().verify(user.password_hash, body.current_password)
            except (VerificationError, InvalidHashError):
                record_failure(login_attempts, user.username, timestamp)
                raise HTTPException(401, 'Текущий пароль указан неверно') from None
            login_attempts.pop(user.username, None)
            # Delete only this user's other live sessions. The cookie used for
            # this request remains valid. No password, token or hash is returned.
            revoked = db.execute(delete(LoginSession).where(
                LoginSession.user_id == user.id, LoginSession.id != current_id,
                LoginSession.expires > timestamp)).rowcount
            db.commit()
            request.state.activity_details = {'event': 'sessions_revoked', 'revoked_count': revoked}
            return {**session_summary(db, user.id, current_id, time.time()), 'revoked_count': revoked}

    return router
