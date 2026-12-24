from uuid import uuid4

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from psycopg.types.json import Jsonb

from app.storage.catalog import visible_modules, visible_lessons
from app.work.drafts import fingerprint
from app.transfer.catalog import Inventory
from app.transfer import simulator

DONE = {"simulated", "manual"}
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
    return fingerprint([binding["source_context"], binding["external_user_id"], binding["external_teacher_id"]]) if binding else None


def audit(conn, owner, actor, action, detail, job_id=None, row_id=None):
    conn.execute(
        """INSERT INTO transfer_audit(id,account_id,job_id,row_id,actor_id,action,detail)
           VALUES(%s,%s,%s,%s,%s,%s,%s)""",
        (uuid4(), owner, job_id, row_id, actor["id"], action, Jsonb(jsonable_encoder(detail)))
    )


def binding_options(conn, teacher):
    user = {"role": "teacher", "id": teacher["id"]}
    modules = visible_modules(conn, user)
    lessons = visible_lessons(conn, user)
    return {
        "modules": [{"id": m["id"], "name": m["name"], "external_id": m["external_id"], "context": m["source_context"]} for m in modules],
        "teachers": sorted({l["external_teacher_id"] for l in lessons if l["external_teacher_id"]}),
    }


def bind(conn, owner, actor, form):
    teacher = account(conn, owner, True)
    previous = profile(conn, owner)
    if previous and previous["closed_at"]:
        raise HTTPException(409, "Переход уже завершён.")
    options = binding_options(conn, teacher)
    contexts = {m["context"] for m in options["modules"]}
    if len(contexts) != 1 or None in contexts or form.teacher_id not in options["teachers"]:
        raise HTTPException(422, "teacherID должен соответствовать назначенному расписанию и контексту.")
    if not form.reason.strip():
        raise HTTPException(422, "Укажите основание сопоставления штатного профиля.")
    context = next(iter(contexts))
    if previous:
        if (previous["source_context"], previous["external_user_id"], previous["external_teacher_id"]) == (context, form.user_id, form.teacher_id):
            return previous
        attempted = conn.execute(
            """SELECT 1 FROM transfer_rows r JOIN transfer_jobs j ON j.id=r.job_id
               WHERE j.account_id=%s AND (r.attempts>0 OR r.status IN ('simulated','manual')) LIMIT 1""", (owner,)).fetchone()
        if attempted:
            raise HTTPException(409, "По текущей привязке уже есть результаты обмена. Требуется отдельная сверка профиля.")
        conn.execute(
            """UPDATE transfer_rows r SET status='obsolete',message='Привязка профиля заменена',updated_at=now()
               FROM transfer_jobs j WHERE j.id=r.job_id AND j.account_id=%s""", (owner,)
        )
    result = conn.execute(
        """INSERT INTO transfer_profiles(account_id,source_context,external_user_id,external_teacher_id,confirmed_by,reason)
           VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT(account_id) DO UPDATE SET
           source_context=EXCLUDED.source_context,external_user_id=EXCLUDED.external_user_id,
           external_teacher_id=EXCLUDED.external_teacher_id,confirmed_by=EXCLUDED.confirmed_by,
           reason=EXCLUDED.reason,confirmed_at=now() RETURNING *""",
        (owner, context, form.user_id, form.teacher_id, actor["id"], form.reason.strip())
    ).fetchone()
    audit(conn, owner, actor, "profile", {"previous": previous, "profile": result})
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


def dashboard(conn, owner, reload_source=False):
    teacher = account(conn, owner)
    binding = profile(conn, owner)
    items, blockers = current_inventory(conn, teacher, binding, reload_source)
    all_jobs = jobs(conn, owner)
    active_recipient = recipient(binding)
    indexed = {job_key(j): j for j in all_jobs if j["recipient"] == active_recipient}
    current_keys = {i["key"] for i in items}
    unresolved = []
    prepared = []
    complete = 0
    for item in items:
        job = indexed.get(item["key"])
        dependency_issues = [k for k in item["dependencies"] if not indexed.get(k) or not job_complete(indexed[k]["rows"])]
        stale = bool(job and job["snapshot"]["token"] != item["token"])
        done = bool(job and job_complete(job["rows"]) and not item["issues"] and not dependency_issues and not stale)
        if done:
            complete += 1
        else:
            reasons = item["issues"] + (["Не завершены связанные версии."] if dependency_issues else [])
            if stale:
                reasons.append("Сверенные данные изменились. Подтвердите повторную сверку.")
            if not reasons:
                reasons = [r["message"] or r["status"] for r in job["rows"] if r["status"] not in DONE] if job else ["Задание ещё не подготовлено."]
            unresolved.append({"label": item["label"], "message": " · ".join(dict.fromkeys(reasons))})
        prepared.append({**item, "job": job, "dependency_issues": dependency_issues, "complete": done, "stale": stale})
    old_jobs = [j for j in all_jobs if j["recipient"] != active_recipient or job_key(j) not in current_keys]
    for job in old_jobs:
        if any(r["status"] in OPEN_UNCERTAIN for r in job["rows"]):
            unresolved.append({"label": job["snapshot"]["label"], "message": f"Не определён результат прежней версии v{job['version_number']}."})
    remaining = blockers + unresolved
    options = binding_options(conn, teacher)
    if not binding:
        remaining.insert(0, {"label": "Штатный профиль", "message": "Сопоставьте userID и teacherID."})
    elif binding["external_teacher_id"] not in options["teachers"] or {m["context"] for m in options["modules"]} != {binding["source_context"]}:
        remaining.insert(0, {"label": "Штатный профиль", "message": "Актуальное расписание или модуль не подтверждает привязку teacherID."})
    return {"account": teacher, "profile": binding, "options": options,
            "items": prepared, "previous_jobs": old_jobs, "remaining": remaining,
            "complete": complete, "total": len(items), "can_close": bool(binding and not remaining and not binding["closed_at"])}


def find_item(items, item_key):
    selected = next((item for item in items if item["key"] == item_key), None)
    if not selected:
        raise HTTPException(409, "Версия больше не является актуальной для передачи.")
    return selected


def prepare(conn, owner, actor, form):
    teacher = account(conn, owner, True)
    binding = profile(conn, owner)
    if not binding or binding["closed_at"]:
        raise HTTPException(409, "Подтвердите штатный профиль для открытого перехода.")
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
            if status == "simulated" and baseline != old["expected"]:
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
             Jsonb(row["source"]), "pending" if job["method"] == "simulator" else "manual_required",
             "Сопоставлено. Ожидает передачи." if job["method"] == "simulator" else "Требуется ручной перенос.")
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
        raise HTTPException(409, "Переход завершён или привязка профиля изменилась.")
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
    if item["issues"] or item["token"] != job["snapshot"]["token"]:
        raise HTTPException(409, "Сверенные данные источника или зависимости изменились. Требуется повторная сверка.")
    check_dependencies(conn, teacher["id"], job)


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
    update_row(conn, owner, actor, job, row, "simulated", "Подтверждено чтением имитатора.", observed,
               "simulated", outcome="readback", attempt=True)


def send(conn, owner, job_id, actor, form):
    teacher, binding, job = locked_job(conn, owner, job_id)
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
    if row["status"] not in {"manual_required", "failed", "conflict", "review"}:
        raise HTTPException(409, "Сначала выполните проверку результата.")
    if not form.reason.strip():
        raise HTTPException(422, "Зафиксируйте основание решения.")
    if form.decision == "retry_local":
        if row["status"] != "conflict" or job["method"] != "simulator":
            raise HTTPException(409, "Повтор по локальному значению доступен после выявленного конфликта.")
        validate_current(conn, teacher, binding, job)
        actual = simulator.read(conn, owner, row["target"], row["source_value"])
        if actual != row["observed"]:
            raise HTTPException(409, "Внешнее значение снова изменилось. Требуется сверка.")
        conn.execute("UPDATE transfer_rows SET baseline=%s WHERE id=%s", (Jsonb(actual), row_id))
        update_row(conn, owner, actor, job, row, "pending", "Локальное значение выбрано для повторной передачи.", actual,
                   "resolve_local", extra={"reason": form.reason.strip()})
    else:
        if not form.reference.strip():
            raise HTTPException(422, "Укажите внешнюю запись или доказательство ручной сверки.")
        # An old unknown version may need resolution before a newer one can be staged.
        if row["status"] not in OPEN_UNCERTAIN:
            validate_current(conn, teacher, binding, job)
        else:
            check_dependencies(conn, owner, job)
        update_row(conn, owner, actor, job, row, "manual", "Решение ответственного зафиксировано вручную.", row["observed"],
                   "manual_resolution", extra={"reason": form.reason.strip(), "reference": form.reference.strip(), "decision": form.decision})
    return {**job, "rows": job_rows(conn, job_id)}


def close(conn, owner, actor, reason):
    account(conn, owner, True)
    binding = profile(conn, owner)
    if binding and binding["closed_at"]:
        return {"ok": True, "closed_at": binding["closed_at"]}
    current = dashboard(conn, owner, reload_source=True)
    if not current["can_close"]:
        raise HTTPException(409, {"message": "Переход не завершён. Закройте обязательные позиции.", "remaining": current["remaining"]})
    if not reason.strip():
        raise HTTPException(422, "Укажите основание завершения перехода.")
    result = conn.execute("UPDATE transfer_profiles SET closed_at=now() WHERE account_id=%s RETURNING closed_at", (owner,)).fetchone()
    conn.execute("UPDATE accounts SET revoked_at=COALESCE(revoked_at,now()) WHERE id=%s", (owner,))
    conn.execute("DELETE FROM sessions WHERE account_id=%s", (owner,))
    audit(conn, owner, actor, "closed", {"reason": reason.strip(), "completed": current["complete"], "recipient": recipient(binding)})
    return {"ok": True, **result}
