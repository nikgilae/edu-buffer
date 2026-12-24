from datetime import date, timedelta

from fastapi import APIRouter, HTTPException

from app.api.dependencies import Db, User
from app.config import DEMO_NOW, display_now
from app.domain.calendar import Mode, View, date_bounds
from app.storage.catalog import module_catalog, visible_lessons, visible_plan, visible_modules
from app.integrations.edu.sync import read_journal, refresh_state, refresh
from app.integrations.edu.reader import Context, context_for

router = APIRouter(tags=["learning"])


@router.get("/home")
def home(conn: Db, user: User):
    lessons = visible_lessons(conn, user)
    today = display_now()
    return {
        "demo_date": today.date(),
        "demo_now": today,
        "modules": module_catalog(conn, user),
        "next_lesson": next((lesson for lesson in lessons if lesson["starts_at"] >= today), None),
        "lessons": lessons,
    }


@router.get("/modules")
def modules(conn: Db, user: User):
    return module_catalog(conn, user)


@router.get("/modules/{module_id}")
def module(module_id: str, conn: Db, user: User):
    selected = next((item for item in module_catalog(conn, user) if item["id"] == module_id), None)
    if selected is None:
        raise HTTPException(404, "Модуль не найден")
    lessons = [item for item in visible_lessons(conn, user) if item["module_id"] == module_id]
    plan = visible_plan(conn, user, module_id, lessons)
    source = None
    if selected["source_context"]:
        source = conn.execute(
            """SELECT status, last_success_at, last_attempt_at, error_code, error_message
               FROM edu_refreshes WHERE source_context = %s ORDER BY last_attempt_at DESC LIMIT 1""",
            (selected["source_context"],),
        ).fetchone()
    return {**selected, "lessons": lessons, "plan": plan, "source_state": source}



@router.get("/lessons/{lesson_id}")
def lesson(lesson_id: str, conn: Db, user: User):
    items = visible_lessons(conn, user, lesson_id)
    if not items:
        raise HTTPException(404, "Занятие не найдено")
    return items[0]


@router.get("/lessons/{lesson_id}/journal")
def journal(lesson_id: str, conn: Db, user: User, reload: bool = False):
    items = visible_lessons(conn, user, lesson_id)
    if not items:
        raise HTTPException(404, "Занятие не найдено")
    if items[0]["source_context"]:
        # Recheck the selected group/plan after the calendar refresh lock.
        conn.execute("SELECT pg_advisory_xact_lock_shared(hashtextextended(%s, 0))", (items[0]["source_context"],))
        items = visible_lessons(conn, user, lesson_id)
        if not items:
            raise HTTPException(404, "Занятие не найдено")
    result = read_journal(conn, items[0], reload)
    return {"lesson": items[0], **{key: value for key, value in result.items() if key != "identity"}}


@router.get("/schedule")
def schedule(
    conn: Db,
    user: User,
    selected_date: date | None = None,
    view: View = "list",
    mode: Mode = "mine",
    group_id: str | None = None,
    teacher_id: str | None = None,
):
    selected_date = selected_date or display_now().date()
    first, end = date_bounds(selected_date, view)
    source_contexts = sorted({module["source_context"] for module in visible_modules(conn, user) if module["source_context"]})
    periods = {first.replace(day=1), (end - timedelta(days=1)).replace(day=1)}
    states = []
    for context in source_contexts:
        kind = Context.from_key(context).kind
        for period in sorted(periods):
            state = refresh_state(conn, context, period)
            if state["status"] == "not_loaded" and context_for(period, kind).key == context:
                # Load a previously unseen month only in an already authorized
                # source context; failed attempts are retried by the responsible role.
                conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (context,))
                state = refresh_state(conn, context, period)
                if state["status"] == "not_loaded":
                    state = refresh(conn, period, kind)
            states.append({key: state[key] for key in (
                "source_context", "period", "status", "last_success_at", "last_attempt_at", "error_code", "error_message",
            )})
    # Invitations grant all selected module lessons by default. Group and lesson
    # restrictions apply in both calendar modes, including direct API requests.
    lessons = visible_lessons(conn, user)
    groups = {item["group_id"]: item["group_name"] for item in lessons}
    teachers = {item["teacher_id"]: item["teacher_name"] for item in lessons}
    matching = [
        item for item in lessons
        if (not group_id or item["group_id"] == group_id)
        and (not teacher_id or item["teacher_id"] == teacher_id)
    ]
    return {
        "source_states": states,
        "selected_date": selected_date, "view": view, "mode": mode,
        "from_date": first, "until_date": end,
        "lessons": [item for item in matching if first <= item["date"] < end],
        "nearest": next((item for item in matching if item["date"] >= selected_date), None)
                   or (matching[-1] if matching else None),
        "groups": [{"id": key, "name": value} for key, value in sorted(groups.items())],
        "teachers": [{"id": key, "name": value} for key, value in sorted(teachers.items())],
        "demo_date": display_now().date(),
    }
