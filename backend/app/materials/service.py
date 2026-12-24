from datetime import datetime
from decimal import Decimal
from uuid import uuid4

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from psycopg.types.json import Jsonb

from app.config import MOSCOW
from app.integrations.edu.sync import read_journal
from app.storage.catalog import visible_modules, visible_groups, visible_lessons
from app.work import drafts


def module_scope(conn, user, module_id, write=False):
    if write and user["role"] != "teacher":
        raise HTTPException(403, "Изменения доступны преподавателю.")
    module = next((m for m in visible_modules(conn, user) if m["id"] == module_id), None)
    if not module:
        raise HTTPException(404, "Модуль не найден.")
    if module["source_context"]:
        conn.execute("SELECT pg_advisory_xact_lock_shared(hashtextextended(%s,0))", (module["source_context"],))
    if user["role"] == "teacher":
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (f"materials:{user['id']}:{module_id}",))
    return module


def group_ids(conn, user, module_id):
    return {group["id"] for group in visible_groups(conn, user, module_id)}


def item_scope(conn, user, item_id, kind, write=False, archived=False):
    item = conn.execute("SELECT * FROM materials WHERE id=%s AND kind=%s", (item_id, kind)).fetchone()
    if not item or (user["role"] == "teacher" and item["owner_id"] != user["id"]):
        raise HTTPException(404, "Материал не найден.")
    module_scope(conn, user, item["module_id"], write)
    item = conn.execute("SELECT * FROM materials WHERE id=%s", (item_id,)).fetchone()
    if item["archived"] and not archived:
        raise HTTPException(404, "Материал удалён из черновиков.")
    if kind == "event" and not set(item["payload"]["groups"]) <= group_ids(conn, user, item["module_id"]):
        raise HTTPException(404, "КМ недоступно в текущем назначении.")
    return item


def last_version(conn, item_id):
    return conn.execute(
        """SELECT id,version,revision,content,created_at FROM material_versions
           WHERE material_id=%s ORDER BY version DESC LIMIT 1""", (item_id,)
    ).fetchone()


def describe(conn, item):
    return {**item, "latest_version": last_version(conn, item["id"])}


def check_revision(item, revision):
    if revision != (item["revision"] if item else 0):
        current = jsonable_encoder(item)
        raise HTTPException(409, {"message": "Сохранённая версия изменилась. Сверьте данные и повторите.", "current": current})


def save_item(conn, user, module_id, kind, payload, item=None):
    if item and item["payload"] == payload:
        return item
    if item:
        return conn.execute(
            "UPDATE materials SET revision=revision+1,payload=%s,updated_at=now() WHERE id=%s RETURNING *",
            (Jsonb(payload), item["id"])
        ).fetchone()
    return conn.execute(
        """INSERT INTO materials(id,owner_id,module_id,kind,revision,payload) VALUES(%s,%s,%s,%s,1,%s) RETURNING *""",
        (uuid4(), user["id"], module_id, kind, Jsonb(payload))
    ).fetchone()


def record_version(conn, item, content, file_content=None):
    last = last_version(conn, item["id"])
    if last and last["content"] == content:
        return last
    return conn.execute(
        """INSERT INTO material_versions(id,material_id,version,revision,content,file_content)
           VALUES(%s,%s,%s,%s,%s,%s) RETURNING id,version,revision,content,created_at""",
        (uuid4(), item["id"], last["version"] + 1 if last else 1, item["revision"], Jsonb(content), file_content)
    ).fetchone()


def list_items(conn, user, module_id, kind):
    module_scope(conn, user, module_id)
    rows = conn.execute(
        """SELECT * FROM materials WHERE module_id=%s AND kind=%s AND NOT archived
           AND owner_id=%s ORDER BY updated_at DESC""", (module_id, kind, user["id"])
    ).fetchall()
    if kind == "event":
        allowed = group_ids(conn, user, module_id)
        rows = [row for row in rows if set(row["payload"]["groups"]) <= allowed]
    return [describe(conn, row) for row in rows]


def save_document(conn, user, module_id, title, doc_type, metadata, content, item_id=None, revision=0):
    module_scope(conn, user, module_id, True)
    item = item_scope(conn, user, item_id, "document", True) if item_id else None
    if item and item["module_id"] != module_id:
        raise HTTPException(404, "Документ не найден.")
    check_revision(item, revision)
    if not title.strip() or not doc_type.strip() or len(title) > 200 or len(doc_type) > 100:
        raise HTTPException(422, "Укажите название и тип документа.")
    payload = {"title": title.strip(), "type": doc_type.strip(), **metadata}
    item = save_item(conn, user, module_id, "document", payload, item)
    record_version(conn, item, payload, content)
    return describe(conn, item)


def save_event(conn, user, module_id, form, item_id=None):
    module_scope(conn, user, module_id, True)
    item = item_scope(conn, user, item_id, "event", True) if item_id else None
    if item and item["module_id"] != module_id:
        raise HTTPException(404, "КМ не найдено.")
    check_revision(item, form.revision)
    start, due = form.start, form.due
    if start.tzinfo is None or due.tzinfo is None or due <= start:
        raise HTTPException(422, "Срок сдачи должен быть позже начала. Укажите московское время.")
    if not form.title.strip() or not form.groups or len(set(form.groups)) != len(form.groups) or not set(form.groups) <= group_ids(conn, user, module_id):
        raise HTTPException(422, "Укажите название и разрешённые группы.")
    criteria = [{"name": c.name.strip(), "max": str(c.max.quantize(Decimal("0.01")))} for c in form.criteria]
    if not criteria or any(not c["name"] for c in criteria) or sum(c.max for c in form.criteria) != form.maximum:
        raise HTTPException(422, "Сумма положительных весов критериев должна равняться максимальному баллу.")
    if len({c["name"] for c in criteria}) != len(criteria):
        raise HTTPException(422, "Названия критериев должны различаться.")
    payload = {"title": form.title.strip(), "groups": sorted(form.groups),
               "start": start.astimezone(MOSCOW).isoformat(), "due": due.astimezone(MOSCOW).isoformat(),
               "maximum": str(form.maximum.quantize(Decimal("0.01"))), "criteria": criteria, "published": form.published}
    if item:
        old = item["payload"]
        graded = conn.execute("SELECT DISTINCT group_id FROM grade_entries WHERE event_id=%s", (item["id"],)).fetchall()
        if graded and (old["criteria"] != criteria or Decimal(old["maximum"]) != form.maximum or
                       not {r["group_id"] for r in graded} <= set(form.groups) or not form.published):
            raise HTTPException(409, "После оценивания шкала и оценённые группы защищены от изменения.")
        if old["published"] and not form.published:
            raise HTTPException(422, "Опубликованное КМ сохраняется опубликованным.")
    item = save_item(conn, user, module_id, "event", payload, item)
    record_version(conn, item, payload)
    return describe(conn, item)


def syllabus_dependencies(conn, user, module_id, document_id):
    plan = drafts.view(conn, user, "plan", module_id)
    document = None
    if document_id:
        try:
            item = item_scope(conn, user, document_id, "document")
            if item["module_id"] == module_id:
                document = {"id": str(item["id"]), "version": jsonable_encoder(last_version(conn, item["id"]))}
        except HTTPException as error:
            if error.status_code != 404:
                raise
    events = [{"id": str(e["id"]), "version": jsonable_encoder(e["latest_version"])}
              for e in list_items(conn, user, module_id, "event") if e["payload"]["published"]]
    events.sort(key=lambda e: e["id"])
    return {"plan": {"revision": plan["revision"], "source_token": plan["source_token"],
                     "version": jsonable_encoder(plan["latest_version"]), "rows": plan["rows"]},
            "document": document, "events": events}


def syllabus(conn, user, module_id):
    module_scope(conn, user, module_id, True)
    item = conn.execute("SELECT * FROM materials WHERE owner_id=%s AND module_id=%s AND kind='syllabus'",
                        (user["id"], module_id)).fetchone()
    payload = item["payload"] if item else {"goals": "", "outcomes": "", "process": "", "assessment": "", "document_id": None}
    dependencies = syllabus_dependencies(conn, user, module_id, payload.get("document_id"))
    last = last_version(conn, item["id"]) if item else None
    return {"revision": item["revision"] if item else 0, "payload": payload, "dependencies": dependencies,
            "token": drafts.fingerprint(dependencies), "latest_version": last,
            "needs_review": bool(last and last["content"]["dependency_token"] != drafts.fingerprint(dependencies))}


def save_syllabus(conn, user, module_id, form):
    current = syllabus(conn, user, module_id)
    payload = {key: getattr(form, key).strip() for key in ("goals", "outcomes", "process", "assessment")}
    payload["document_id"] = str(form.document_id) if form.document_id else None
    deps = syllabus_dependencies(conn, user, module_id, payload["document_id"])
    if payload["document_id"] and not deps["document"]:
        raise HTTPException(422, "Выберите доступный документ этого модуля.")
    token = drafts.fingerprint(deps)
    if current["revision"] != form.revision:
        last = current["latest_version"]
        if form.submit and payload == current["payload"] and last and last["content"]["dependency_token"] == token and form.dependency_token == token:
            if all(last["content"].get(key) == value for key, value in payload.items()):
                return current
        raise HTTPException(409, {"message": "Силлабус изменился. Сверьте редакции.", "current": jsonable_encoder(current)})
    if form.submit:
        if any(not payload[key] for key in ("goals", "outcomes", "process", "assessment")) or not deps["document"]:
            raise HTTPException(422, "Заполните все разделы и прикрепите документ.")
        if form.dependency_token != token:
            raise HTTPException(409, "Связанные материалы изменились. Обновите связи и подтвердите передачу.")
    item = conn.execute("SELECT * FROM materials WHERE owner_id=%s AND module_id=%s AND kind='syllabus'",
                        (user["id"], module_id)).fetchone()
    item = save_item(conn, user, module_id, "syllabus", payload, item)
    if form.submit:
        record_version(conn, item, {**payload, "dependencies": jsonable_encoder(deps), "dependency_token": token})
    return syllabus(conn, user, module_id)


def roster(conn, user, event, group_id):
    if group_id not in event["payload"]["groups"] or group_id not in group_ids(conn, user, event["module_id"]):
        raise HTTPException(404, "Группа не найдена.")
    if not event["payload"]["published"]:
        raise HTTPException(409, "Сначала опубликуйте КМ.")
    lessons = [l for l in visible_lessons(conn, user) if l["module_id"] == event["module_id"] and l["group_id"] == group_id]
    for lesson in reversed(lessons):
        result = read_journal(conn, lesson)
        if result["status"] == "ok" and result["data"] is not None:
            return {s["student_id"]: s["name"] for s in result["data"]["students"]}
    raise HTTPException(409, "Состав группы недоступен. Обновите источник Edu.")


def total(scores):
    return str(sum(Decimal(value) for value in scores)) if scores is not None and all(value is not None for value in scores) else None


def gradebook(conn, user, event_id, group_id):
    event = item_scope(conn, user, event_id, "event")
    source_message = None
    try:
        students = roster(conn, user, event, group_id)
    except HTTPException as error:
        if error.status_code != 409 or not event["payload"]["published"]:
            raise
        source_message = error.detail
        students = {}
    active = set(students)
    groups = visible_groups(conn, user, event["module_id"])
    group_name = next(g["name"] for g in groups if g["id"] == group_id)
    entries = conn.execute("SELECT * FROM grade_entries WHERE event_id=%s AND group_id=%s",
                           (event_id, group_id)).fetchall()
    saved = {entry["student_id"]: entry for entry in entries}
    for entry in entries:
        students.setdefault(entry["student_id"], entry["student_name"])
    return {"event": describe(conn, event), "group_id": group_id, "group_name": group_name, "source_message": source_message,
            "overdue": datetime.now(MOSCOW) > datetime.fromisoformat(event["payload"]["due"]),
            "students": [{"id": student_id, "name": name, "active": student_id in active, "revision": saved[student_id]["revision"] if student_id in saved else 0,
                          "scores": saved[student_id]["scores"] if student_id in saved else [None] * len(event["payload"]["criteria"]),
                          "total": total(saved[student_id]["scores"]) if student_id in saved else None}
                         for student_id, name in students.items()]}


def save_grade(conn, user, event_id, group_id, student_id, form):
    event = item_scope(conn, user, event_id, "event", True)
    students = roster(conn, user, event, group_id)
    if student_id not in students:
        raise HTTPException(404, "Студент не входит в текущий состав группы.")
    if form.event_revision != event["revision"]:
        raise HTTPException(409, "КМ изменилось. Обновите ведомость.")
    criteria = event["payload"]["criteria"]
    if len(form.scores) != len(criteria) or any(score is not None and (score < 0 or score > Decimal(c["max"])) for score, c in zip(form.scores, criteria)):
        raise HTTPException(422, "Проверьте баллы по каждому критерию.")
    scores = [str(score.quantize(Decimal("0.01"))) if score is not None else None for score in form.scores]
    entry = conn.execute("SELECT * FROM grade_entries WHERE event_id=%s AND student_id=%s FOR UPDATE",
                         (event_id, student_id)).fetchone()
    if entry and entry["group_id"] != group_id:
        raise HTTPException(409, "У студента уже есть оценка в другой группе. Требуется сверка.")
    check_revision(entry, form.revision)
    old = entry["scores"] if entry else None
    if old == scores or (not entry and all(score is None for score in scores)):
        return gradebook(conn, user, event_id, group_id)
    if entry and not form.reason.strip():
        raise HTTPException(422, "Укажите причину исправления оценки.")
    revision = entry["revision"] + 1 if entry else 1
    conn.execute(
        """INSERT INTO grade_entries(event_id,student_id,group_id,student_name,revision,scores)
           VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT(event_id,student_id) DO UPDATE
           SET revision=EXCLUDED.revision,scores=EXCLUDED.scores,updated_at=now(),student_name=EXCLUDED.student_name""",
        (event_id, student_id, group_id, students[student_id], revision, Jsonb(scores))
    )
    conn.execute(
        """INSERT INTO grade_history(id,event_id,student_id,revision,old_scores,new_scores,reason,author_id)
           VALUES(%s,%s,%s,%s,%s,%s,%s,%s)""",
        (uuid4(), event_id, student_id, revision, Jsonb(old) if old is not None else None, Jsonb(scores),
         form.reason.strip(), user["id"])
    )
    return gradebook(conn, user, event_id, group_id)
