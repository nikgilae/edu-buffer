from uuid import uuid4

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from psycopg.types.json import Jsonb

from app.config import EDU_WRITE_ENABLED
from app.integrations.edu.reader import ReadError
from app.transfer.edu_write import EduExchange, document_digest, published_move
from app.storage.catalog import visible_modules, visible_lessons, visible_groups
from app.work.drafts import fingerprint
from app.transfer.catalog import Inventory
from app.transfer import simulator

DONE = {"simulated", "manual", "confirmed"}
SENDABLE = {"pending", "failed"}
OPEN_UNCERTAIN = {"unknown", "review", "conflict"}


def account(conn, account_id, lock=False):
    row = conn.execute("SELECT id,login,role,display_name,expires_at,revoked_at FROM accounts WHERE id=%s AND role='teacher'"
                       + (" FOR UPDATE" if lock else ""), (account_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Преподаватель не найден.")
    return row


def profile(conn, account_id):
    return conn.execute("SELECT * FROM transfer_profiles WHERE account_id=%s", (account_id,)).fetchone()


def recipient(binding):
    if binding is None:
        return None
    if binding["external_user_id"] and binding["external_teacher_id"]:
        # Preserve the opaque recipient key of jobs prepared before the change.
        return fingerprint([binding["source_context"], binding["external_user_id"], binding["external_teacher_id"]])
    return fingerprint([binding["source_context"], str(binding["account_id"])])


def audit(conn, owner, actor, action, detail, job_id=None, row_id=None):
    conn.execute(
        """INSERT INTO transfer_audit(id,account_id,job_id,row_id,actor_id,action,detail)
           VALUES(%s,%s,%s,%s,%s,%s,%s)""",
        (uuid4(), owner, job_id, row_id, actor["id"], action, Jsonb(jsonable_encoder(detail)))
    )


def assignment_options(conn, teacher):
    user = {"role": "teacher", "id": teacher["id"]}
    modules = visible_modules(conn, user)
    lessons = visible_lessons(conn, user)
    return {
        "modules": [{"id": m["id"], "name": m["name"], "external_id": m["external_id"], "context": m["source_context"],
                     "groups": visible_groups(conn, user, m["id"]),
                     "lesson_count": sum(l["module_id"] == m["id"] for l in lessons)} for m in modules],
    }


def assignment_context(options):
    contexts = {m["context"] for m in options["modules"]}
    return next(iter(contexts)) if len(contexts) == 1 and None not in contexts else None


def local_transition(conn, teacher, actor, create=True):
    owner = teacher["id"]
    current = profile(conn, owner)
    options = assignment_options(conn, teacher)
    context = assignment_context(options)
    if context is None or any(not m["external_id"] for m in options["modules"]):
        raise HTTPException(409, "Сверьте назначение модуля и образовательное пространство Edu.")
    if current:
        if current["closed_at"] or current["source_context"] != context:
            raise HTTPException(409, "Переход завершён или контекст назначения изменился.")
        return current
    if not create:
        return None
    result = conn.execute(
        """INSERT INTO transfer_profiles(account_id,source_context,confirmed_by,reason)
           VALUES(%s,%s,%s,%s) RETURNING *""",
        (owner, context, actor["id"], "Ответственный подтвердил сверку локального назначения")
    ).fetchone()
    audit(conn, owner, actor, "assignment", {"modules": options["modules"], "source_context": context})
    return result


def current_inventory(conn, teacher, binding, reload_source=False):
    # Source locks follow the account lock, matching authenticated local writes.
    contexts = sorted({m["source_context"] for m in visible_modules(conn, {"role":"teacher","id":teacher["id"]}) if m["source_context"]})
    for context in contexts:
        conn.execute("SELECT pg_advisory_xact_lock_shared(hashtextextended(%s,0))", (context,))
    return Inventory(conn, teacher, binding, reload_source).build()


def job_rows(conn, job_id):
    return conn.execute("SELECT * FROM transfer_rows WHERE job_id=%s ORDER BY row_key", (job_id,)).fetchall()


def job_complete(rows):
    return bool(rows) and all(r["status"] in DONE for r in rows)


def jobs(conn, owner):
    all_jobs = conn.execute("SELECT * FROM transfer_jobs WHERE account_id=%s ORDER BY created_at DESC,id", (owner,)).fetchall()
    return [{**j, "rows": job_rows(conn, j["id"])} for j in all_jobs]


def job_key(job):
    return job["snapshot"]["key"]


def same_job_scope(job, item):
    official_move = job["kind"] == "move" and (job["snapshot"].get("module", {}).get("context") or "").startswith("edu:")
    if job["method"] != "edu" and not official_move:
        return job["snapshot"]["token"] == item["token"]
    def structure(candidate):
        return {**{k: v for k, v in candidate.items() if k not in ("token", "rows", "method")},
                "rows": [{k: v for k, v in row.items() if k != "source"} for row in candidate["rows"]]}
    return structure(job["snapshot"]) == structure(item)


def dependency_issues(keys, current_items, indexed):
    def ready(key, visiting):
        item = current_items.get(key)
        job = indexed.get(key)
        return bool(
            key not in visiting and item and job and not item["issues"]
            and same_job_scope(job, item) and job_complete(job["rows"])
            and all(ready(needed, visiting | {key}) for needed in item["dependencies"])
        )

    return [key for key in keys if not ready(key, set())]


def dashboard(conn, owner, reload_source=False):
    teacher = account(conn, owner)
    binding = profile(conn, owner)
    items, blockers = current_inventory(conn, teacher, binding, reload_source)
    all_jobs = jobs(conn, owner)
    active_recipient = recipient(binding)
    indexed = {job_key(j): j for j in all_jobs if j["recipient"] == active_recipient}
    current_items = {i["key"]: i for i in items}
    unresolved = []
    prepared = []
    complete = 0
    for item in items:
        job = indexed.get(item["key"])
        blocked_by = dependency_issues(item["dependencies"], current_items, indexed)
        stale = bool(job and not same_job_scope(job, item))
        verification_issue = None
        if reload_source and job and job["method"] == "edu" and any(r["status"] == "confirmed" for r in job["rows"]):
            try:
                _, values = EduExchange(job, job["rows"]).read()
                if any(values[r["row_key"]] != r["expected"] for r in job["rows"] if r["status"] == "confirmed"):
                    verification_issue = "Ранее подтверждённые значения изменились. Проверьте результаты Edu."
            except (ReadError, KeyError, TypeError, ValueError):
                verification_issue = "Не удалось проверить ранее подтверждённые значения Edu."
        done = bool(job and job_complete(job["rows"]) and not item["issues"] and not blocked_by and not stale and not verification_issue)
        if done:
            complete += 1
        else:
            reasons = item["issues"] + (["Не завершены связанные версии."] if blocked_by else [])
            if stale:
                reasons.append("Сверенные данные изменились. Подтвердите повторную сверку.")
            if verification_issue:
                reasons.append(verification_issue)
            if not reasons:
                reasons = [r["message"] or r["status"] for r in job["rows"] if r["status"] not in DONE] if job else ["Задание ещё не подготовлено."]
            unresolved.append({"label": item["label"], "message": " · ".join(dict.fromkeys(reasons))})
        prepared.append({**item, "job": job, "dependency_issues": blocked_by, "complete": done, "stale": stale, "verification_issue": verification_issue})
    old_jobs = [j for j in all_jobs if j["recipient"] != active_recipient or job_key(j) not in current_items]
    for job in old_jobs:
        if any(r["status"] in OPEN_UNCERTAIN for r in job["rows"]):
            unresolved.append({"label": job["snapshot"]["label"], "message": f"Не определён результат прежней версии v{job['version_number']}."})
    remaining = blockers + unresolved
    options = assignment_options(conn, teacher)
    context = assignment_context(options)
    scope_ready = context is not None and all(m["external_id"] for m in options["modules"]) and (not binding or binding["source_context"] == context)
    if not scope_ready:
        remaining.insert(0, {"label": "Назначение", "message": "Сверьте модули и образовательное пространство Edu."})
    transition = {"source_context": binding["source_context"], "closed_at": binding["closed_at"]} if binding else None
    return {"account": teacher, "transition": transition, "options": options, "scope_ready": scope_ready,
            "items": prepared, "previous_jobs": old_jobs, "remaining": remaining,
            "complete": complete, "total": len(items), "write_enabled": EDU_WRITE_ENABLED, "can_close": bool(scope_ready and not remaining and (not binding or not binding["closed_at"]))}


def find_item(items, item_key):
    selected = next((item for item in items if item["key"] == item_key), None)
    if not selected:
        raise HTTPException(409, "Версия больше не является актуальной для передачи.")
    return selected


def prepare(conn, owner, actor, form):
    teacher = account(conn, owner, True)
    binding = local_transition(conn, teacher, actor, create=False)
    current_recipient = recipient(binding)
    all_jobs = jobs(conn, owner)
    existing = next((j for j in all_jobs if job_key(j) == form.key and j["recipient"] == current_recipient), None)
    if existing and existing["snapshot"]["token"] == form.token:
        return existing
    items, _ = current_inventory(conn, teacher, binding, True)
    item = find_item(items, form.key)
    if item["token"] != form.token:
        raise HTTPException(409, "Данные источника изменились. Обновите сверку.")
    if item["issues"] or not item["rows"]:
        raise HTTPException(409, "Устраните расхождения идентификаторов перед подготовкой задания.")
    if binding is None:
        binding = local_transition(conn, teacher, actor)
        current_recipient = recipient(binding)
    if existing:
        if any(r["status"] in OPEN_UNCERTAIN for r in existing["rows"]):
            raise HTTPException(409, "Сначала определите результат предыдущих попыток.")
        old_rows = {r["row_key"]: r for r in existing["rows"]}
        if set(old_rows) != {r["key"] for r in item["rows"]}:
            raise HTTPException(409, "Состав строк изменился. Нужна новая локальная версия.")
        for new in item["rows"]:
            old = old_rows[new["key"]]
            target = {**new["target"], "context": binding["source_context"]}
            if old["expected"] != new["expected"] or (old["target"] != target and (old["attempts"] or old["status"] in DONE)):
                raise HTTPException(409, "Целевая запись изменилась после обмена. Нужна новая локальная версия.")
            baseline = simulator.read(conn, owner, target, new["source"]) if existing["method"] == "simulator" else new["source"]
            status = old["status"]
            if status in ("simulated", "confirmed") and baseline != old["expected"]:
                status = "conflict"
            conn.execute(
                """UPDATE transfer_rows SET target=%s,baseline=%s,source_value=%s,observed=%s,status=%s,
                   message=%s,updated_at=now() WHERE id=%s""",
                (Jsonb(target), Jsonb(baseline), Jsonb(new["source"]), Jsonb(baseline), status,
                 "Повторная сверка: значение изменилось." if status == "conflict" else "Повторная сверка подтверждена.",
                 old["id"])
            )
        conn.execute("UPDATE transfer_jobs SET snapshot=%s WHERE id=%s", (Jsonb(item), existing["id"]))
        audit(conn, owner, actor, "reapproved", {"previous": existing["snapshot"], "current": item}, existing["id"])
        return {**existing, "snapshot": item, "rows": job_rows(conn, existing["id"])}
    for previous in all_jobs:
        if previous["kind"] == item["kind"] and previous["object_id"] == item["object_id"]:
            if any(r["status"] in OPEN_UNCERTAIN for r in previous["rows"]):
                raise HTTPException(409, "Сначала определите результат предыдущей версии.")
            changed = conn.execute(
                """UPDATE transfer_rows SET status='obsolete',message='Заменено новой версией',updated_at=now()
                   WHERE job_id=%s AND status IN ('pending','failed','manual_required') RETURNING id""", (previous["id"],)
            ).fetchall()
            for row in changed:
                audit(conn, owner, actor, "superseded", {"new_version": item["key"]}, previous["id"], row["id"])
    job = conn.execute(
        """INSERT INTO transfer_jobs(id,account_id,kind,object_id,version_key,version_number,recipient,method,snapshot,created_by)
           VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
        (uuid4(), owner, item["kind"], item["object_id"], item["version_key"], item["version"], current_recipient,
         item["method"], Jsonb(item), actor["id"])
    ).fetchone()
    for row in item["rows"]:
        target = {**row["target"], "context": binding["source_context"]}
        baseline = simulator.read(conn, owner, target, row["source"]) if job["method"] == "simulator" else row["source"]
        conn.execute(
            """INSERT INTO transfer_rows(id,job_id,row_key,target,expected,baseline,source_value,status,message)
               VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (uuid4(), job["id"], row["key"], Jsonb(target), Jsonb(row["expected"]), Jsonb(baseline),
             Jsonb(row["source"]), "pending" if job["method"] in ("simulator", "edu") else "manual_required",
             "Сопоставлено. Ожидает передачи." if job["method"] in ("simulator", "edu") else "Требуется ручной перенос.")
        )
    audit(conn, owner, actor, "prepared", {"version": item["key"], "recipient": current_recipient, "method": job["method"]}, job["id"])
    return {**job, "rows": job_rows(conn, job["id"])}


def locked_job(conn, owner, job_id):
    teacher = account(conn, owner, True)
    binding = profile(conn, owner)
    job = conn.execute("SELECT * FROM transfer_jobs WHERE id=%s AND account_id=%s", (job_id, owner)).fetchone()
    if job is None:
        raise HTTPException(404, "Задание не найдено.")
    if not binding or binding["closed_at"] or job["recipient"] != recipient(binding):
        raise HTTPException(409, "Переход завершён или контекст задания изменился.")
    return teacher, binding, job


def check_dependencies(conn, owner, job):
    all_jobs = jobs(conn, owner)
    by_key = {job_key(j): j for j in all_jobs if j["recipient"] == job["recipient"]}
    for needed in job["snapshot"]["dependencies"]:
        if needed not in by_key or not job_complete(by_key[needed]["rows"]):
            raise HTTPException(409, "Сначала завершите передачу связанных версий.")


def validate_current(conn, teacher, binding, job):
    items, _ = current_inventory(conn, teacher, binding, True)
    item = find_item(items, job_key(job))
    if item["issues"] or not same_job_scope(job, item):
        raise HTTPException(409, "Сверенные данные источника или зависимости изменились. Требуется повторная сверка.")
    if item["dependencies"]:
        by_key = {job_key(other): other for other in jobs(conn, teacher["id"]) if other["recipient"] == job["recipient"]}
        if dependency_issues(item["dependencies"], {i["key"]: i for i in items}, by_key):
            raise HTTPException(409, "Сначала завершите передачу актуальных связанных версий.")


def select_rows(conn, job, ids):
    rows = job_rows(conn, job["id"])
    selected = [r for r in rows if not ids or r["id"] in ids]
    if ids and len(selected) != len(set(ids)):
        raise HTTPException(404, "Строка задания не найдена.")
    return selected


def update_row(conn, owner, actor, job, row, status, message, observed, action, outcome=None, attempt=False, extra=None):
    conn.execute(
        """UPDATE transfer_rows SET status=%s,message=%s,observed=%s,last_outcome=%s,
           attempts=attempts+%s,updated_at=now() WHERE id=%s""",
        (status, message, Jsonb(observed), outcome, int(attempt), row["id"])
    )
    audit(conn, owner, actor, action, {"previous": row["status"], "status": status, "message": message,
                                      "observed": observed, **(extra or {})}, job["id"], row["id"])


def simulate_row(conn, owner, actor, job, row, mode):
    current = simulator.read(conn, owner, row["target"], row["source_value"])
    if mode == "conflict":
        current = simulator.changed_value(row["expected"])
        simulator.write(conn, owner, row["target"], current)
    if current == row["expected"]:
        update_row(conn, owner, actor, job, row, "simulated", "Сверено в имитаторе: ожидаемое значение уже присутствует.",
                   current, "matched", outcome="readback")
        return
    if current != row["baseline"]:
        update_row(conn, owner, actor, job, row, "conflict", "Внешнее значение отличается от исходного. Требуется решение.",
                   current, "conflict", outcome="conflict", attempt=True)
        return
    if mode == "error":
        update_row(conn, owner, actor, job, row, "failed", "Имитатор отклонил строку. Повтор доступен.",
                   current, "application_error", outcome="not_applied", attempt=True)
        return
    if mode in ("timeout_unapplied", "timeout_unknown"):
        update_row(conn, owner, actor, job, row, "unknown", "Нет ответа. Сначала выполните проверку результата.",
                   None, "timeout", outcome=mode, attempt=True)
        return
    simulator.write(conn, owner, row["target"], row["expected"])
    if mode == "timeout":
        update_row(conn, owner, actor, job, row, "unknown", "Ответ потерян. Сначала выполните проверку результата.",
                   None, "timeout", outcome="timeout", attempt=True)
        return
    observed = simulator.read(conn, owner, row["target"], row["source_value"])
    if observed == row["expected"]:
        status, message = "simulated", "Подтверждено чтением имитатора."
    elif observed == row["baseline"]:
        status, message = "review", "После отправки осталось исходное значение. Перед повтором требуется ручная сверка."
    else:
        status, message = "conflict", "Контрольное чтение обнаружило другое значение. Требуется решение."
    update_row(conn, owner, actor, job, row, status, message, observed,
               status, outcome="readback", attempt=True)


def acquire_edu_lock(conn):
    locked = conn.execute("SELECT pg_try_advisory_lock(hashtextextended('edu-transfer',0)) AS locked").fetchone()["locked"]
    if not locked:
        raise HTTPException(409, "Другая передача в Edu выполняется. Дождитесь её результата.")


def release_edu_lock(conn):
    conn.execute("SELECT pg_advisory_unlock(hashtextextended('edu-transfer',0))")


def edu_readback(conn, owner, actor, job, outcome):
    rows = job_rows(conn, job["id"])
    pending = [row for row in rows if row["status"] == "unknown"]
    if not pending:
        return
    try:
        exchange = EduExchange(job, rows)
        data, values = exchange.read()
    except (ReadError, KeyError, TypeError, ValueError):
        # The durable claim remains unknown; control reading is always available.
        for row in pending:
            update_row(conn, owner, actor, job, row, "unknown", "Контрольное чтение Edu недоступно.",
                       None, "edu_readback", outcome=outcome)
        return
    for row in pending:
        guard = row["readback_guard"]
        actual = values[row["row_key"]]
        if not guard or exchange.guard(data, guard["keys"]) != guard["hash"]:
            status, message = "review", "Изменились соседние данные Edu. Требуется ручная сверка."
        elif actual == row["expected"]:
            status, message = "confirmed", "Подтверждено контрольным чтением Edu."
        elif actual == row["baseline"]:
            status, message = "review", "Сохранилось исходное значение. Перед повтором требуется решение ответственного."
        else:
            status, message = "conflict", "Контрольное чтение обнаружило другое значение."
        update_row(conn, owner, actor, job, row, status, message, actual, "edu_readback", outcome=outcome)


def edu_send(conn, teacher, binding, job, actor, form):
    if not EDU_WRITE_ENABLED or form.mode != "success":
        raise HTTPException(409, "Штатная передача Edu отключена или выбран недопустимый режим.")
    owner = teacher["id"]
    acquire_edu_lock(conn)
    try:
        rows = job_rows(conn, job["id"])
        if any(row["status"] == "unknown" for row in rows):
            raise HTTPException(409, "Сначала проверьте неопределённые результаты Edu.")
        selected = select_rows(conn, job, form.row_ids)
        eligible = [row for row in selected if row["status"] in SENDABLE]
        if not eligible:
            if all(row["status"] in DONE for row in selected):
                return {**job, "rows": rows}
            raise HTTPException(409, "Сначала разрешите расхождение.")
        validate_current(conn, teacher, binding, job)
        try:
            exchange = EduExchange(job, rows)
            data, values = exchange.read()
            changes = []
            for row in eligible:
                actual = values[row["row_key"]]
                if actual == row["expected"]:
                    update_row(conn, owner, actor, job, row, "confirmed", "Значение уже совпадало в Edu.",
                               actual, "edu_readback", outcome="readback")
                elif actual != row["baseline"]:
                    update_row(conn, owner, actor, job, row, "conflict", "Внешнее значение изменилось после сверки.",
                               actual, "conflict", outcome="readback")
                elif job["kind"] == "attendance" and (actual["status"] not in ("present", "absent") or row["expected"]["status"] not in ("present", "absent")):
                    update_row(conn, owner, actor, job, row, "manual_required", "Эта операция с отметкой требует ручного переноса.",
                               actual, "manual_required", outcome="unverified_contract")
                else:
                    changes.append(row)
            if not changes:
                return {**job, "rows": job_rows(conn, job["id"])}
            path, payload = exchange.payload(data, changes)
            keys = [row["row_key"] for row in changes]
            guard = {"keys": keys, "hash": exchange.guard(data, keys)}
        except (ReadError, KeyError, TypeError, ValueError) as error:
            raise HTTPException(409, "Данные Edu не удалось безопасно сверить перед записью.") from error
        for row in changes:
            conn.execute("UPDATE transfer_rows SET readback_guard=%s WHERE id=%s", (Jsonb(guard), row["id"]))
            update_row(conn, owner, actor, job, row, "unknown", "Запрос подготовлен. Ожидается контрольное чтение Edu.",
                       None, "edu_attempt", outcome="prepared", attempt=True)
        # Commit before the external call. A crash or lost response leaves a
        # durable unknown claim; the session lock serializes send/verify.
        conn.commit()
        try:
            outcome = exchange.post(path, payload)
        except ReadError:
            outcome = "response_unknown"
        locked_job(conn, owner, job["id"])
        edu_readback(conn, owner, actor, job, outcome)
        return {**job, "rows": job_rows(conn, job["id"])}
    finally:
        release_edu_lock(conn)


def send(conn, owner, job_id, actor, form):
    teacher, binding, job = locked_job(conn, owner, job_id)
    if job["method"] == "edu":
        return edu_send(conn, teacher, binding, job, actor, form)
    if job["method"] != "simulator":
        raise HTTPException(409, "Для этой операции предусмотрен ручной перенос.")
    selected = select_rows(conn, job, form.row_ids)
    eligible = [r for r in selected if r["status"] in SENDABLE]
    if not eligible:
        if all(r["status"] in DONE for r in selected):
            return {**job, "rows": job_rows(conn, job_id)}
        raise HTTPException(409, "Сначала определите результат или разрешите конфликт.")
    validate_current(conn, teacher, binding, job)
    for position, row in enumerate(eligible):
        simulate_row(conn, owner, actor, job, row, ("success" if position == 0 else "error") if form.mode == "partial" else form.mode)
    return {**job, "rows": job_rows(conn, job_id)}


def verify(conn, owner, job_id, actor):
    _, _, job = locked_job(conn, owner, job_id)
    if job["method"] == "edu":
        acquire_edu_lock(conn)
        try:
            edu_readback(conn, owner, actor, job, "control_read")
            rows = job_rows(conn, job_id)
            if any(row["status"] == "confirmed" for row in rows):
                try:
                    _, values = EduExchange(job, rows).read()
                    for row in rows:
                        if row["status"] == "confirmed" and values[row["row_key"]] != row["expected"]:
                            update_row(conn, owner, actor, job, row, "conflict", "Ранее подтверждённое значение изменилось в Edu.",
                                       values[row["row_key"]], "conflict", outcome="control_read")
                except (ReadError, KeyError, TypeError, ValueError) as error:
                    raise HTTPException(409, "Не удалось повторно проверить подтверждённые значения Edu.") from error
            return {**job, "rows": job_rows(conn, job_id)}
        finally:
            release_edu_lock(conn)
    if job["method"] != "simulator":
        raise HTTPException(409, "Для ручного переноса используется решение ответственного.")
    for row in job_rows(conn, job_id):
        if row["status"] != "unknown":
            continue
        observed = simulator.read(conn, owner, row["target"], row["source_value"])
        if row["last_outcome"] == "timeout_unknown":
            status, message = "review", "Результат недоступен для автоматической проверки. Требуется ручная сверка."
            observed = None
        elif observed == row["expected"]:
            status, message = "simulated", "Факт записи подтверждён повторным чтением имитатора."
        elif observed != row["baseline"]:
            status, message = "conflict", "Повторное чтение обнаружило другое значение."
        elif row["last_outcome"] == "timeout_unapplied":
            status, message = "failed", "Имитатор подтвердил отсутствие обработки. Повтор безопасен."
        else:
            status, message = "review", "Не удалось исключить позднее применение. Требуется ручная сверка."
        update_row(conn, owner, actor, job, row, status, message, observed, "verified", outcome="readback")
    return {**job, "rows": job_rows(conn, job_id)}


def resolve(conn, owner, job_id, row_id, actor, form):
    teacher, binding, job = locked_job(conn, owner, job_id)
    row = select_rows(conn, job, [row_id])[0]
    if row["status"] in DONE:
        return {**job, "rows": job_rows(conn, job_id)}
    if row["status"] not in {"manual_required", "failed", "conflict", "review"} and not (job["method"] == "edu" and row["status"] == "pending"):
        raise HTTPException(409, "Сначала выполните проверку результата.")
    if not form.reason.strip():
        raise HTTPException(422, "Зафиксируйте основание решения.")
    if form.decision == "retry_local":
        if not (job["method"] == "simulator" and row["status"] == "conflict" or job["method"] == "edu" and row["status"] in ("conflict", "review")):
            raise HTTPException(409, "Повтор по локальному значению доступен после выявленного конфликта.")
        validate_current(conn, teacher, binding, job)
        if job["method"] == "edu":
            try:
                _, values = EduExchange(job, job_rows(conn, job_id)).read()
                actual = values[row["row_key"]]
            except (ReadError, KeyError, TypeError, ValueError) as error:
                raise HTTPException(409, "Не удалось перечитать Edu.") from error
        else:
            actual = simulator.read(conn, owner, row["target"], row["source_value"])
        if actual != row["observed"]:
            raise HTTPException(409, "Внешнее значение снова изменилось. Требуется сверка.")
        conn.execute("UPDATE transfer_rows SET baseline=%s WHERE id=%s", (Jsonb(actual), row_id))
        update_row(conn, owner, actor, job, row, "pending", "Локальное значение выбрано для повторной передачи.", actual,
                   "resolve_local", extra={"reason": form.reason.strip()})
    else:
        if not form.reference.strip():
            raise HTTPException(422, "Укажите внешнюю запись или доказательство ручной сверки.")
        extra = {"reason": form.reason.strip(), "reference": form.reference.strip(), "decision": form.decision}
        if job["kind"] == "document":
            # Operator evidence is additionally checked against Edu for the real source.
            expected_sha256 = row["expected"].get("sha256")
            if not expected_sha256:
                raise HTTPException(409, "У переданной версии документа нет контрольной суммы.")
            if not form.downloaded_sha256:
                raise HTTPException(422, "Укажите SHA-256 скачанной копии документа.")
            if form.downloaded_sha256.lower() != expected_sha256.lower():
                raise HTTPException(409, "Контрольная сумма скачанной копии не совпадает с переданной версией.")
            extra["document_evidence"] = {
                "external_document_id": form.reference.strip(),
                "downloaded_sha256": form.downloaded_sha256.lower(),
            }
        # An old unknown version may need resolution before a newer one can be staged.
        if row["status"] not in OPEN_UNCERTAIN:
            validate_current(conn, teacher, binding, job)
        else:
            check_dependencies(conn, owner, job)
        if job["kind"] == "document" and job["snapshot"].get("module", {}).get("context", "").startswith("edu:"):
            try:
                digest = document_digest(job["snapshot"]["module"], form.reference.strip())
            except (ReadError, KeyError, TypeError, ValueError) as error:
                raise HTTPException(409, "Не удалось получить выбранный документ из назначенного модуля Edu.") from error
            if digest != expected_sha256.lower():
                raise HTTPException(409, "Контрольная сумма документа, прочитанного из Edu, отличается.")
            extra["document_evidence"]["verified_by_edu_read"] = True
        if job["kind"] == "move" and job["snapshot"].get("module", {}).get("context", "").startswith("edu:"):
            try:
                extra["publication_evidence"] = published_move(job["snapshot"]["module"], row["target"], row["expected"])
            except (ReadError, KeyError, TypeError, ValueError) as error:
                raise HTTPException(409, "Согласованное новое время и аудитория ещё не подтверждены календарём Edu.") from error
        update_row(conn, owner, actor, job, row, "manual", "Решение ответственного зафиксировано вручную.", row["observed"],
                   "manual_resolution", extra=extra)
    return {**job, "rows": job_rows(conn, job_id)}


def close(conn, owner, actor, reason):
    teacher = account(conn, owner, True)
    binding = profile(conn, owner)
    if binding and binding["closed_at"]:
        return {"ok": True, "closed_at": binding["closed_at"]}
    current = dashboard(conn, owner, reload_source=True)
    if not current["can_close"]:
        raise HTTPException(409, {"message": "Переход не завершён. Закройте обязательные позиции.", "remaining": current["remaining"]})
    if not reason.strip():
        raise HTTPException(422, "Укажите основание завершения перехода.")
    binding = local_transition(conn, teacher, actor)
    result = conn.execute("UPDATE transfer_profiles SET closed_at=now() WHERE account_id=%s RETURNING closed_at", (owner,)).fetchone()
    conn.execute("UPDATE accounts SET revoked_at=COALESCE(revoked_at,now()) WHERE id=%s", (owner,))
    conn.execute("DELETE FROM sessions WHERE account_id=%s", (owner,))
    audit(conn, owner, actor, "closed", {"reason": reason.strip(), "completed": current["complete"], "recipient": recipient(binding)})
    return {"ok": True, **result}
