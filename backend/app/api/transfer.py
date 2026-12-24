from typing import Literal
from uuid import UUID

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from app.api.dependencies import Db, Responsible
from app.transfer import service

router = APIRouter(prefix="/transfer", tags=["transfer"])


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Binding(Input):
    user_id: str = Field(pattern=r"^[0-9]{1,30}$")
    teacher_id: str = Field(pattern=r"^[0-9]{1,30}$")
    reason: str = Field(min_length=1, max_length=2000)


class Prepare(Input):
    key: str = Field(min_length=1, max_length=400)
    token: str = Field(pattern=r"^[a-f0-9]{64}$")


class Send(Input):
    mode: Literal["success", "error", "timeout", "timeout_unapplied", "timeout_unknown", "partial", "conflict"]
    row_ids: list[UUID] = Field(default_factory=list, max_length=2000)


class Resolve(Input):
    decision: Literal["retry_local", "manual_transfer", "accept_source"]
    reason: str = Field(min_length=1, max_length=2000)
    reference: str = Field(default="", max_length=500)


class Close(Input):
    reason: str = Field(min_length=1, max_length=2000)


@router.get("/accounts")
def accounts(conn: Db, user: Responsible):
    return conn.execute(
        """SELECT a.id,a.login,a.display_name,a.revoked_at,a.expires_at,p.closed_at,p.external_teacher_id,
           array(SELECT m.name FROM assignments ass JOIN modules m ON m.id=ass.module_id WHERE ass.account_id=a.id) AS modules
           FROM accounts a LEFT JOIN transfer_profiles p ON p.account_id=a.id
           WHERE a.role='teacher' ORDER BY a.created_at DESC"""
    ).fetchall()


@router.get("/accounts/{account_id}")
def dashboard(account_id: UUID, conn: Db, user: Responsible, reload_source: bool = False):
    return service.dashboard(conn, account_id, reload_source)


@router.put("/accounts/{account_id}/profile")
def bind(account_id: UUID, form: Binding, conn: Db, user: Responsible):
    return service.bind(conn, account_id, user, form)


@router.post("/accounts/{account_id}/jobs")
def prepare(account_id: UUID, form: Prepare, conn: Db, user: Responsible):
    return service.prepare(conn, account_id, user, form)


@router.post("/accounts/{account_id}/jobs/{job_id}/send")
def send(account_id: UUID, job_id: UUID, form: Send, conn: Db, user: Responsible):
    return service.send(conn, account_id, job_id, user, form)


@router.post("/accounts/{account_id}/jobs/{job_id}/verify")
def verify(account_id: UUID, job_id: UUID, conn: Db, user: Responsible):
    return service.verify(conn, account_id, job_id, user)


@router.post("/accounts/{account_id}/jobs/{job_id}/rows/{row_id}/resolve")
def resolve(account_id: UUID, job_id: UUID, row_id: UUID, form: Resolve, conn: Db, user: Responsible):
    return service.resolve(conn, account_id, job_id, row_id, user, form)


@router.post("/accounts/{account_id}/close")
def close(account_id: UUID, form: Close, conn: Db, user: Responsible):
    return service.close(conn, account_id, user, form.reason)


@router.get("/accounts/{account_id}/history")
def history(account_id: UUID, conn: Db, user: Responsible):
    service.account(conn, account_id)
    return conn.execute(
        """SELECT h.*, a.display_name AS actor, j.kind,j.version_number,j.snapshot->>'label' AS label,
           r.row_key FROM transfer_audit h JOIN accounts a ON a.id=h.actor_id
           LEFT JOIN transfer_jobs j ON j.id=h.job_id LEFT JOIN transfer_rows r ON r.id=h.row_id
           WHERE h.account_id=%s ORDER BY h.created_at DESC,h.id DESC""", (account_id,)
    ).fetchall()
