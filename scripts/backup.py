#!/usr/bin/env python3
"""Offline PostgreSQL backup/restore with snapshot and attachment verification."""
import argparse
import hashlib
import json
import os
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict


def digest_file(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def inventory(conn):
    tables = conn.execute("SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename").fetchall()
    counts = {name: conn.execute(sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(name))).fetchone()[0]
              for name, in tables}
    mode, = conn.execute("SELECT mode FROM deployment_source WHERE singleton=1").fetchone()
    conn.execute("SET LOCAL TIME ZONE 'UTC'")
    academic = hashlib.sha256()
    for table in ("accounts", "assignments", "work_drafts", "work_versions", "materials", "material_versions",
                  "grade_entries", "grade_history", "move_requests", "transfer_jobs", "transfer_rows", "transfer_audit", "access_audit"):
        if table not in counts:
            continue
        value = sql.SQL("(to_jsonb(t) - 'file_content')::text") if table == "material_versions" else sql.SQL("to_jsonb(t)::text")
        query = sql.SQL('SELECT {value} FROM {table} AS t ORDER BY {value} COLLATE "C"').format(value=value, table=sql.Identifier(table))
        academic.update((table + "\n").encode())
        with conn.cursor(name="backup_inventory") as cursor:
            cursor.execute(query)
            for row, in cursor:
                academic.update((row + "\n").encode())
    files = hashlib.sha256()
    for file_id, data, expected in conn.execute(
        "SELECT id,file_content,content->>'sha256' FROM material_versions WHERE file_content IS NOT NULL ORDER BY id"
    ):
        actual = hashlib.sha256(data).hexdigest()
        if actual != expected:
            raise RuntimeError("Контрольная сумма вложения не совпадает")
        files.update(f"{file_id}:{actual}\n".encode())
    return {"mode": mode, "table_counts": counts, "attachments_sha256": files.hexdigest(), "records_sha256": academic.hexdigest()}


def pg(command, dsn, *args):
    # The connection string may contain credentials. Keep it out of argv and
    # ensure the PostgreSQL utility never inherits the Edu credential variables.
    env = {key: value for key, value in os.environ.items() if key.startswith("PG") or key in {"PATH", "LANG", "LC_ALL"}}
    names = {"dbname": "PGDATABASE", "host": "PGHOST", "hostaddr": "PGHOSTADDR", "port": "PGPORT",
             "user": "PGUSER", "password": "PGPASSWORD", "sslmode": "PGSSLMODE",
             "sslrootcert": "PGSSLROOTCERT", "sslcert": "PGSSLCERT", "sslkey": "PGSSLKEY",
             "connect_timeout": "PGCONNECT_TIMEOUT", "service": "PGSERVICE"}
    parameters = conninfo_to_dict(dsn)
    if parameters.keys() - names.keys():
        raise RuntimeError("Неподдерживаемые параметры подключения для резервирования")
    env.update({names[key]: value for key, value in parameters.items()})
    if command == "pg_restore":
        args = ("--dbname=" + env["PGDATABASE"], *args)
    subprocess.run([command, *args], env=env, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def backup(dsn, mode, directory):
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if directory.stat().st_mode & 0o077:
        raise RuntimeError("Каталог резервных копий должен иметь права 0700")
    with tempfile.TemporaryDirectory(dir=directory, prefix=".pending-") as temporary:
        tmp = Path(temporary)
        dump = tmp / "database.dump"
        with psycopg.connect(dsn, connect_timeout=5) as conn:
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            snapshot, = conn.execute("SELECT pg_export_snapshot()").fetchone()
            manifest = inventory(conn)
            if manifest["mode"] != mode:
                raise RuntimeError("Режим базы не соответствует выбранному источнику")
            pg("pg_dump", dsn, "--format=custom", "--no-owner", "--no-acl", "--snapshot=" + snapshot, "--file=" + str(dump))
        manifest["dump_sha256"] = digest_file(dump)
        manifest["created_at"] = datetime.now(timezone.utc).isoformat()
        (tmp / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
        for path in (dump, tmp / "manifest.json"):
            with path.open("rb") as stream:
                os.fsync(stream.fileno())
        target = directory / (mode + "-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ"))
        tmp.rename(target)
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    print(target)


def restore(dsn, mode, directory):
    dump = directory / "database.dump"
    manifest = json.loads((directory / "manifest.json").read_text())
    if manifest["mode"] != mode or manifest["dump_sha256"] != digest_file(dump):
        raise RuntimeError("Режим или контрольная сумма резервной копии не совпадает")
    with psycopg.connect(dsn, connect_timeout=5) as conn:
        if conn.execute("SELECT 1 FROM pg_tables WHERE schemaname='public' LIMIT 1").fetchone():
            raise RuntimeError("Восстановление разрешено только в пустую отдельную базу")
    pg("pg_restore", dsn, "--single-transaction", "--exit-on-error", "--no-owner", "--no-acl", str(dump))
    with psycopg.connect(dsn, connect_timeout=5) as conn:
        actual = inventory(conn)
        keys = ("mode", "table_counts", "attachments_sha256")
        if any(actual[key] != manifest[key] for key in keys) or ("records_sha256" in manifest and actual["records_sha256"] != manifest["records_sha256"]):
            raise RuntimeError("Восстановленная база не совпадает со снимком")
        conn.execute("DELETE FROM sessions")
        conn.execute("DELETE FROM login_attempt_limits")
    print("Восстановление подтверждено; все прежние сессии отозваны")


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("backup", "restore"))
    parser.add_argument("mode", choices=("fixture", "edu"))
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    dsn = os.environ.get("DATABASE_URL")
    if not dsn:
        parser.error("Укажите DATABASE_URL для выбранной базы")
    try:
        (backup if args.action == "backup" else restore)(dsn, args.mode, args.directory.resolve())
    except (OSError, ValueError, RuntimeError, psycopg.Error, subprocess.SubprocessError) as error:
        # Do not log DSNs, SQL, database contents or external credentials.
        if isinstance(error, RuntimeError):
            print(str(error))
        else:
            print(f"Операция завершилась ошибкой ({type(error).__name__})")
        raise SystemExit(1)


if __name__ == "__main__":
    main()
