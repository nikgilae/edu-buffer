"""Approved Edu write contracts; always verify the academic state by reading."""
from copy import deepcopy
from datetime import date
import json
from hashlib import sha256
from urllib.error import HTTPError, URLError
from urllib.request import Request
from urllib.parse import urlencode

from app.config import EDU_WRITE_ENABLED
from app.integrations.edu.normalize import normalize_journal, text, when, calendar_events, records
from app.integrations.edu.reader import Context, EDU_BASE, EduReader, ReadError
from app.work.drafts import fingerprint
from app.materials.files import MAX_FILE


def require(condition):
    if not condition:
        raise ReadError("review", "Учебные объекты Edu изменились или не сопоставлены однозначно.")


class EduExchange:
    def __init__(self, job, rows, reader=None):
        self.kind = job["kind"]
        self.snapshot = job["snapshot"]
        self.rows = rows
        context = Context.from_key(self.snapshot["module"]["context"])
        require(context.kind == "edu" and self.kind in ("attendance", "plan") and bool(rows))
        self.reader = reader or EduReader(context)
        self.context = context

    def read(self):
        if self.kind == "plan":
            data = self.reader.module(self.snapshot["module"]["external_id"])
            module = data.get("module", {})
            require(str(module.get("suggestedModuleID")) == self.snapshot["module"]["external_id"]
                    and str(module.get("educationSpaceID")) == self.context.space)
            entries = {str(r["suggestedModuleDisciplineID"]): r for r in module["disciplines"] if not r.get("isDelete")}
            require(len(entries) == sum(not r.get("isDelete") for r in module["disciplines"]))
            require(all(r["target"]["planRowID"] in entries for r in self.rows))
            values = {r["row_key"]: {"topic": text(entries[r["target"]["planRowID"]].get("theme"), "Тема не указана"),
                                    "description": text(entries[r["target"]["planRowID"]].get("description"))}
                      for r in self.rows}
            return data, values
        first = self.rows[0]["target"]
        context = self.snapshot["content"]["context"]
        require(all(all(r["target"][k] == first[k] for k in ("raspRowID", "groupID", "dateID")) for r in self.rows))
        data = self.reader.journal(first["raspRowID"])
        journal = normalize_journal(data, first["groupID"], date.fromisoformat(context["date"]))
        require(journal["attendance_column"] and journal["attendance_column"]["date_id"] == first["dateID"])
        students = {s["student_id"]: s for s in journal["students"]}
        require(set(students) == {r["target"]["studentID"] for r in self.rows})
        values = {r["row_key"]: {"status": students[r["target"]["studentID"]]["status"],
                                "valueID": students[r["target"]["studentID"]]["value_id"]} for r in self.rows}
        return data, values

    def guard(self, data, keys):
        """Hash every academic field other than the explicitly selected changes."""
        targets = [r["target"] for r in self.rows if r["row_key"] in keys]
        if self.kind == "plan":
            module = deepcopy(data["module"])
            for key in ("dateSave", "version"):
                module.pop(key, None)
            fields = {r["target"]["planRowID"]: [external for local, external in (("topic", "theme"), ("description", "description"))
                      if (r.get("baseline") or {}).get(local) != (r.get("expected") or {}).get(local)]
                      for r in self.rows if r["row_key"] in keys}
            for row in module["disciplines"]:
                for key in ("dateSave", "userID"):
                    row.pop(key, None)
                for key in fields.get(str(row["suggestedModuleDisciplineID"]), []):
                    row.pop(key, None)
            return fingerprint(module)
        pairs = {(r["studentID"], r["dateID"]) for r in targets}
        values = []
        selected_marks = {pair: None for pair in pairs}
        for source in data["values"]:
            row = deepcopy(source)
            pair = str(row["studentID"]), str(row["dateID"])
            if pair in pairs:
                selected_marks[pair] = row.get("mark")
            else:
                values.append(row)
        values.sort(key=lambda r: (str(r["studentID"]), str(r["dateID"])))
        dates = deepcopy(data["dates"])
        for column in dates:
            if str(column["dateID"]) in {t["dateID"] for t in targets}:
                column.pop("dateSave", None)
        return fingerprint({"values": values, "dates": dates, "students": data["students"], "groups": data["groups"],
                            "selected_marks": [[*pair, mark] for pair, mark in sorted(selected_marks.items())]})

    def payload(self, data, rows):
        if self.kind == "plan":
            require(data.get("edit") == 2)
            module = deepcopy(data["module"])
            changes = {r["target"]["planRowID"]: r["expected"] for r in rows}
            for row in module["disciplines"]:
                expected = changes.get(str(row["suggestedModuleDisciplineID"]))
                if expected is not None:
                    if text(row.get("theme"), "Тема не указана") != expected["topic"]:
                        row["theme"] = expected["topic"]
                    if text(row.get("description")) != expected["description"]:
                        row["description"] = expected["description"]
            return "/api/SuggestedModules/Module", module
        require(data.get("allowEdit") is True and not data.get("blockMessage"))
        valid = {str(data[key]): data[key] for key in ("nullValueID", "passValueID", "onlineValueID")}
        valid.update({str(v["id"]): v["id"] for v in data["validPassesValues"]})
        students = {str(s["studentID"]): s["studentID"] for s in data["students"]}
        dates = {str(d["dateID"]): d["dateID"] for d in data["dates"]}
        require(all(r["expected"]["valueID"] in valid for r in rows))
        payload = [{"studentID": students[r["target"]["studentID"]], "dateID": dates[r["target"]["dateID"]],
                    "valueID": valid[r["expected"]["valueID"]]} for r in rows]
        return "/api/Journals/Next/Values", payload

    def post(self, path, payload):
        if not EDU_WRITE_ENABLED or path not in {"/api/Journals/Next/Values", "/api/SuggestedModules/Module"}:
            raise ReadError("configuration", "Запись в Edu отключена.")
        request = Request(EDU_BASE + path, data=json.dumps(payload, ensure_ascii=False).encode(),
                          headers={**self.reader.transport.headers, "Content-Type": "application/json"}, method="POST")
        try:
            with self.reader.transport.opener.open(request, timeout=30) as response:
                return f"http_{response.status}"
        except HTTPError as error:
            return f"http_{error.code}"
        except (TimeoutError, URLError, OSError):
            return "response_unknown"


def document_digest(module, file_id, reader=None):
    """Read an existing module attachment by its verified official file ID."""
    context = Context.from_key(module["context"])
    require(context.kind == "edu" and file_id.isdecimal())
    reader = reader or EduReader(context)
    detail = reader.module(module["external_id"])
    source = detail["module"]
    require(str(source["suggestedModuleID"]) == module["external_id"]
            and str(source["educationSpaceID"]) == context.space)
    matches = [f for f in source.get("files") or [] if str(f.get("fileID")) == file_id]
    require(len(matches) == 1)
    item = matches[0]
    require(not item.get("link") and item.get("size") and 0 < item["size"] <= MAX_FILE
            and (item.get("fileFormat") or "").lower() in (".pdf", ".docx"))
    url = EDU_BASE + "/api/SuggestedModules/Files/Download?" + urlencode({"isDownload": "true", "fileID": file_id})
    try:
        request = Request(url, headers={**reader.transport.headers, "Accept": "application/octet-stream"}, method="GET")
        with reader.transport.opener.open(request, timeout=20) as response:
            content = response.read(MAX_FILE + 1)
            require(response.status == 200 and len(content) == item["size"] and len(content) <= MAX_FILE)
            return sha256(content).hexdigest()
    except (HTTPError, URLError, TimeoutError, OSError) as error:
        raise ReadError("network", "Скачивание документа Edu недоступно.") from error

def published_move(module, target, expected, reader=None):
    """Verify publication in the official calendar, including a replaced row."""
    context = Context.from_key(module["context"])
    require(context.kind == "edu" and target["planRowID"] and target["groupID"] and target["raspRowID"])
    reader = reader or EduReader(context)
    start, end = when(expected["start"]), when(expected["end"])
    period = start.date().replace(day=1)
    original_period = when(target["originalStart"]).date().replace(day=1)
    current = reader.calendar(period)
    relevant = [e for e in records(current, "raspList")
                if str((e.get("info") or {}).get("moduleID")) == module["external_id"]
                and str((e.get("info") or {}).get("moduleDisID")) == target["planRowID"]
                and target["groupID"] in {str(g) for g in (e.get("groupsIDs") or [])}
                and not e.get("hide")]
    module_plan = [{"external_id": module["external_id"], "plan": [{"external_id": target["planRowID"]}]}]
    def matching(schedules=None):
        lessons, _ = calendar_events({"raspList": relevant}, module_plan, context, period, schedules)
        return [l for l in lessons if l["group_external_id"] == target["groupID"]
                and l["starts_at"] == start and l["ends_at"] == end and l["room"] == expected["room"]]
    matched = matching()
    if len(matched) == 1 and not matched[0]["rasp_row_id"]:
        matched = matching({target["groupID"]: records(reader.group_schedule(target["groupID"]), "rasp")})
    require(len(matched) == 1 and matched[0]["rasp_row_id"])
    # The old event must no longer appear at its old time, including across months.
    old_calendar = current if original_period == period else reader.calendar(original_period)
    for event in records(old_calendar, "raspList"):
        if (target["raspRowID"] in {str(r) for r in (event.get("raspItemsIDs") or [])}
                and target["groupID"] in {str(g) for g in (event.get("groupsIDs") or [])}):
            require(when(event["start"]) == start and when(event["end"]) == end
                    and text((event.get("info") or {}).get("aud")) == expected["room"] and not event.get("hide"))
    return {"raspRowID": matched[0]["rasp_row_id"], "groupID": target["groupID"],
            "start": expected["start"], "end": expected["end"], "room": expected["room"]}
