from datetime import datetime
from uuid import uuid4

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from psycopg.types.json import Jsonb

from app.config import MOSCOW
from app.storage.catalog import visible_lessons
from app.work.drafts import Problem, authorized_lesson


def snapshot(lesson):
    return jsonable_encoder({key: lesson[key] for key in (
        "id", "module_id", "module_name", "topic", "group_id", "group_name",
        "date", "start_time", "end_time", "starts_at", "ends_at", "room",
        "rasp_row_id", "plan_row_id",
    )})


def identity(source):
    return tuple(source[key] for key in ("id", "module_id", "group_id", "starts_at", "ends_at", "room", "rasp_row_id", "plan_row_id"))


def present(row, current):
    return {
        **row,
        "current_source": snapshot(current) if current else None,
        "requires_review": row["status"] == "pending" and (
            not current or identity(snapshot(current)) != identity(row["reviewed_source"])
        ),
        "proposed": {
            "date": row["proposed_start"].astimezone(MOSCOW).date(),
            "start_time": row["proposed_start"].astimezone(MOSCOW).strftime("%H:%M"),
            "end_time": row["proposed_end"].astimezone(MOSCOW).strftime("%H:%M"),
            "room": row["proposed_room"],
        },
    }


REQUEST_SELECT = """SELECT r.*, a.display_name AS author_name, d.display_name AS decided_by_name
                    FROM move_requests r JOIN accounts a ON a.id = r.author_id
                    LEFT JOIN accounts d ON d.id = r.decided_by"""


def requests(conn, user):
    current = {l["id"]: l for l in visible_lessons(conn, user)}
    if user["role"] == "responsible":
        rows = conn.execute(REQUEST_SELECT + " ORDER BY r.created_at DESC").fetchall()
    else:
        rows = conn.execute(REQUEST_SELECT + """
            WHERE r.author_id = %s AND EXISTS (
                SELECT 1 FROM assignments a WHERE a.account_id = r.author_id AND a.module_id = r.module_id
                AND (a.group_ids IS NULL OR r.original->>'group_id' = ANY(a.group_ids))
                AND (a.lesson_ids IS NULL OR r.lesson_id = ANY(a.lesson_ids))
            ) ORDER BY r.created_at DESC""", (user["id"],)).fetchall()
    return [present(row, current.get(row["lesson_id"])) for row in rows]


def current_request(conn, user, lesson_id):
    lesson = authorized_lesson(conn, user, lesson_id)
    own = [row for row in requests(conn, user) if row["lesson_id"] == lesson_id]
    return {"lesson": lesson, "source": snapshot(lesson), "request": next(iter(own), None)}


def lock_lesson(conn, lesson_id):
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", ("move:" + lesson_id,))


def create(conn, user, lesson_id, form):
    if user["role"] != "teacher":
        raise HTTPException(403, "Заявку создаёт преподаватель")
    lesson = authorized_lesson(conn, user, lesson_id)
    lock_lesson(conn, lesson_id)
    pending = conn.execute(REQUEST_SELECT + " WHERE r.lesson_id=%s AND r.status='pending'", (lesson_id,)).fetchone()
    if pending:
        if pending["author_id"] != user["id"]:
            raise Problem(409, "pending", "Для занятия уже существует открытая заявка.")
        return present(pending, lesson)
    if form.start_time.tzinfo or form.end_time.tzinfo or form.start_time.second or form.end_time.second or form.start_time.microsecond or form.end_time.microsecond:
        raise Problem(422, "time", "Укажите московское время с точностью до минуты.")
    proposed_start = datetime.combine(form.date, form.start_time, MOSCOW)
    proposed_end = datetime.combine(form.date, form.end_time, MOSCOW)
    room, reason = form.room.strip(), form.reason.strip()
    if proposed_end <= proposed_start:
        raise Problem(422, "time", "Время окончания должно быть позже начала.")
    if not room or not reason:
        raise Problem(422, "required", "Укажите аудиторию и причину переноса.")
    if (proposed_start, proposed_end, room) == (lesson["starts_at"], lesson["ends_at"], lesson["room"]):
        raise Problem(422, "unchanged", "Измените дату, время или аудиторию.")
    original = snapshot(lesson)
    if form.original != original:
        raise Problem(409, "source_changed", "Исходное занятие изменилось. Проверьте актуальные дату, время и аудиторию.", current=original)
    request_id = uuid4()
    conn.execute(
        """INSERT INTO move_requests(id,lesson_id,module_id,author_id,original,reviewed_source,
           proposed_start,proposed_end,proposed_room,reason) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (request_id, lesson_id, lesson["module_id"], user["id"], Jsonb(original), Jsonb(original),
         proposed_start, proposed_end, room, reason),
    )
    return present(conn.execute(REQUEST_SELECT + " WHERE r.id=%s", (request_id,)).fetchone(), lesson)


def decide(conn, user, request_id, form, reconcile=False):
    if user["role"] != "responsible":
        raise HTTPException(403, "Решение принимает ответственный")
    initial = conn.execute("SELECT lesson_id FROM move_requests WHERE id=%s", (request_id,)).fetchone()
    if not initial:
        raise HTTPException(404, "Заявка не найдена")
    lesson = authorized_lesson(conn, user, initial["lesson_id"])
    lock_lesson(conn, initial["lesson_id"])
    row = conn.execute(REQUEST_SELECT + " WHERE r.id=%s FOR UPDATE OF r", (request_id,)).fetchone()
    if row["status"] != "pending":
        if not reconcile and row["status"] == form.status and row["comment"] == form.comment.strip():
            return present(row, lesson)
        raise Problem(409, "decided", "По заявке уже принято решение.", current=present(row, lesson))
    fresh = snapshot(lesson)
    if reconcile:
        if form.source != fresh:
            raise Problem(409, "source_changed", "Исходное занятие снова изменилось. Повторите сверку.", current=present(row, lesson))
        conn.execute("UPDATE move_requests SET reviewed_source=%s WHERE id=%s", (Jsonb(fresh), request_id))
    else:
        if identity(fresh) != identity(row["reviewed_source"]):
            raise Problem(409, "review", "Исходное занятие изменилось. Сначала подтвердите сверку.", current=present(row, lesson))
        if not form.comment.strip():
            raise Problem(422, "comment", "Оставьте комментарий к решению.")
        conn.execute(
            "UPDATE move_requests SET status=%s,comment=%s,decided_by=%s,decided_at=now() WHERE id=%s",
            (form.status, form.comment.strip(), user["id"], request_id),
        )
    return present(conn.execute(REQUEST_SELECT + " WHERE r.id=%s", (request_id,)).fetchone(), lesson)
