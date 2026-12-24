import json
import os
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

from app.config import DATABASE_URL, ROOT, DEMO_NOW, READ_SOURCE
from app.storage.source_mode import initialize_mode
from app.integrations.edu.reader import context_for
from app.integrations.edu.sync import refresh, refresh_state
from app.domain.security import hash_password


def seed() -> None:
    demo = READ_SOURCE == "fixture"
    fixture = json.loads((ROOT / "fixtures/demo.json").read_text(encoding="utf-8")) if demo else {}
    credentials_env = "EDU_BUFFER_DEMO_CREDENTIALS_FILE" if demo else "EDU_BUFFER_LIVE_CREDENTIALS_FILE"
    credentials_file = "demo-credentials.json" if demo else "edu-credentials.json"
    path = Path(os.environ.get(credentials_env, ROOT / ".local" / credentials_file))
    generated = {}
    with psycopg.connect(DATABASE_URL) as conn:
        conn.execute("SELECT pg_advisory_xact_lock(2026121902)")
        initialize_mode(conn)
        for table, rows in fixture.items():
            columns = list(rows[0])
            statement = sql.SQL("INSERT INTO {} ({}) VALUES ({}) ON CONFLICT DO NOTHING").format(
                sql.Identifier(table),
                sql.SQL(", ").join(map(sql.Identifier, columns)),
                sql.SQL(", ").join(sql.Placeholder() for _ in columns),
            )
            for row in rows:
                conn.execute(statement, [row[column] for column in columns])
        accounts = [
            ("responsible.demo", "Даниил (демо)", "responsible", None),
            ("teacher.demo", "Иван Петров", "teacher", "M1"),
            ("teacher.other", "Мария Кузнецова", "teacher", "M2"),
        ] if demo else [("responsible.local", "Ответственный Edu Buffer", "responsible", None)]
        for login, name, role, module in accounts:
            if conn.execute("SELECT 1 FROM accounts WHERE login = %s", (login,)).fetchone():
                continue
            account_id = uuid4()
            password = secrets.token_urlsafe(18)
            conn.execute(
                """INSERT INTO accounts(id, login, display_name, password_hash, role, expires_at)
                  VALUES (%s, %s, %s, %s, %s, %s)""",
                (account_id, login, name, hash_password(password), role,
                 datetime.now(timezone.utc) + timedelta(days=30)),
            )
            if module:
                conn.execute(
                    "INSERT INTO assignments(account_id, module_id) VALUES (%s, %s)",
                    (account_id, module),
                )
            generated[login] = password
        if generated:
            path.parent.mkdir(parents=True, exist_ok=True)
            saved = json.loads(path.read_text()) if path.exists() else {}
            saved.update(generated)
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as file:
                json.dump(saved, file, indent=2)
                file.write("\n")
            os.chmod(path, 0o600)
    # Prepare the synthetic Edu snapshots once. Existing assignments and source
    # snapshots are preserved on subsequent restarts. Live reads are explicit.
    if not demo:
        print(f"Локальный ответственный готов. Данные входа: {path}")
        return
    with psycopg.connect(DATABASE_URL, row_factory=dict_row) as conn:
        period = DEMO_NOW.date().replace(day=1)
        context = context_for(period, "fixture")
        if not refresh_state(conn, context.key, period)["last_success_at"]:
            result = refresh(conn, period, "fixture")
            if result["status"] != "ok":
                raise RuntimeError("Не удалось подготовить образцы Edu: " + result["error_message"])
    print(f"Demo data ready. Credentials: {path}")


if __name__ == "__main__":
    seed()
