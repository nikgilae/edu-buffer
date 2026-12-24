"""Local drafts and immutable handoff snapshots. No Edu write calls."""

import hashlib
import json
from uuid import uuid4

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from psycopg.types.json import Jsonb

from app.integrations.edu.sync import read_journal
from app.storage.catalog import visible_lessons, visible_modules, visible_plan


class Problem(Exception):
    def __init__(self, status, code, message, **details):
        self.status = status
        self.detail = {"code": code, "message": message, **details}


def fingerprint(value):
    return hashlib.sha256(json.dumps(jsonable_encoder(value), ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def authorized_lesson(conn, user, lesson_id):
    lessons = visible_lessons(conn, user, lesson_id)
    if not lessons:
        raise HTTPException(404, "Занятие не найдено")
    lesson = lessons[0]
    if lesson["source_context"]:
        conn.execute("SELECT pg_advisory_xact_lock_shared(hashtextextended(%s, 0))", (lesson["source_context"],))
        lessons = visible_lessons(conn, user, lesson_id)
        if not lessons:
            raise HTTPException(404, "Занятие не найдено")
        lesson = lessons[0]
    return lesson


def base_data(conn, user, kind, target, reload_source=False):
    if user["role"] != "teacher":
        raise HTTPException(403, "Черновики доступны преподавателю. Ответственный получает переданные версии.")
    if kind == "plan":
        module = next((m for m in visible_modules(conn, user) if m["id"] == target), None)
        if module is None:
            raise HTTPException(404, "Модуль не найден")
        if module["source_context"]:
            conn.execute("SELECT pg_advisory_xact_lock_shared(hashtextextended(%s, 0))", (module["source_context"],))
            module = next((m for m in visible_modules(conn, user) if m["id"] == target), None)
            if module is None:
                raise HTTPException(404, "Модуль не найден")
        lessons = [l for l in visible_lessons(conn, user) if l["module_id"] == target]
        rows = [{**jsonable_encoder(row), "row_id": row["plan_row_id"]} for row in visible_plan(conn, user, target, lessons)]
        return {
            "module_id": target, "lesson_id": None,
            "context": {"module_id": target, "module_name": module["name"], "external_module_id": module["external_id"]},
            "rows": rows, "token": fingerprint(rows), "available": bool(rows),
            "source_status": "ok", "source_message": None,
        }
    lesson = authorized_lesson(conn, user, target)
    result = read_journal(conn, lesson, reload=reload_source)
    data = result.get("data")
    usable = data is not None and data.get("attendance_column") is not None
    rows = [
        {"row_id": s["student_id"], "name": s["name"], "status": "unmarked"}
        for s in data["students"]
    ] if usable else []
    context = jsonable_encoder({
        "module_id": lesson["module_id"], "module_name": lesson["module_name"],
        "lesson_id": lesson["id"], "topic": lesson["topic"], "date": lesson["date"],
        "start_time": lesson["start_time"], "end_time": lesson["end_time"],
        "room": lesson["room"], "group_id": lesson["group_id"], "group_name": lesson["group_name"],
        "rasp_row_id": lesson["rasp_row_id"], "group_external_id": lesson["group_external_id"],
        "attendance_date_id": data["attendance_column"]["date_id"] if usable else None,
    })
    token = fingerprint([context["rasp_row_id"], context["group_external_id"], context["date"], context["start_time"], context["end_time"],
                         context["attendance_date_id"], sorted(row["row_id"] for row in rows)]) if usable else None
    return {
        "module_id": lesson["module_id"], "lesson_id": target, "context": context,
        "rows": rows, "token": token, "available": usable,
        "source_status": result["status"] if usable else "review",
        "source_message": result.get("error_message") or (None if usable else "Колонка посещаемости не определена. Требуется сверка."),
    }


def target_draft(conn, user, kind, base, lock=False):
    where = "module_id = %s" if kind == "plan" else "lesson_id = %s"
    target = base["module_id"] if kind == "plan" else base["lesson_id"]
    return conn.execute(
        f"SELECT * FROM work_drafts WHERE owner_id = %s AND kind = %s AND {where}" +
        (" FOR UPDATE" if lock else ""), (user["id"], kind, target),
    ).fetchone()


def latest_version(conn, draft):
    if not draft:
        return None
    return conn.execute(
        """SELECT v.id, v.version, v.revision, v.content, v.sent_at, a.display_name AS author
           FROM work_versions v JOIN accounts a ON a.id = v.author_id
           WHERE v.draft_id = %s ORDER BY v.version DESC LIMIT 1""", (draft["id"],)
    ).fetchone()


def editable(kind, row):
    if kind == "plan":
        return {"row_id": row["row_id"], "topic": row["topic"], "description": row["description"]}
    return {"row_id": row["row_id"], "status": row["status"]}


def make_view(kind, base, draft, last):
    payload = draft["payload"] if draft else {}
    saved_rows = payload.get("rows", [])
    archived = payload.get("archived", [])
    saved = {r["row_id"]: r for r in archived + saved_rows}
    current = base["rows"] if base["available"] else saved_rows if kind == "attendance" else []
    rows = [{**row, **editable(kind, saved[row["row_id"]])} if row["row_id"] in saved else row for row in current]
    ids = {r["row_id"] for r in current}
    old_ids = {r["row_id"] for r in saved_rows}
    source_changed = bool(draft and base["available"] and payload.get("source_token") != base["token"])
    removed = [r for r in saved.values() if r["row_id"] not in ids] if kind == "attendance" else []
    added = sorted((ids - old_ids) if source_changed else set(payload.get("review_added", [])))
    needs_review = bool(kind == "attendance" and (source_changed or payload.get("review_pending")))
    return {
        "kind": kind, "context": base["context"], "rows": rows,
        "revision": draft["revision"] if draft else 0,
        "updated_at": draft["updated_at"] if draft else None,
        "source_token": base["token"] or payload.get("source_token"),
        "source_available": base["available"], "source_status": base["source_status"],
        "source_message": base["source_message"],
        "needs_review": needs_review, "source_changed": source_changed,
        "removed": removed, "added": added,
        "latest_version": {k: last[k] for k in ("id", "version", "revision", "sent_at", "author")} if last else None,
    }


def view(conn, user, kind, target, reload_source=False):
    base = base_data(conn, user, kind, target, reload_source)
    draft = target_draft(conn, user, kind, base)
    return make_view(kind, base, draft, latest_version(conn, draft))


def validate_rows(kind, rows, proposed):
    expected = {row["row_id"]: row for row in rows}
    actual = {row.row_id: row for row in proposed}
    if len(actual) != len(proposed) or expected.keys() != actual.keys():
        raise Problem(422, "rows", "Строки должны соответствовать текущему назначению и составу.")
    normalized = []
    for row in rows:
        value = actual[row["row_id"]]
        if kind == "plan":
            if value.topic is None or value.description is None or value.status is not None:
                raise Problem(422, "fields", "Укажите тему и описание каждой строки плана.")
            normalized.append({**row, "topic": value.topic.strip(), "description": value.description.strip()})
        else:
            if value.status is None or value.topic is not None or value.description is not None:
                raise Problem(422, "fields", "Укажите состояние посещаемости каждого студента.")
            normalized.append({**row, "status": value.status})
    return normalized


def change(conn, user, kind, target, form, submit=False):
    # Source context locks are acquired before draft locks, including Next reads.
    base = base_data(conn, user, kind, target, reload_source=submit and kind == "attendance")
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"work:{kind}:{user['id']}:{target}",))
    draft = target_draft(conn, user, kind, base, lock=True)
    last = latest_version(conn, draft)
    current = make_view(kind, base, draft, last)
    if form.source_token != current["source_token"]:
        raise Problem(409, "source_changed", "Данные источника изменились. Сверьте текущий состав или план.", current=current)
    if not current["rows"]:
        raise Problem(422, "empty", "Нет доступных строк для сохранения.")
    proposed = validate_rows(kind, current["rows"], form.rows)
    unchanged = [editable(kind, row) for row in proposed] == [editable(kind, row) for row in current["rows"]]
    content = {"kind": kind, "context": base["context"], "rows": proposed, "source_token": current["source_token"]}
    if form.revision != current["revision"]:
        if submit and unchanged and last and last["content"] == content and not current["needs_review"] and base["available"] and base["source_status"] == "ok":
            return current
        raise Problem(409, "revision_conflict", "Черновик был изменён в другой вкладке. Сравните сохранённые и ваши данные.", current=current)
    pending_review = current["needs_review"] and not form.ack_review
    if submit:
        if not base["available"] or base["source_status"] != "ok":
            raise Problem(409, "source_unavailable", "Не удалось сверить исходные данные. Черновик можно сохранить, а передачу повторить после обновления.", current=current)
        if pending_review:
            raise Problem(409, "roster_review", "Состав группы изменился. Подтвердите сверку перед передачей.", current=current)
        missing = [{"row_id": r["row_id"], "label": r.get("name") or f"Строка {r['position']}"} for r in proposed
                   if (not r["topic"] if kind == "plan" else r["status"] == "unmarked")]
        if missing:
            raise Problem(422, "incomplete", f"Не заполнено строк: {len(missing)}", missing=missing)
    payload = {
        "rows": proposed, "archived": current["removed"], "source_token": current["source_token"],
        "review_pending": pending_review,
        "review_added": current["added"] if pending_review else [],
    }
    if draft is None:
        did = uuid4()
        draft = conn.execute(
            """INSERT INTO work_drafts(id,kind,owner_id,module_id,lesson_id,revision,payload)
               VALUES (%s,%s,%s,%s,%s,1,%s) RETURNING *""",
            (did, kind, user["id"], base["module_id"], base["lesson_id"], Jsonb(payload)),
        ).fetchone()
    elif draft["payload"] != payload:
        draft = conn.execute(
            """UPDATE work_drafts SET revision=revision+1, payload=%s, updated_at=now()
               WHERE id=%s RETURNING *""", (Jsonb(payload), draft["id"]),
        ).fetchone()
    if submit and (last is None or last["content"] != content):
        conn.execute(
            """INSERT INTO work_versions(id,draft_id,version,revision,content,author_id)
               VALUES (%s,%s,%s,%s,%s,%s)""",
            (uuid4(), draft["id"], last["version"] + 1 if last else 1,
             draft["revision"], Jsonb(content), user["id"]),
        )
        last = latest_version(conn, draft)
    return make_view(kind, base, draft, last)
