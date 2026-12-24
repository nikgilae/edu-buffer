from datetime import date, time
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from app.api.dependencies import Db, User, Responsible
from app.work import drafts, excel, moves
from app.work.drafts import Problem

router = APIRouter(prefix="/work", tags=["local-work"])
Kind = Literal["plan", "attendance"]


class RowChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    row_id: str = Field(min_length=1, max_length=150)
    topic: str | None = Field(default=None, max_length=500)
    description: str | None = Field(default=None, max_length=4000)
    status: Literal["unmarked", "present", "absent"] | None = None


class DraftChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=0)
    source_token: str | None = None
    rows: list[RowChange] = Field(max_length=2000)
    ack_review: bool = False


class MoveCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    date: date
    start_time: time
    end_time: time
    room: str = Field(max_length=100)
    reason: str = Field(max_length=2000)
    original: dict


class MoveDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["approved", "rejected"]
    comment: str = Field(max_length=2000)


class Reconcile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: dict


def result(call):
    # Expected conflicts leave the draft intact but may have updated the local
    # source cache, so they are returned without rolling back that read.
    try:
        return call()
    except Problem as error:
        return JSONResponse({"detail": jsonable_encoder(error.detail)}, status_code=error.status)


@router.get("/drafts/{kind}/{target}")
def get_draft(kind: Kind, target: str, conn: Db, user: User, reload_source: bool = False):
    return drafts.view(conn, user, kind, target, reload_source)


@router.put("/drafts/{kind}/{target}")
def save_draft(kind: Kind, target: str, form: DraftChange, conn: Db, user: User):
    return result(lambda: drafts.change(conn, user, kind, target, form))


@router.post("/drafts/{kind}/{target}/submit")
def submit_draft(kind: Kind, target: str, form: DraftChange, conn: Db, user: User):
    return result(lambda: drafts.change(conn, user, kind, target, form, submit=True))


@router.post("/drafts/plan/{target}/preview")
def preview_plan(target: str, conn: Db, user: User, file: UploadFile = File(...)):
    current = drafts.view(conn, user, "plan", target)
    try:
        if not file.filename or not file.filename.lower().endswith(".xlsx"):
            raise Problem(422, "file_format", "Выберите файл XLSX.")
        return result(lambda: excel.preview(file.file.read(excel.MAX_FILE + 1), current))
    except Problem as error:
        return JSONResponse({"detail": error.detail}, status_code=error.status)
    finally:
        file.file.close()


@router.get("/moves")
def list_moves(conn: Db, user: User):
    return moves.requests(conn, user)


@router.get("/lessons/{lesson_id}/move")
def lesson_move(lesson_id: str, conn: Db, user: User):
    return moves.current_request(conn, user, lesson_id)


@router.post("/lessons/{lesson_id}/move")
def create_move(lesson_id: str, form: MoveCreate, conn: Db, user: User):
    return result(lambda: moves.create(conn, user, lesson_id, form))


@router.post("/moves/{request_id}/decision")
def decide_move(request_id: UUID, form: MoveDecision, conn: Db, user: Responsible):
    return result(lambda: moves.decide(conn, user, request_id, form))


@router.post("/moves/{request_id}/reconcile")
def reconcile_move(request_id: UUID, form: Reconcile, conn: Db, user: Responsible):
    return result(lambda: moves.decide(conn, user, request_id, form, reconcile=True))


@router.get("/received")
def received(conn: Db, user: Responsible):
    return conn.execute(
        """SELECT latest.*, a.display_name AS author FROM (
           SELECT DISTINCT ON (d.id) v.id, v.version, v.revision, v.sent_at, v.content, v.author_id, d.kind, d.id AS draft_id
           FROM work_versions v JOIN work_drafts d ON d.id=v.draft_id
           ORDER BY d.id, v.version DESC
           ) latest JOIN accounts a ON a.id=latest.author_id ORDER BY latest.sent_at DESC"""
    ).fetchall()


@router.get("/received/{version_id}")
def received_version(version_id: UUID, conn: Db, user: Responsible):
    version = conn.execute(
        """SELECT v.id,v.version,v.revision,v.sent_at,v.content,a.display_name AS author,d.kind
           FROM work_versions v JOIN accounts a ON a.id=v.author_id JOIN work_drafts d ON d.id=v.draft_id
           WHERE v.id=%s""", (version_id,)
    ).fetchone()
    if version is None:
        raise HTTPException(404, "Переданная версия не найдена")
    return version
