from pathlib import Path

import psycopg

from app.config import DATABASE_URL


def migrate() -> None:
    folder = Path(__file__).resolve().parents[1] / "migrations"
    with psycopg.connect(DATABASE_URL) as conn:
        conn.execute("SELECT pg_advisory_xact_lock(2026121901)")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations "
            "(name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
        )
        for migration in sorted(folder.glob("*.sql")):
            if conn.execute(
                "SELECT 1 FROM schema_migrations WHERE name = %s", (migration.name,)
            ).fetchone():
                continue
            conn.execute(migration.read_text(encoding="utf-8"))
            conn.execute("INSERT INTO schema_migrations(name) VALUES (%s)", (migration.name,))
            print(f"Applied {migration.name}")


if __name__ == "__main__":
    migrate()
