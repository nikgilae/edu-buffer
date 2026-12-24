import secrets
from datetime import datetime, timedelta, timezone
from typing import Annotated
from threading import BoundedSemaphore

from fastapi import APIRouter, Cookie, HTTPException, Response
from pydantic import BaseModel, Field

from app.api.dependencies import Db, User
from app.config import COOKIE_NAME, SECURE_COOKIE, READ_SOURCE, display_now
from app.domain.security import reserve_login_attempt, session_hash, verify_password

router = APIRouter(prefix="/auth", tags=["auth"])
verification_slots = BoundedSemaphore(4)


class LoginRequest(BaseModel):
    login: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


@router.post("/login")
def login(form: LoginRequest, response: Response, conn: Db):
    username = form.login.strip().lower()
    key = reserve_login_attempt(conn, username)
    if key is None or not verification_slots.acquire(blocking=False):
        raise HTTPException(429, "Слишком много попыток входа. Повторите позже.", headers={"Retry-After": "300"})
    try:
        return authenticate(form, username, key, response, conn)
    finally:
        verification_slots.release()


def authenticate(form, username, key, response, conn):
    account = conn.execute(
        "SELECT * FROM accounts WHERE login = %s FOR UPDATE", (username,)
    ).fetchone()
    if not verify_password(form.password, account["password_hash"] if account else None):
        raise HTTPException(401, "Проверьте логин и пароль")
    now = datetime.now(timezone.utc)
    if account["revoked_at"] or account["expires_at"] <= now:
        raise HTTPException(403, "Доступ завершён. Обратитесь к Даниилу для продления.")
    conn.execute("DELETE FROM login_attempt_limits WHERE key = %s", (key,))
    token = secrets.token_urlsafe(32)
    expires = min(account["expires_at"], now + timedelta(hours=12))
    conn.execute("DELETE FROM sessions WHERE expires_at <= now() AND account_id = %s", (account["id"],))
    conn.execute(
        "INSERT INTO sessions(token_hash, account_id, expires_at) VALUES (%s, %s, %s)",
        (session_hash(token), account["id"], expires),
    )
    response.set_cookie(
        COOKIE_NAME, token, max_age=int((expires - now).total_seconds()),
        httponly=True, secure=SECURE_COOKIE, samesite="strict", path="/",
    )
    return {**{key: account[key] for key in ("id", "login", "display_name", "role", "expires_at")}, "read_source": READ_SOURCE, "calendar_today": display_now().date()}


@router.get("/me")
def me(user: User):
    return user


@router.post("/logout")
def logout(response: Response, conn: Db, token: Annotated[str | None, Cookie(alias=COOKIE_NAME)] = None):
    if token:
        conn.execute("DELETE FROM sessions WHERE token_hash = %s", (session_hash(token),))
    response.delete_cookie(COOKIE_NAME, path="/", secure=SECURE_COOKIE, httponly=True, samesite="strict")
    return {"ok": True}
