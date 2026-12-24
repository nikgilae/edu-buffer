"""Persist successful source reads independently of local assignments and accounts."""

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date
from threading import Lock

from psycopg import Connection, sql
from psycopg.types.json import Jsonb

from app.config import ROOT
from app.integrations.edu.normalize import calendar_events, index_by, normalize_journal, normalize_module, records, text
from app.integrations.edu.reader import Context, EduReader, ReadError, context_for

_progress = {}
_progress_lock = Lock()
MAX_READ_WORKERS = 4


def update_progress(context, period, phase, completed=0, total=0):
    with _progress_lock:
        _progress[context] = {"period": period, "phase": phase, "completed": completed, "total": total}


def lock_refresh(conn, context, wait=True):
    # A separate lock serializes incoming snapshots without blocking work on the
    # previous successful snapshot while Edu requests are in progress.
    key = f"edu-refresh:{context}"
    if wait:
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (key,))
    elif not conn.execute("SELECT pg_try_advisory_xact_lock(hashtextextended(%s, 0)) AS acquired", (key,)).fetchone()["acquired"]:
        raise ReadError("busy", "Обновление данных Edu уже выполняется")


def parallel_reads(items, fetch, on_completed):
    results = {}
    with ThreadPoolExecutor(max_workers=MAX_READ_WORKERS) as executor:
        futures = {executor.submit(fetch, item): item for item in items}
        try:
            for future in as_completed(futures):
                results[futures[future]] = future.result()
                on_completed(len(results))
        except Exception:
            for future in futures:
                future.cancel()
            raise
    return results


def fixture_bindings(context: Context) -> dict:
    if context.key != "fixture:1:2026-2027":
        return {}
    return json.loads((ROOT / "fixtures/edu/local-bindings.json").read_text(encoding="utf-8"))


def local_id(context: Context, kind: str, external_id: str, bindings: dict) -> str:
    explicit = bindings.get(kind, {}).get(external_id)
    if explicit:
        return explicit
    digest = hashlib.sha256(f"{context.key}:{kind}:{external_id}".encode()).hexdigest()[:24]
    return f"edu-{kind}-{digest}"


def store_object(conn: Connection, table: str, row: dict, identity_column: str, allow_legacy: bool):
    existing = conn.execute(
        sql.SQL("SELECT * FROM {} WHERE id = %s").format(sql.Identifier(table)), (row["id"],)
    ).fetchone()
    if existing and not (
        (existing["source_context"] is None and allow_legacy)
        or (existing["source_context"] == row["source_context"] and existing[identity_column] == row[identity_column])
    ):
        raise ReadError("review", "Локальный объект уже связан с другим внешним ключом")
    if existing and "module_id" in row and existing["module_id"] != row["module_id"]:
        raise ReadError("review", "Внешняя строка переместилась в другой модуль. Требуется сверка.")
    columns = list(row)
    statement = sql.SQL("INSERT INTO {} ({}) VALUES ({}) ON CONFLICT (id) DO UPDATE SET {}").format(
        sql.Identifier(table), sql.SQL(", ").join(map(sql.Identifier, columns)),
        sql.SQL(", ").join(sql.Placeholder() for _ in columns),
        sql.SQL(", ").join(
            sql.SQL("{} = EXCLUDED.{}").format(sql.Identifier(column), sql.Identifier(column))
            for column in columns if column != "id"
        ),
    )
    conn.execute(statement, list(row.values()))


def refresh_state(conn: Connection, context: str, period: date) -> dict:
    state = conn.execute(
        """SELECT source_context, period, status, last_success_at, last_attempt_at,
                  error_code, error_message, settings, issues
           FROM edu_refreshes WHERE source_context = %s AND period = %s""",
        (context, period),
    ).fetchone() or {
        "source_context": context, "period": period, "status": "not_loaded",
        "last_success_at": None, "last_attempt_at": None, "error_code": None,
        "error_message": None, "settings": None, "issues": [],
    }
    with _progress_lock:
        progress = _progress.get(context)
        return {**state, "progress": dict(progress) if progress else None}


def lesson_local_id(conn, context, period, lesson, module_id, plan_id, group_id, bindings):
    existing = conn.execute(
        "SELECT id FROM lessons WHERE source_context=%s AND external_key=%s",
        (context.key, lesson["external_key"]),
    ).fetchone()
    if existing:
        return existing["id"]
    if lesson["rasp_row_id"]:
        # A previously ambiguous group event can be refined in place only when
        # all previously known keys and the time interval still agree.
        predecessors = conn.execute(
            """SELECT id FROM lessons WHERE source_context=%s AND source_period=%s AND module_id=%s
               AND group_id=%s AND plan_row_id=%s AND rasp_row_ids=%s AND rasp_row_id IS NULL
               AND starts_at=%s AND ends_at=%s AND external_key LIKE 'review:%%'""",
            (context.key, period, module_id, group_id, plan_id, lesson["rasp_row_ids"],
             lesson["starts_at"], lesson["ends_at"]),
        ).fetchall()
        if len(predecessors) == 1:
            lid = predecessors[0]["id"]
            conn.execute("UPDATE lessons SET external_key=%s WHERE id=%s", (lesson["external_key"], lid))
            return lid
    return local_id(context, "lesson", lesson["external_key"], bindings)


def _store_snapshot(conn, context, period, modules, lessons, issues, settings):
    bindings = fixture_bindings(context)
    now = conn.execute("SELECT clock_timestamp() AS time").fetchone()["time"]
    semester = "Осень 2026" if context.key == "fixture:1:2026-2027" else "Семестр уточняется"
    conn.execute("UPDATE modules SET catalog_active = false WHERE source_context = %s", (context.key,))
    conn.execute(
        "UPDATE lessons SET calendar_active = false WHERE source_context = %s AND source_period = %s",
        (context.key, period),
    )
    # Bind the original demo IDs explicitly; other source contexts use their own IDs.
    module_lookup, plan_lookup = {}, {}
    for module in modules:
        external = module["external_id"]
        mid = local_id(context, "module", external, bindings)
        module_lookup[external] = mid
        store_object(conn, "modules", {
            "id": mid, "source_context": context.key, "external_id": external,
            "external_version": module["external_version"], "synced_at": now, "catalog_active": True,
            "name": module["name"], "annotation": module["annotation"],
            "academic_year": context.year.replace("-", "–"), "semester": semester,
            "education_space": module["education_space"],
        }, "external_id", external in bindings.get("module", {}))
        conn.execute(
            """UPDATE plan_rows SET source_active = false
               WHERE module_id = %s AND (source_context = %s OR (source_context IS NULL AND id = ANY(%s)))""",
            (mid, context.key, list(bindings.get("plan", {}).values())),
        )
        for plan in module["plan"]:
            pid = local_id(context, "plan", external + ":" + plan["external_id"], {}) if plan["external_id"] not in bindings.get("plan", {}) else bindings["plan"][plan["external_id"]]
            plan_lookup[external, plan["external_id"]] = pid
            store_object(conn, "plan_rows", {
                "id": pid, "module_id": mid, "source_context": context.key,
                **plan, "source_active": True,
            }, "external_id", plan["external_id"] in bindings.get("plan", {}))
    for lesson in lessons:
        mid = module_lookup[lesson["module_external_id"]]
        pid = plan_lookup[lesson["module_external_id"], lesson["plan_external_id"]]
        group_id = lesson["group_external_id"]
        gid = local_id(context, "group", group_id, bindings)
        store_object(conn, "groups", {
            "id": gid, "name": lesson["group_name"], "source_context": context.key, "external_id": group_id,
        }, "external_id", group_id in bindings.get("group", {}))
        conn.execute("INSERT INTO module_groups(module_id, group_id) VALUES (%s, %s) ON CONFLICT DO NOTHING", (mid, gid))
        external = lesson["external_key"]
        lid = lesson_local_id(conn, context, period, lesson, mid, pid, gid, bindings)
        teacher_id = local_id(context, "teacher", lesson["external_teacher_id"], bindings) if lesson["external_teacher_id"] else f"review-{lid}"
        store_object(conn, "lessons", {
            "id": lid, "module_id": mid, "group_id": gid, "plan_row_id": pid,
            "source_context": context.key, "external_key": external,
            "rasp_row_id": lesson["rasp_row_id"], "rasp_row_ids": lesson["rasp_row_ids"],
            "external_teacher_id": lesson["external_teacher_id"], "teacher_id": teacher_id,
            "teacher_name": lesson["teacher_name"], "starts_at": lesson["starts_at"],
            "ends_at": lesson["ends_at"], "room": lesson["room"], "source_period": period,
            "calendar_title": lesson["calendar_title"], "calendar_theme": lesson["calendar_theme"],
            "calendar_active": True, "review_reason": lesson["review_reason"], "synced_at": now,
        }, "external_key", external in bindings.get("lesson", {}))
    missing = conn.execute(
        """SELECT old.external_key, old.module_id,
                  EXISTS (SELECT 1 FROM lessons current WHERE current.calendar_active AND current.rasp_row_id IS NOT NULL
                          AND old.rasp_row_id IS NULL AND current.source_context=old.source_context
                          AND current.source_period=old.source_period AND current.module_id=old.module_id
                          AND current.group_id=old.group_id AND current.plan_row_id=old.plan_row_id
                          AND current.starts_at=old.starts_at AND current.ends_at=old.ends_at
                          AND current.rasp_row_ids=old.rasp_row_ids) AS resolved,
                  (EXISTS (SELECT 1 FROM assignments a WHERE old.id = ANY(a.lesson_ids))
                   OR EXISTS (SELECT 1 FROM work_drafts d WHERE d.lesson_id=old.id)
                   OR EXISTS (SELECT 1 FROM move_requests m WHERE m.lesson_id=old.id)
                   OR EXISTS (SELECT 1 FROM edu_journals j WHERE j.lesson_id=old.id)) AS referenced
           FROM lessons old WHERE old.source_context=%s AND old.source_period=%s AND NOT old.calendar_active""",
        (context.key, period),
    ).fetchall()
    for item in missing:
        if item["resolved"] and not item["referenced"]:
            continue
        reason = "Ранее неоднозначная строка уточнена. Требуется сверка локальных данных" if item["resolved"] else "Ранее сохранённая строка отсутствует в новой выдаче"
        issues.append({"module_id": item["module_id"], "reason": reason, "external_key": item["external_key"]})
    conn.execute(
        """INSERT INTO edu_refreshes(source_context, period, status, last_success_at, last_attempt_at, settings, issues)
           VALUES (%s, %s, 'ok', %s, %s, %s, %s)
           ON CONFLICT (source_context, period) DO UPDATE SET
           status='ok', last_success_at=EXCLUDED.last_success_at,
           last_attempt_at=EXCLUDED.last_attempt_at, settings=EXCLUDED.settings,
           issues=EXCLUDED.issues, error_code=NULL, error_message=NULL""",
        (context.key, period, now, now, Jsonb(settings), Jsonb(issues)),
    )


def refresh(conn: Connection, period: date, kind: str | None = None, reader: EduReader | None = None, wait=True):
    period = period.replace(day=1)
    context = reader.context if reader is not None else context_for(period, kind)
    # Serialize across months of this academic context: module plan and catalog are shared.
    lock_refresh(conn, context.key, wait)
    parallel = reader is None and context.kind == "edu"
    update_progress(context.key, period, "settings")
    try:
        with conn.transaction():
            reader = reader or EduReader(context)
            settings = reader.settings()
            records(settings, "timeTables")
            courses = settings.get("courses")
            if not isinstance(courses, list) or any(type(course) is not int for course in courses):
                raise ReadError("contract", "Edu вернул некорректный список курсов")
            types = {identifier: text(item.get("label"), f"Тип встречи {identifier}") for identifier, item in
                     index_by(records(reader.types(), "lessonsTypes"), "id").items()}
            catalog = index_by(records(reader.catalog(), "list"), "id")
            update_progress(context.key, period, "modules", 0, len(catalog))

            def read_module(identifier):
                module_reader = EduReader(context) if parallel else reader
                return normalize_module(catalog[identifier], module_reader.module(identifier),
                                        module_reader.versions(identifier), types, context)

            if parallel:
                by_id = parallel_reads(catalog, read_module,
                                       lambda count: update_progress(context.key, period, "modules", count, len(catalog)))
                modules = [by_id[identifier] for identifier in catalog]
            else:
                modules = []
                for identifier in catalog:
                    modules.append(read_module(identifier))
                    update_progress(context.key, period, "modules", len(modules), len(catalog))
            update_progress(context.key, period, "calendar")
            calendar = reader.calendar(period)
            lessons, issues = calendar_events(calendar, modules, context, period)
            if parallel:
                groups = sorted({lesson["group_external_id"] for lesson in lessons
                                 if not lesson["rasp_row_id"] or not lesson["external_teacher_id"]})
                update_progress(context.key, period, "groups", 0, len(groups))

                def read_group(group_id):
                    try:
                        return records(EduReader(context).group_schedule(group_id), "rasp"), None
                    except ReadError as error:
                        return None, error.code

                group_results = parallel_reads(groups, read_group,
                                               lambda count: update_progress(context.key, period, "groups", count, len(groups)))
                schedules = {group_id: rows for group_id, (rows, error) in group_results.items() if error is None}
                lessons, issues = calendar_events(calendar, modules, context, period, schedules)
                issues.extend({"group_external_id": group_id, "reason": "Не удалось уточнить расписание группы", "error_code": error}
                              for group_id, (_, error) in group_results.items() if error)
            update_progress(context.key, period, "saving")
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (context.key,))
            _store_snapshot(conn, context, period, modules, lessons, issues, settings)
    except ReadError as error:
        conn.execute(
            """INSERT INTO edu_refreshes(source_context, period, status, error_code, error_message)
               VALUES (%s, %s, 'error', %s, %s)
               ON CONFLICT (source_context, period) DO UPDATE SET status='error',
               last_attempt_at=now(), error_code=EXCLUDED.error_code, error_message=EXCLUDED.error_message""",
            (context.key, period, error.code, error.message),
        )
    finally:
        with _progress_lock:
            _progress.pop(context.key, None)
    return refresh_state(conn, context.key, period)


def _journal_identity(lesson):
    return "|".join(str(lesson[field]) for field in (
        "source_context", "rasp_row_id", "group_external_id", "date", "plan_external_id", "external_teacher_id",
    ))


def read_journal(conn: Connection, lesson: dict, reload: bool = False, reader: EduReader | None = None):
    if not lesson["source_context"] or not lesson["rasp_row_id"] or lesson["review_reason"]:
        return {
            "status": "review", "error_code": "review",
            "error_message": lesson["review_reason"] or "Для занятия ещё не установлена строка Edu",
            "rasp_row_ids": lesson["rasp_row_ids"], "rasp_row_id": lesson["rasp_row_id"],
            "data": None, "last_success_at": None, "last_attempt_at": None,
        }
    identity = _journal_identity(lesson)
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"journal:{lesson['id']}",))
    cached = conn.execute("SELECT * FROM edu_journals WHERE lesson_id = %s", (lesson["id"],)).fetchone()
    valid_cache = cached is not None and cached["identity"] == identity
    if valid_cache and not reload and cached["data"] is not None:
        return cached
    try:
        reader = reader or EduReader(Context.from_key(lesson["source_context"]))
        if reader.context.key != lesson["source_context"]:
            raise ReadError("review", "Источник журнала не соответствует занятию")
        journal = normalize_journal(reader.journal(lesson["rasp_row_id"]), lesson["group_external_id"], lesson["date"])
        data, status, error_code, error_message = Jsonb(journal), "ok", None, None
    except ReadError as error:
        data, status, error_code, error_message = None, "review" if error.code == "review" else "error", error.code, error.message
    if status == "ok":
        conn.execute(
            """INSERT INTO edu_journals(lesson_id, identity, rasp_row_id, data, status, last_success_at)
               VALUES (%s, %s, %s, %s, 'ok', now())
               ON CONFLICT (lesson_id) DO UPDATE SET identity=EXCLUDED.identity, rasp_row_id=EXCLUDED.rasp_row_id,
               data=EXCLUDED.data, status='ok', last_success_at=now(), last_attempt_at=now(),
               error_code=NULL, error_message=NULL""",
            (lesson["id"], identity, lesson["rasp_row_id"], data),
        )
    elif valid_cache:
        conn.execute(
            "UPDATE edu_journals SET status=%s, error_code=%s, error_message=%s, last_attempt_at=now() WHERE lesson_id=%s",
            (status, error_code, error_message, lesson["id"]),
        )
    else:
        # Retain the old snapshot if the pair identity changed. It is no longer
        # eligible for display under the new group/date context.
        return {
            "status": status, "error_code": error_code, "error_message": error_message,
            "rasp_row_id": lesson["rasp_row_id"], "data": None, "last_success_at": None,
            "last_attempt_at": conn.execute("SELECT clock_timestamp() AS time").fetchone()["time"],
        }
    return conn.execute("SELECT * FROM edu_journals WHERE lesson_id = %s", (lesson["id"],)).fetchone()
