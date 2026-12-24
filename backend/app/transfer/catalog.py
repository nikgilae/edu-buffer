"""Build the current reconciliation inventory from immutable local versions."""

from fastapi.encoders import jsonable_encoder

from app.config import READ_SOURCE, MOSCOW, EDU_WRITE_ENABLED
from app.integrations.edu.sync import read_journal
from app.storage.catalog import visible_modules, visible_groups, visible_lessons, visible_plan
from app.work.drafts import fingerprint
from app.materials.service import total


def key(kind, object_id, version):
    return f"{kind}:{object_id}:{version}"


def candidate(kind, object_id, version_key, version_number, label, module, content, rows, issues=(), dependencies=(), method="simulator"):
    entry = {
        "key": key(kind, object_id, version_key), "kind": kind, "object_id": str(object_id),
        "version_key": str(version_key), "version": version_number, "label": label,
        "module": {"id": module["id"], "name": module["name"], "external_id": module["external_id"], "context": module["source_context"]},
        "content": content, "rows": rows, "issues": list(dict.fromkeys(issues)), "dependencies": list(dict.fromkeys(dependencies)),
        "method": method if READ_SOURCE == "fixture" and (module["source_context"] or "").startswith("fixture:") else
                  "edu" if EDU_WRITE_ENABLED and kind in ("plan", "attendance") and (module["source_context"] or "").startswith("edu:") else "manual",
    }
    entry = jsonable_encoder(entry)
    entry["token"] = fingerprint(entry)
    return entry


def row(row_key, label, target, expected, source):
    return {"key": str(row_key), "label": label, "target": target, "expected": expected, "source": source}


class Inventory:
    def __init__(self, conn, account, profile, reload_source=False):
        self.conn = conn
        self.user = {"id": account["id"], "role": "teacher"}
        self.profile = profile
        self.reload_source = reload_source
        self.modules = {m["id"]: m for m in visible_modules(conn, self.user)}
        self.lessons = {l["id"]: l for l in visible_lessons(conn, self.user)}
        self.groups = {m: {g["id"]: g["name"] for g in visible_groups(conn, self.user, m)} for m in self.modules}
        self.group_keys = {g["id"]: g for g in conn.execute("SELECT id,external_id,source_context FROM groups").fetchall()}
        self.journals = {}
        self.items = []
        self.blockers = []
        self.events = {}
        self.documents = {}
        self.plans = {}

    def blocker(self, label, message):
        self.blockers.append({"label": label, "message": message})

    def module_issues(self, module):
        issues = []
        if not module["external_id"] or not module["source_context"] or not module["catalog_active"]:
            issues.append("Модуль отсутствует в актуальном каталоге Edu или внешний ключ не определён.")
        if self.profile and self.profile["source_context"] != module["source_context"]:
            issues.append("Контекст ранее подготовленной передачи отличается от контекста модуля.")
        return issues

    def group_target(self, module, group_id):
        group = self.group_keys.get(group_id)
        if group_id not in self.groups[module["id"]] or not group or group["source_context"] != module["source_context"]:
            return None
        return group["external_id"]

    def lesson_issues(self, module, lesson):
        if not lesson or lesson["module_id"] != module["id"] or not lesson["rasp_row_id"] or lesson["review_reason"]:
            return ["Строка расписания отсутствует или требует сверки."]
        issues = []
        if not self.group_target(module, lesson["group_id"]) or lesson["source_context"] != module["source_context"]:
            issues.append("Группа или контекст занятия не совпадает с назначением.")
        return issues

    def journal(self, lesson):
        if lesson["id"] not in self.journals:
            result = read_journal(self.conn, lesson, reload=self.reload_source)
            self.journals[lesson["id"]] = result["data"] if result["status"] == "ok" else None
        return self.journals[lesson["id"]]

    def group_roster(self, module_id, group_id):
        lessons = [l for l in self.lessons.values() if l["module_id"] == module_id and l["group_id"] == group_id]
        for lesson in reversed(lessons):
            data = self.journal(lesson)
            if data is not None:
                return {s["student_id"]: s for s in data["students"]}
        return None

    def add(self, kind, object_id, version, label, module_id, content, rows, issues=(), dependencies=(), method="simulator"):
        module = self.modules.get(module_id)
        if not module:
            self.blocker(label, "Назначение модуля отсутствует.")
            return None
        entry = candidate(kind, object_id, version["id"], version["version"], label, module, content, rows,
                          self.module_issues(module) + list(issues), dependencies, method)
        self.items.append(entry)
        return entry

    def work(self):
        for draft in self.conn.execute("SELECT * FROM work_drafts WHERE owner_id=%s ORDER BY kind,module_id,lesson_id", (self.user["id"],)).fetchall():
            last = self.conn.execute("SELECT * FROM work_versions WHERE draft_id=%s ORDER BY version DESC LIMIT 1", (draft["id"],)).fetchone()
            label = "Темплан" if draft["kind"] == "plan" else "Посещаемость · " + str(draft["lesson_id"])
            module = self.modules.get(draft["module_id"])
            if not module:
                self.blocker(label, "У записи отсутствует назначение."); continue
            payload = draft["payload"]
            if (not last or payload.get("review_pending") or payload.get("rows") != last["content"]["rows"]
                    or payload.get("source_token") != last["content"]["source_token"]):
                self.blocker(label, "Последний черновик ещё не передан ответственному.")
            if not last:
                continue
            content = last["content"]
            issues, rows = [], []
            if draft["kind"] == "plan":
                current = {r["plan_row_id"]: r for r in visible_plan(self.conn, self.user, module["id"], list(self.lessons.values()))}
                if content["context"]["external_module_id"] != module["external_id"]:
                    issues.append("Внешний ключ модуля изменился.")
                if {r["row_id"] for r in content["rows"]} != set(current):
                    issues.append("Состав строк темплана изменился. Передайте актуальную версию.")
                for saved in content["rows"]:
                    original = current.get(saved["row_id"])
                    if not original or not original["external_id"] or original["external_id"] != saved["external_id"]:
                        issues.append(f"Строка плана № {saved['position']}: внешний ключ не совпадает.")
                    target = {"suggestedModuleID": module["external_id"], "planRowID": original["external_id"] if original else None}
                    local = {k: saved[k] for k in ("topic", "description")}
                    source = {k: original[k] for k in ("topic", "description")} if original else None
                    rows.append(row(saved["row_id"], f"Строка {saved['position']}", target, local, source))
                entry = self.add("plan", draft["id"], last, label, module["id"], content, rows, issues)
                self.plans[module["id"]] = entry
            else:
                lesson = self.lessons.get(draft["lesson_id"])
                context = content["context"]
                label = "Посещаемость · " + context["topic"] + " · " + context["group_name"]
                issues.extend(self.lesson_issues(module, lesson))
                journal = self.journal(lesson) if lesson and not self.lesson_issues(module, lesson) else None
                student_map = {s["student_id"]: s for s in journal["students"]} if journal else {}
                column = journal["attendance_column"] if journal else None
                if not lesson or not column or any(context[k] != lesson[k] for k in ("rasp_row_id","group_external_id","group_id")) or context["attendance_date_id"] != column["date_id"]:
                    issues.append("Строка календаря, группа или колонка посещаемости изменилась.")
                if not lesson or str(lesson["date"]) != context["date"] or lesson["start_time"] != context["start_time"] or lesson["end_time"] != context["end_time"]:
                    issues.append("Время занятия изменилось после передачи ведомости.")
                saved_ids = {r["row_id"] for r in content["rows"]}
                if saved_ids != set(student_map):
                    issues.append("Состав группы отличается от переданной ведомости. Требуется новая сверенная версия.")
                dictionary = {r["status"]: r["value_id"] for r in journal["status_dictionary"]} if journal else {}
                for saved in content["rows"]:
                    student = student_map.get(saved["row_id"])
                    if not student:
                        issues.append(f"Студент ID {saved['row_id']} отсутствует в составе группы Edu.")
                    value_id = dictionary.get(saved["status"])
                    if not value_id:
                        issues.append(f"Статус студента ID {saved['row_id']} не сопоставлен со справочником.")
                    target = {"raspRowID": lesson["rasp_row_id"] if lesson else None, "groupID": context["group_external_id"],
                              "dateID": column["date_id"] if column else None, "studentID": saved["row_id"]}
                    rows.append(row(saved["row_id"], saved["name"], target, {"status": saved["status"], "valueID": value_id},
                                    {"status": student["status"], "valueID": student["value_id"]} if student else None))
                self.add("attendance", draft["id"], last, label, module["id"], content, rows, issues)

    def materials(self):
        records = self.conn.execute("SELECT * FROM materials WHERE owner_id=%s AND NOT archived ORDER BY kind,id", (self.user["id"],)).fetchall()
        for item in records:
            kind = item["kind"]
            if kind == "syllabus":
                continue
            last = self.conn.execute("SELECT id,version,revision,content FROM material_versions WHERE material_id=%s ORDER BY version DESC LIMIT 1", (item["id"],)).fetchone()
            module = self.modules.get(item["module_id"])
            if not module:
                self.blocker(item["payload"]["title"], "Назначение отсутствует."); continue
            if kind == "event" and not item["payload"]["published"]:
                self.blocker(item["payload"]["title"], "Контрольное мероприятие ещё не опубликовано."); continue
            if not last:
                self.blocker(item["payload"]["title"], "Версия материала отсутствует."); continue
            value = last["content"]
            if kind == "document":
                entry = self.add(kind, item["id"], last, value["title"], module["id"], value,
                                 [row(item["id"], value["title"], {"suggestedModuleID": module["external_id"], "localDocumentID": str(item["id"])}, value, None)],
                                 method="manual")
                self.documents[str(item["id"])] = entry
            else:
                groups = [self.group_target(module, g) for g in value["groups"]]
                issues = ["Не сопоставлены группы КМ."] if None in groups else []
                target = {"suggestedModuleID": module["external_id"], "groupIDs": groups, "localEventID": str(item["id"])}
                entry = self.add(kind, item["id"], last, "КМ · " + value["title"], module["id"], value,
                                 [row(item["id"], value["title"], target, value, None)], issues)
                self.events[str(item["id"])] = entry
        for item in records:
            if item["kind"] != "syllabus":
                continue
            last = self.conn.execute("SELECT id,version,revision,content FROM material_versions WHERE material_id=%s ORDER BY version DESC LIMIT 1", (item["id"],)).fetchone()
            if not last or any(last["content"].get(k) != v for k, v in item["payload"].items()):
                self.blocker("Силлабус", "Последний черновик силлабуса не передан.")
            if not last:
                continue
            module = self.modules.get(item["module_id"])
            if not module:
                self.blocker("Силлабус", "Назначение отсутствует."); continue
            deps = last["content"]["dependencies"]
            issues, required = [], []
            plan = self.plans.get(module["id"])
            plan_version = deps["plan"]["version"]
            if plan:
                if not plan_version or str(plan_version["id"]) != plan["version_key"]:
                    issues.append("Версия темплана изменилась. Передайте сверенный силлабус.")
                else:
                    required.append(plan["key"])
            elif plan_version:
                issues.append("Связанная версия темплана недоступна.")
            current_plan = next((r for r in self.conn.execute("SELECT revision FROM work_drafts WHERE owner_id=%s AND module_id=%s AND kind='plan'",
                                                               (self.user["id"], module["id"])).fetchall()), None)
            current_source_rows = [{**jsonable_encoder(r), "row_id": r["plan_row_id"]}
                                   for r in visible_plan(self.conn, self.user, module["id"], list(self.lessons.values()))]
            if deps["plan"]["source_token"] != fingerprint(current_source_rows):
                issues.append("Исходный темплан изменился.")
            if deps["plan"]["revision"] != (current_plan["revision"] if current_plan else 0):
                issues.append("Ревизия темплана изменилась.")
            document = deps.get("document")
            current_doc = self.documents.get(document["id"]) if document else None
            if not current_doc or current_doc["version_key"] != str(document["version"]["id"]):
                issues.append("Версия документа изменилась или недоступна.")
            else:
                required.append(current_doc["key"])
            current_events = {k:v for k,v in self.events.items() if v["module"]["id"] == module["id"]}
            if set(current_events) != {e["id"] for e in deps["events"]}:
                issues.append("Состав опубликованных КМ изменился.")
            for event in deps["events"]:
                match = current_events.get(event["id"])
                if not match or match["version_key"] != str(event["version"]["id"]):
                    issues.append("Версия КМ изменилась.")
                else:
                    required.append(match["key"])
            self.add("syllabus", item["id"], last, "Силлабус", module["id"], last["content"],
                     [row(item["id"], "Силлабус", {"suggestedModuleID": module["external_id"], "localSyllabusID": str(item["id"])},
                          last["content"], None)], issues, required, method="manual")

    def grades(self):
        grades = self.conn.execute(
            """SELECT g.*, h.id AS version_id, m.module_id, m.payload AS event, h.created_at
               FROM grade_entries g JOIN materials m ON m.id=g.event_id
               JOIN grade_history h ON h.event_id=g.event_id AND h.student_id=g.student_id AND h.revision=g.revision
               WHERE m.owner_id=%s ORDER BY g.event_id,g.student_id""", (self.user["id"],)).fetchall()
        for grade in grades:
            module = self.modules.get(grade["module_id"])
            event = self.events.get(str(grade["event_id"]))
            if not module or not event:
                self.blocker("Оценка · "+grade["student_name"], "Опубликованное КМ или назначение отсутствует."); continue
            roster = self.group_roster(module["id"], grade["group_id"])
            group = self.group_target(module, grade["group_id"])
            issues = []
            if not group or not roster or grade["student_id"] not in roster:
                issues.append("Студент ID "+grade["student_id"]+" не найден в назначенной группе Edu.")
            if total(grade["scores"]) is None:
                issues.append("Не все критерии оценки заполнены.")
            if grade["group_id"] not in event["content"]["groups"]:
                issues.append("Группа отсутствует в актуальной версии КМ.")
            version = {"id": str(grade["version_id"])+":"+event["version_key"], "version": grade["revision"]}
            target = {"suggestedModuleID": module["external_id"], "groupID": group, "studentID": grade["student_id"], "localEventID": str(grade["event_id"])}
            value = {"scores": grade["scores"], "total": total(grade["scores"])}
            self.add("grade", str(grade["event_id"])+":"+grade["student_id"], version, "Оценка · "+grade["student_name"], module["id"],
                     value, [row(grade["student_id"], grade["student_name"], target, value, None)], issues, [event["key"]])

    def moves(self):
        for move in self.conn.execute("SELECT * FROM move_requests WHERE author_id=%s AND status<>'rejected' ORDER BY created_at", (self.user["id"],)).fetchall():
            if move["status"] == "pending":
                self.blocker("Перенос · "+move["original"]["topic"], "Заявка на перенос ожидает решения."); continue
            module = self.modules.get(move["module_id"])
            if not module:
                self.blocker("Перенос", "Назначение отсутствует."); continue
            lesson = self.lessons.get(move["lesson_id"])
            if READ_SOURCE == "edu" and (module["source_context"] or "").startswith("edu:"):
                original = move["original"]
                saved = self.conn.execute(
                    """SELECT l.rasp_row_id,l.external_teacher_id,g.external_id AS group_external_id,
                              p.external_id AS plan_external_id
                       FROM lessons l JOIN groups g ON g.id=l.group_id JOIN plan_rows p ON p.id=l.plan_row_id
                       JOIN assignments a ON a.module_id=l.module_id AND a.account_id=%s
                       WHERE l.id=%s AND l.module_id=%s AND l.group_id=%s AND l.plan_row_id=%s
                         AND l.source_context=%s AND g.source_context=l.source_context AND p.source_context=l.source_context
                         AND (a.group_ids IS NULL OR l.group_id=ANY(a.group_ids))
                         AND (a.lesson_ids IS NULL OR l.id=ANY(a.lesson_ids))""",
                    (self.user["id"], move["lesson_id"], module["id"], original["group_id"],
                     original["plan_row_id"], module["source_context"])
                ).fetchone()
                issues = [] if saved and saved["group_external_id"] and saved["plan_external_id"] and original["rasp_row_id"] else ["Исходное назначение переноса требует сверки."]
                # An official publisher may replace the original row. Retain the
                # approved identity and confirm the new row by its source keys.
                target = {"suggestedModuleID": module["external_id"], "raspRowID": original["rasp_row_id"],
                          "groupID": saved["group_external_id"] if saved else None,
                          "planRowID": saved["plan_external_id"] if saved else None,
                          "originalStart": original["starts_at"]}
            else:
                issues = self.lesson_issues(module, lesson)
                target = {"suggestedModuleID": module["external_id"], "raspRowID": lesson["rasp_row_id"] if lesson else None,
                          "groupID": self.group_target(module, lesson["group_id"]) if lesson else None}
            expected = {"start": move["proposed_start"].astimezone(MOSCOW), "end": move["proposed_end"].astimezone(MOSCOW), "room": move["proposed_room"]}
            source = {"start": lesson["starts_at"], "end": lesson["ends_at"], "room": lesson["room"]} if lesson else None
            self.add("move", move["id"], {"id": move["id"], "version": 1}, "Перенос · "+move["original"]["topic"], module["id"],
                     expected, [row(move["id"], move["original"]["topic"], target, expected, source)], issues, method="manual")

    def build(self):
        self.work()
        self.materials()
        self.grades()
        self.moves()
        return self.items, self.blockers
