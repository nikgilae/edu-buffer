"""Persist the source mode of a deployment database to prevent mixing sources."""

from app.config import READ_SOURCE


def verify_mode(conn):
    row = conn.execute("SELECT mode FROM deployment_source WHERE singleton=1").fetchone()
    if not row:
        raise RuntimeError("База не инициализирована. Выполните миграции и app.seed.")
    if row[0] != READ_SOURCE:
        raise RuntimeError("Режим источника базы отличается от EDU_READ_SOURCE. Используйте отдельную базу.")


def initialize_mode(conn):
    previous = conn.execute("SELECT mode FROM deployment_source WHERE singleton=1").fetchone()
    if previous:
        verify_mode(conn)
        return
    contexts = conn.execute("SELECT DISTINCT split_part(source_context, ':', 1) FROM modules WHERE source_context IS NOT NULL").fetchall()
    if any(row[0] != READ_SOURCE for row in contexts):
        raise RuntimeError("В базе уже есть данные другого источника. Используйте отдельную базу.")
    if READ_SOURCE == "edu" and (
        conn.execute("SELECT 1 FROM modules WHERE source_context IS NULL LIMIT 1").fetchone()
        or conn.execute("SELECT 1 FROM accounts WHERE login IN ('responsible.demo','teacher.demo','teacher.other') LIMIT 1").fetchone()
    ):
        raise RuntimeError("Для штатного источника нужна отдельная база без демоданных.")
    conn.execute("INSERT INTO deployment_source(mode) VALUES(%s)", (READ_SOURCE,))
