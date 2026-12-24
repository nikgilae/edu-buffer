from psycopg import Connection

from app.domain.calendar import lesson_local

LESSON_SELECT = """
    SELECT l.id, l.module_id, m.name AS module_name, l.group_id,
           g.name AS group_name, l.teacher_id, l.teacher_name,
           l.starts_at, l.ends_at, l.room, l.plan_row_id, l.calendar_title, l.calendar_theme,
           l.source_context, l.rasp_row_id, l.rasp_row_ids, l.review_reason, l.synced_at,
           l.external_teacher_id, g.external_id AS group_external_id, p.external_id AS plan_external_id,
           p.position, p.discipline, p.topic, p.meeting_type, p.description, p.hours
    FROM lessons l
    JOIN modules m ON m.id = l.module_id
    JOIN groups g ON g.id = l.group_id
    JOIN plan_rows p ON p.id = l.plan_row_id AND p.module_id = l.module_id
"""
LESSON_SCOPE = """
    EXISTS (
      SELECT 1 FROM assignments a
      WHERE a.account_id = %s AND a.module_id = l.module_id
      AND (a.group_ids IS NULL OR l.group_id = ANY(a.group_ids))
      AND (a.lesson_ids IS NULL OR l.id = ANY(a.lesson_ids))
    )
"""


def visible_modules(conn: Connection, user: dict) -> list[dict]:
    if user["role"] == "responsible":
        return conn.execute("SELECT * FROM modules ORDER BY name, id").fetchall()
    return conn.execute(
        """SELECT m.* FROM modules m JOIN assignments a ON a.module_id = m.id
           WHERE a.account_id = %s ORDER BY m.name, m.id""",
        (user["id"],),
    ).fetchall()


def visible_lessons(conn: Connection, user: dict, lesson_id: str | None = None) -> list[dict]:
    clauses, params = ["l.calendar_active", "p.source_active"], []
    if user["role"] != "responsible":
        clauses.append(LESSON_SCOPE)
        params.append(user["id"])
    if lesson_id is not None:
        clauses.append("l.id = %s")
        params.append(lesson_id)
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    rows = conn.execute(LESSON_SELECT + where + " ORDER BY l.starts_at, l.id", params).fetchall()
    if user["role"] != "responsible":
        for row in rows:
            # Full event row sets are useful to the responsible role during
            # reconciliation; a teacher only needs the selected row of their pair.
            row["rasp_row_ids"] = [row["rasp_row_id"]] if row["rasp_row_id"] else []
    return [lesson_local(row) for row in rows]


def visible_groups(conn: Connection, user: dict, module_id: str) -> list[dict]:
    base = """SELECT g.id, g.name FROM module_groups mg
              JOIN groups g ON g.id = mg.group_id WHERE mg.module_id = %s"""
    params = [module_id]
    if user["role"] != "responsible":
        base += """
          AND EXISTS (
            SELECT 1 FROM assignments a
            WHERE a.account_id = %s AND a.module_id = mg.module_id
              AND (a.group_ids IS NULL OR mg.group_id = ANY(a.group_ids))
              AND (a.lesson_ids IS NULL OR EXISTS (
                SELECT 1 FROM lessons l WHERE l.module_id = mg.module_id
                AND l.group_id = mg.group_id AND l.calendar_active AND l.id = ANY(a.lesson_ids)
              ))
          )"""
        params.append(user["id"])
    return conn.execute(base + " ORDER BY g.name, g.id", params).fetchall()


def visible_plan(conn: Connection, user: dict, module_id: str, lessons: list[dict]) -> list[dict]:
    full = user["role"] == "responsible" or conn.execute(
        "SELECT 1 FROM assignments WHERE account_id = %s AND module_id = %s AND group_ids IS NULL AND lesson_ids IS NULL",
        (user["id"], module_id),
    ).fetchone()
    rows = conn.execute(
        """SELECT p.id AS plan_row_id, p.position, p.discipline, p.topic, p.meeting_type, p.description,
                  p.hours, p.external_id, COALESCE(p.teacher_name, (SELECT l.teacher_name FROM lessons l
                    WHERE l.plan_row_id = p.id AND l.calendar_active ORDER BY l.id LIMIT 1), '') AS teacher_name
           FROM plan_rows p WHERE p.module_id = %s AND p.source_active ORDER BY p.position, p.id""", (module_id,)
    ).fetchall()
    if full:
        return rows
    allowed = {lesson["plan_row_id"] for lesson in lessons}
    return [row for row in rows if row["plan_row_id"] in allowed]


def module_catalog(conn: Connection, user: dict) -> list[dict]:
    lessons = visible_lessons(conn, user)
    return [
        {
            **module,
            "groups": visible_groups(conn, user, module["id"]),
            "lesson_count": sum(lesson["module_id"] == module["id"] for lesson in lessons),
        }
        for module in visible_modules(conn, user)
    ]
