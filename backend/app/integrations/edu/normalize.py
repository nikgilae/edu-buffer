"""Validate source identities before converting calendar events and Next journals."""

import hashlib
import math
from datetime import datetime, date
from decimal import Decimal, InvalidOperation

from app.config import MOSCOW
from app.integrations.edu.reader import ReadError


def invalid():
    return ReadError("contract", "Ответ Edu содержит неполные или некорректные данные")


def records(data: dict, field: str) -> list[dict]:
    result = data.get(field)
    if not isinstance(result, list) or any(not isinstance(item, dict) for item in result):
        raise invalid()
    return result


def key(value) -> str:
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise invalid()
    result = str(value)
    if not result.isdigit() or int(result) <= 0:
        raise invalid()
    return result


def maybe_key(value) -> str | None:
    return key(value) if value not in (None, "", 0, "0") else None


def text(value, default="") -> str:
    return value.strip() if isinstance(value, str) and value.strip() else default


def when(value) -> datetime:
    if not isinstance(value, str):
        raise invalid()
    try:
        result = datetime.fromisoformat(value)
    except ValueError as error:
        raise invalid() from error
    return (result.replace(tzinfo=MOSCOW) if result.tzinfo is None else result.astimezone(MOSCOW))


def index_by(items, field):
    result = {}
    for item in items:
        identifier = key(item.get(field))
        if identifier in result:
            raise invalid()
        result[identifier] = item
    return result


def normalize_module(entry, detail, versions, types, context):
    module = detail.get("module")
    if not isinstance(module, dict):
        raise invalid()
    module_id = key(entry.get("id"))
    if key(module.get("suggestedModuleID")) != module_id or key(module.get("educationSpaceID")) != context.space:
        raise invalid()
    if module.get("isDelete") or not text(module.get("name")):
        raise invalid()
    records(versions, "versions")
    plan = []
    positions = set()
    for row in records(module, "disciplines"):
        if row.get("isDelete"):
            continue
        if key(row.get("suggestedModuleID")) != module_id:
            raise invalid()
        row_id = key(row.get("suggestedModuleDisciplineID"))
        try:
            position = int(row.get("order"))
            hours = Decimal(str(row.get("duration")))
        except (ValueError, TypeError, InvalidOperation) as error:
            raise invalid() from error
        if position < 1 or not hours.is_finite() or hours <= 0 or hours > 999 or position in positions:
            raise invalid()
        positions.add(position)
        type_id = key(row.get("typeID"))
        names = [text(teacher.get("fullName") or teacher.get("fio")) for teacher in records(row, "teachers")]
        plan.append({
            "external_id": row_id, "position": position,
            "discipline": text(row.get("discipline"), module["name"]),
            "topic": text(row.get("theme"), "Тема не указана"),
            "meeting_type": types.get(type_id, f"Тип встречи {type_id}"),
            "description": text(row.get("description")),
            "hours": hours, "teacher_name": ", ".join(filter(None, names)),
        })
    if len({row["external_id"] for row in plan}) != len(plan):
        raise invalid()
    return {
        "external_id": module_id, "name": module["name"],
        "annotation": text(module.get("annotation")),
        "education_space": text(entry.get("educationSpace"), "Школа Икс"),
        "external_version": str(module["version"]) if module.get("version") is not None else None,
        "plan": plan,
    }


def confirmed_schedule_row(schedule, group_id, row_ids, teacher_ids, start, end):
    """Use an independent group schedule only when it proves one row and teacher."""
    candidates = set()
    for row in schedule:
        row_id = str(row.get("код"))
        teacher_id = str(row.get("кодПреподавателя"))
        if row_id not in row_ids or teacher_id not in teacher_ids or str(row.get("кодГруппы")) != group_id:
            continue
        try:
            same_time = when(row.get("датаНачала")) == start and when(row.get("датаОкончания")) == end
        except ReadError:
            continue
        if same_time:
            candidates.add((row_id, teacher_id))
    return next(iter(candidates)) if len(candidates) == 1 else None


def calendar_events(data, modules, context, period, group_schedules=None):
    """Return one local lesson per resolvable group; preserve ambiguous row candidates."""
    lessons, issues = [], []
    module_map = {module["external_id"]: module for module in modules}
    group_schedules = group_schedules or {}
    seen = set()
    for event in records(data, "raspList"):
        info = event.get("info")
        if not isinstance(info, dict):
            raise invalid()
        if event.get("isClassicItem"):
            continue
        module_id = maybe_key(info.get("moduleID"))
        plan_id = maybe_key(info.get("moduleDisID"))
        if module_id is None:
            continue
        if module_id not in module_map:
            issues.append({"module_external_id": module_id, "reason": "Модуль отсутствует в разрешённом каталоге Edu"})
            continue
        if plan_id not in {
            row["external_id"] for row in module_map[module_id]["plan"]
        }:
            issues.append({"module_external_id": module_id, "plan_external_id": plan_id,
                           "reason": "Строка плана календаря отсутствует в карточке модуля"})
            continue
        if key(info.get("educationSpaceID")) != context.space:
            issues.append({"module_external_id": module_id, "reason": "Другое образовательное пространство"})
            continue
        start, end = when(event.get("start")), when(event.get("end"))
        if start.date().replace(day=1) != period or end <= start:
            raise invalid()
        rows = event.get("raspItemsIDs")
        group_list = event.get("groupsIDs")
        teacher_list = event.get("teachersIDs")
        if not all(isinstance(items, list) for items in (rows, group_list, teacher_list)):
            raise invalid()
        row_ids = sorted({key(value) for value in rows})
        group_ids = sorted({key(value) for value in group_list})
        teacher_ids = {identifier for value in teacher_list if (identifier := maybe_key(value)) is not None}
        if not row_ids or not group_ids:
            issues.append({"module_external_id": module_id, "reason": "У события нет ключей строк или групп"})
            continue
        group_entries = records(info, "groups")
        teacher_entries = records(info, "teachers")
        # The live calendar can omit nested row IDs even for an unambiguous
        # event. The three top-level ID lists then identify a single pair.
        single_pair = (
            len(row_ids) == len(group_ids) == len(teacher_ids) == 1
            and len(group_entries) == len(teacher_entries) == 1
            and str(group_entries[0].get("groupID")) == group_ids[0]
            and str(teacher_entries[0].get("teacherID")) in teacher_ids
            and all(item.get("raspItemID") is None for item in group_entries + teacher_entries)
            and maybe_key(info.get("groupID")) is None
            and maybe_key(info.get("teacherID")) is None
        )
        for group_id in group_ids:
            group_entries_for_id = [item for item in group_entries if key(item.get("groupID")) == group_id]
            candidates = {
                str(item["raspItemID"]) for item in group_entries_for_id
                if str(item.get("raspItemID")) in row_ids
            }
            if not candidates and (single_pair or (len(row_ids) == len(group_ids) == 1 and maybe_key(info.get("groupID")) == group_id)):
                candidates = {row_ids[0]}
            selected = next(iter(candidates)) if len(candidates) == 1 else None
            teachers = [item for item in teacher_entries if str(item.get("raspItemID")) == selected and str(item.get("teacherID")) in teacher_ids]
            teachers_by_id = {key(item.get("teacherID")): text(item.get("fullName") or item.get("name")) for item in teachers}
            if single_pair:
                teacher = teacher_entries[0]
                teachers_by_id[key(teacher.get("teacherID"))] = text(teacher.get("fullName") or teacher.get("name"))
            if not teachers_by_id and selected and str(info.get("raspItemID")) == selected and str(info.get("teacherID")) in teacher_ids:
                teachers_by_id[key(info["teacherID"])] = text(info.get("teacherFullName") or info.get("teacherName"))
            if (selected is None or len(teachers_by_id) != 1) and group_id in group_schedules:
                confirmed = confirmed_schedule_row(group_schedules[group_id], group_id, candidates or row_ids,
                                                   teacher_ids, start, end)
                if confirmed:
                    confirmed_row, confirmed_teacher = confirmed
                    if not teachers_by_id or confirmed_teacher in teachers_by_id:
                        selected = confirmed_row
                        teachers_by_id = {confirmed_teacher: next((text(item.get("fullName") or item.get("name"))
                                          for item in teacher_entries if str(item.get("teacherID")) == confirmed_teacher), "")}
            teacher_id = next(iter(teachers_by_id)) if len(teachers_by_id) == 1 else None
            reason = None
            if selected is None:
                reason = "Неоднозначная строка календаря для группы. Требуется сверка."
            elif teacher_id is None:
                reason = "Неоднозначный преподаватель строки календаря. Требуется сверка."
            elif info.get("showJournal") is False:
                reason = "Источник ограничивает доступ к журналу этой пары."
            group_name = next((text(item.get("name")) for item in group_entries_for_id if text(item.get("name"))), f"Группа {group_id}")
            if selected:
                external_key = f"row:{selected}:group:{group_id}"
            else:
                digest = hashlib.sha256(f"{module_id}:{plan_id}:{','.join(row_ids)}".encode()).hexdigest()[:20]
                external_key = f"review:{digest}:group:{group_id}"
            if external_key in seen:
                raise invalid()
            seen.add(external_key)
            if reason:
                issues.append({"module_external_id": module_id, "group_external_id": group_id, "row_ids": row_ids, "reason": reason})
            lessons.append({
                "external_key": external_key, "rasp_row_id": selected, "rasp_row_ids": row_ids,
                "module_external_id": module_id, "plan_external_id": plan_id,
                "group_external_id": group_id, "group_name": group_name,
                "external_teacher_id": teacher_id,
                "teacher_name": teachers_by_id.get(teacher_id) or "Требуется сверка",
                "starts_at": start, "ends_at": end, "room": text(info.get("aud")),
                "calendar_title": text(event.get("name"), None),
                "calendar_theme": info["theme"].strip() if isinstance(info.get("theme"), str) else None,
                "review_reason": reason,
            })
    return lessons, issues


def normalize_journal(data: dict, group_id: str, lesson_date: date) -> dict:
    groups = index_by(records(data, "groups"), "groupID")
    if group_id not in groups:
        raise ReadError("review", "Состав полученного журнала не совпадает с группой занятия")
    all_students = index_by(records(data, "students"), "studentID")
    students = {sid: item for sid, item in all_students.items() if key(item.get("groupID")) == group_id}
    dates = index_by(records(data, "dates"), "dateID")
    columns = []
    for date_id, item in dates.items():
        if not isinstance(item.get("onlyMarks"), bool):
            raise invalid()
        if when(item.get("value")).date() == lesson_date:
            columns.append({"date_id": date_id, "label": text(item.get("text"), lesson_date.isoformat()), "only_marks": item["onlyMarks"], "type_id": item.get("typeID")})
    attendance = [item for item in columns if not item["only_marks"]]
    marks = [item for item in columns if item["only_marks"]]
    if len(attendance) > 1 or not columns:
        raise ReadError("review", "Колонка журнала на дату пары не определена однозначно")
    date_id = attendance[0]["date_id"] if attendance else None
    statuses = {
        key(data.get("nullValueID")): ("present", "Присутствовал"),
        key(data.get("passValueID")): ("absent", "Отсутствовал"),
        key(data.get("onlineValueID")): ("online", "Онлайн"),
    }
    if len(statuses) != 3:
        raise invalid()
    for item in records(data, "validPassesValues"):
        status_id = key(item.get("id"))
        if status_id in statuses:
            raise invalid()
        statuses[status_id] = ("excused", text(item.get("value"), f"Статус {status_id}"))
    values = {}
    for item in records(data, "values"):
        sid, did = key(item.get("studentID")), key(item.get("dateID"))
        if sid not in all_students or did not in dates or (sid, did) in values:
            raise invalid()
        values[sid, did] = item
    rows = []
    for sid, student in students.items():
        entry = values.get((sid, date_id), {})
        raw_value = entry.get("valueID")
        value_id = str(raw_value) if raw_value is not None else None
        if date_id is None:
            status, label = "not_applicable", "Колонки посещаемости нет"
        elif value_id is None:
            status, label = "unmarked", "Не отмечено"
        else:
            status, label = statuses.get(value_id, ("unknown", f"Статус Edu {value_id}"))
        row_marks = []
        for column in marks:
            mark = values.get((sid, column["date_id"]), {}).get("mark")
            if mark is not None and (isinstance(mark, bool) or not isinstance(mark, (int, float)) or not math.isfinite(mark)):
                raise invalid()
            row_marks.append({"date_id": column["date_id"], "mark": mark})
        rows.append({"student_id": sid, "name": text(student.get("fullName") or student.get("fio"), f"Студент {sid}"),
                     "group_id": group_id, "value_id": value_id, "status": status, "label": label, "marks": row_marks})
    return {
        "group": {"external_id": group_id, "name": text(groups[group_id].get("name"))},
        "attendance_column": attendance[0] if attendance else None, "mark_columns": marks, "students": rows,
        "status_dictionary": [{"value_id": identifier, "status": value[0], "label": value[1]} for identifier, value in statuses.items()],
        "source_allows_edit": data.get("allowEdit") is True,
        "source_blocked": bool(data.get("blockMessage")),
    }
