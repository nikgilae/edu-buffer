from datetime import datetime
from decimal import Decimal
from typing import Annotated
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from app.api.dependencies import Db, Responsible, User
from app.materials import files, service

router = APIRouter(prefix="/materials", tags=["materials"])
Points = Annotated[Decimal, Field(ge=0, le=100000, max_digits=8, decimal_places=2)]
PositivePoints = Annotated[Decimal, Field(gt=0, le=100000, max_digits=8, decimal_places=2)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Criterion(Input):
    name: str = Field(min_length=1, max_length=200)
    max: PositivePoints


class EventForm(Input):
    revision: int = Field(ge=0)
    title: str = Field(max_length=200)
    groups: list[str] = Field(max_length=100)
    start: datetime
    due: datetime
    maximum: PositivePoints
    criteria: list[Criterion] = Field(min_length=1, max_length=30)
    published: bool = False


class SyllabusForm(Input):
    revision: int = Field(ge=0)
    goals: str = Field(max_length=10000)
    outcomes: str = Field(max_length=10000)
    process: str = Field(max_length=10000)
    assessment: str = Field(max_length=10000)
    document_id: UUID | None = None
    dependency_token: str | None = None
    submit: bool = False


class GradeForm(Input):
    revision: int = Field(ge=0)
    event_revision: int = Field(ge=1)
    scores: list[Points | None] = Field(max_length=30)
    reason: str = Field(default="", max_length=2000)


@router.get("/modules/{module_id}")
def module_materials(module_id: str, conn: Db, user: User):
    module = service.module_scope(conn, user, module_id, True)
    return {"module": module, "groups": service.visible_groups(conn, user, module_id),
            "documents": service.list_items(conn, user, module_id, "document"),
            "events": service.list_items(conn, user, module_id, "event"),
            "syllabus": service.syllabus(conn, user, module_id)}


@router.post("/modules/{module_id}/documents")
def document(module_id: str, conn: Db, user: User, title: str = Form(...),
             doc_type: str = Form(...), file: UploadFile = File(...),
             item_id: UUID | None = Form(None), revision: int = Form(0)):
    service.module_scope(conn, user, module_id, True)
    if item_id:
        service.item_scope(conn, user, item_id, "document", True)
    try:
        content = file.file.read(files.MAX_FILE + 1)
        metadata = files.validate_file(file.filename, content)
        return service.save_document(conn, user, module_id, title, doc_type, metadata, content, item_id, revision)
    finally:
        file.file.close()


@router.delete("/documents/{item_id}")
def remove_document(item_id: UUID, revision: int, conn: Db, user: User):
    item = service.item_scope(conn, user, item_id, "document", True)
    service.check_revision(item, revision)
    conn.execute("UPDATE materials SET archived=true,revision=revision+1,updated_at=now() WHERE id=%s", (item_id,))
    return {"removed": True}


@router.get("/files/{version_id}")
def download(version_id: UUID, conn: Db, user: User):
    version = conn.execute("SELECT material_id FROM material_versions WHERE id=%s AND file_content IS NOT NULL", (version_id,)).fetchone()
    if not version:
        raise HTTPException(404, "Файл не найден.")
    service.item_scope(conn, user, version["material_id"], "document", archived=True)
    file = conn.execute("SELECT content,file_content FROM material_versions WHERE id=%s", (version_id,)).fetchone()
    filename = quote(file["content"]["filename"], safe="")
    return Response(bytes(file["file_content"]), media_type=file["content"]["mime"],
                    headers={"Content-Disposition": "attachment; filename*=UTF-8''" + filename,
                             "X-Content-Type-Options": "nosniff"})


@router.get("/documents/{item_id}/versions")
def document_versions(item_id: UUID, conn: Db, user: User):
    service.item_scope(conn, user, item_id, "document", archived=True)
    return conn.execute("SELECT id,version,revision,content,created_at FROM material_versions WHERE material_id=%s ORDER BY version DESC", (item_id,)).fetchall()


@router.post("/modules/{module_id}/events")
def create_event(module_id: str, form: EventForm, conn: Db, user: User):
    return service.save_event(conn, user, module_id, form)


@router.put("/modules/{module_id}/events/{item_id}")
def update_event(module_id: str, item_id: UUID, form: EventForm, conn: Db, user: User):
    return service.save_event(conn, user, module_id, form, item_id)



@router.get("/events/{item_id}/versions")
def event_versions(item_id: UUID, conn: Db, user: User):
    service.item_scope(conn, user, item_id, "event")
    return conn.execute(
        "SELECT id,version,revision,content,created_at FROM material_versions WHERE material_id=%s ORDER BY version DESC",
        (item_id,)
    ).fetchall()


@router.put("/modules/{module_id}/syllabus")
def save_syllabus(module_id: str, form: SyllabusForm, conn: Db, user: User):
    return service.save_syllabus(conn, user, module_id, form)


@router.get("/events/{item_id}/groups/{group_id}")
def gradebook(item_id: UUID, group_id: str, conn: Db, user: User):
    return service.gradebook(conn, user, item_id, group_id)


@router.put("/events/{item_id}/groups/{group_id}/students/{student_id}")
def grade(item_id: UUID, group_id: str, student_id: str, form: GradeForm, conn: Db, user: User):
    return service.save_grade(conn, user, item_id, group_id, student_id, form)


@router.get("/events/{item_id}/groups/{group_id}/students/{student_id}/history")
def history(item_id: UUID, group_id: str, student_id: str, conn: Db, user: User):
    event = service.item_scope(conn, user, item_id, "event")
    if group_id not in event["payload"]["groups"] or group_id not in service.group_ids(conn, user, event["module_id"]):
        raise HTTPException(404, "Группа не найдена.")
    return conn.execute(
        """SELECT h.*, a.display_name AS author FROM grade_history h JOIN accounts a ON a.id=h.author_id
           JOIN grade_entries g ON g.event_id=h.event_id AND g.student_id=h.student_id
           WHERE h.event_id=%s AND g.group_id=%s AND h.student_id=%s ORDER BY h.revision DESC""",
        (item_id, group_id, student_id)
    ).fetchall()


@router.get("/received")
def received(conn: Db, user: Responsible):
    return conn.execute(
        """SELECT DISTINCT ON (m.id) v.id,v.material_id,v.version,v.content,v.created_at,m.kind,m.module_id,
           a.display_name AS author,mo.name AS module_name
           FROM materials m JOIN material_versions v ON v.material_id=m.id
           JOIN accounts a ON a.id=m.owner_id JOIN modules mo ON mo.id=m.module_id
           WHERE m.kind='syllabus' OR (m.kind='event' AND v.content->>'published'='true')
           OR (m.kind='document' AND NOT m.archived)
           ORDER BY m.id,v.version DESC"""
    ).fetchall()


@router.get("/received/{version_id}")
def received_version(version_id: UUID, conn: Db, user: Responsible):
    row = conn.execute(
        """SELECT v.id,v.material_id,v.version,v.content,v.created_at,m.kind,m.module_id,
           a.display_name AS author,mo.name AS module_name
           FROM material_versions v JOIN materials m ON m.id=v.material_id
           JOIN accounts a ON a.id=m.owner_id JOIN modules mo ON mo.id=m.module_id WHERE v.id=%s""", (version_id,)
    ).fetchone()
    if not row:
        raise HTTPException(404, "Версия не найдена.")
    return {**row, "groups": service.visible_groups(conn, user, row["module_id"])}
