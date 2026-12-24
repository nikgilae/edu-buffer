from typing import Annotated

from fastapi import Cookie, Depends, HTTPException
from psycopg import Connection

from app.config import COOKIE_NAME, READ_SOURCE, display_now
from app.domain.security import session_hash
from app.storage.database import db

Db = Annotated[Connection, Depends(db, scope="function")]


def current_user(conn: Db, token: Annotated[str | None, Cookie(alias=COOKIE_NAME)] = None) -> dict:
    if not token:
        raise HTTPException(401, "Требуется вход")
    user = conn.execute(
        """SELECT a.id, a.login, a.display_name, a.role, a.expires_at
           FROM sessions s JOIN accounts a ON a.id = s.account_id
           WHERE s.token_hash = %s AND s.expires_at > now()
             AND a.expires_at > now() AND a.revoked_at IS NULL
           FOR SHARE OF a""",
        (session_hash(token),),
    ).fetchone()
    if user is None:
        raise HTTPException(401, "Доступ завершён. Обратитесь к Даниилу.")
    return {**user, "read_source": READ_SOURCE, "calendar_today": display_now().date()}


User = Annotated[dict, Depends(current_user)]


def responsible(user: User) -> dict:
    if user["role"] != "responsible":
        raise HTTPException(403, "Недостаточно прав")
    return user


Responsible = Annotated[dict, Depends(responsible)]
