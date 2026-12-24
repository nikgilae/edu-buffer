from datetime import date, datetime, time, timedelta
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException
from psycopg.errors import UniqueViolation
from pydantic import BaseModel, ConfigDict, Field

from app.api.dependencies import Db, Responsible
from app.config import MOSCOW
from app.domain.security import hash_password
from app.storage.catalog import module_catalog, visible_lessons

router = APIRouter(prefix="/admin", tags=["access"])


class NewAccount(BaseModel):
    model_config = ConfigDict(extra="forbid")

    display_name: str = Field(min_length=2, max_length=100)
    login: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._-]{2,63}$")
    password: str = Field(min_length=8, max_length=128)
    expires_on: date
    module_id: str
    group_ids: list[str] | None = Field(default=None, min_length=1)
    lesson_ids: list[str] | None = Field(default=None, min_length=1)


@router.get("/catalog")
def catalog(conn: Db, user: Responsible):
    lessons = visible_lessons(conn, user)
    return [
        {**module, "lessons": [
            lesson for lesson in lessons if lesson["module_id"] == module["id"]
        ]}
        for module in module_catalog(conn, user) if module["catalog_active"]
    ]


@router.get("/accounts")
def accounts(conn: Db, user: Responsible):
    return conn.execute(
        """SELECT a.id, a.login, a.display_name, a.expires_at, a.revoked_at,
                  a.created_at, ass.module_id, m.name AS module_name,
                  ass.group_ids, ass.lesson_ids,
                  CASE WHEN a.revoked_at IS NOT NULL THEN 'revoked'
                       WHEN a.expires_at <= now() THEN 'expired' ELSE 'active' END AS status
           FROM accounts a LEFT JOIN assignments ass ON ass.account_id = a.id
           LEFT JOIN modules m ON m.id = ass.module_id
           WHERE a.role = 'teacher' ORDER BY a.created_at DESC, a.login"""
    ).fetchall()


@router.post("/accounts", status_code=201)
def create_account(form: NewAccount, conn: Db, user: Responsible):
    if len(form.display_name.strip()) < 2:
        raise HTTPException(422, "Укажите имя преподавателя")
    if form.expires_on < datetime.now(MOSCOW).date() or form.expires_on.year > 2100:
        raise HTTPException(422, "Выберите действующий срок доступа")
    module = conn.execute("SELECT id FROM modules WHERE id = %s AND catalog_active", (form.module_id,)).fetchone()
    if module is None:
        raise HTTPException(422, "Модуль не найден")
    groups = {
        row["group_id"] for row in conn.execute(
            "SELECT group_id FROM module_groups WHERE module_id = %s", (form.module_id,)
        ).fetchall()
    }
    lessons = {
        row["id"]: row["group_id"] for row in conn.execute(
            "SELECT id, group_id FROM lessons WHERE module_id = %s AND calendar_active", (form.module_id,)
        ).fetchall()
    }
    group_ids = sorted(set(form.group_ids)) if form.group_ids else None
    lesson_ids = sorted(set(form.lesson_ids)) if form.lesson_ids else None
    if group_ids and not set(group_ids) <= groups:
        raise HTTPException(422, "Группы должны принадлежать выбранному модулю")
    if lesson_ids and (
        not set(lesson_ids) <= lessons.keys()
        or (group_ids and any(lessons[lesson_id] not in group_ids for lesson_id in lesson_ids))
    ):
        raise HTTPException(422, "Занятия должны принадлежать выбранному модулю и группам")
    expires = datetime.combine(form.expires_on + timedelta(days=1), time.min, tzinfo=MOSCOW)
    account_id = uuid4()
    try:
        conn.execute(
            """INSERT INTO accounts (id, login, display_name, password_hash, role, expires_at)
               VALUES (%s, %s, %s, %s, 'teacher', %s)""",
            (account_id, form.login.lower(), form.display_name.strip(), hash_password(form.password), expires),
        )
        conn.execute(
            """INSERT INTO assignments(account_id, module_id, group_ids, lesson_ids)
               VALUES (%s, %s, %s, %s)""",
            (account_id, form.module_id, group_ids, lesson_ids),
        )
    except UniqueViolation as exc:
        raise HTTPException(409, "Такой логин уже используется") from exc
    conn.execute("INSERT INTO access_audit(actor_id, account_id, action) VALUES (%s, %s, 'created')", (user["id"], account_id))
    return {"id": account_id, "login": form.login.lower(), "expires_at": expires}


@router.post("/accounts/{account_id}/revoke")
def revoke(account_id: UUID, conn: Db, user: Responsible):
    result = conn.execute(
        """UPDATE accounts SET revoked_at = COALESCE(revoked_at, now())
           WHERE id = %s AND role = 'teacher' RETURNING id""", (account_id,)
    ).fetchone()
    if result is None:
        raise HTTPException(404, "Учётная запись не найдена")
    conn.execute("DELETE FROM sessions WHERE account_id = %s", (account_id,))
    conn.execute("INSERT INTO access_audit(actor_id, account_id, action) VALUES (%s, %s, 'revoked')", (user["id"], account_id))
    return {"ok": True}


@router.get("/access-audit")
def audit(conn: Db, user: Responsible):
    return conn.execute("SELECT actor_id, operator_name, account_id, action, created_at FROM access_audit ORDER BY id DESC LIMIT 200").fetchall()
