"""Fresh read-only deployment with no Edu session and no fixture data."""

import http.cookiejar
import json
import os
from pathlib import Path
import socket
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from urllib.request import Request, build_opener, HTTPCookieProcessor
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from app.config import DATABASE_URL


class PilotSetupTest(unittest.TestCase):
    def test_isolated_edu_bootstrap_without_credentials(self):
        database = "test_edu_pilot_" + uuid4().hex[:12]
        with psycopg.connect(DATABASE_URL, autocommit=True) as conn:
            conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database)))
        self.addCleanup(self.drop_database, database)
        target = make_conninfo(DATABASE_URL, dbname=database)
        with tempfile.TemporaryDirectory(prefix="edu-pilot-") as directory:
            credentials_path = Path(directory) / "credentials.json"
            environment = {**os.environ, "DATABASE_URL": target, "EDU_READ_SOURCE": "edu",
                           "EDU_BUFFER_LIVE_CREDENTIALS_FILE": str(credentials_path)}
            for name in ("EDU_ACCESS_TOKEN", "EDU_COOKIE", "EDU_FP", "EDU_CLIENT_VERSION", "EDU_CURRENT_PATH", "EDU_USER_ID"):
                environment.pop(name, None)
            for module in ("app.migrate", "app.seed", "app.seed"):
                result = subprocess.run([sys.executable, "-m", module], env=environment,
                                        capture_output=True, timeout=30)
                self.assertEqual(result.returncode, 0, result.stderr.decode()[-1500:])
            self.assertEqual(stat.S_IMODE(credentials_path.stat().st_mode), 0o600)
            credentials = json.loads(credentials_path.read_text())
            self.assertEqual(list(credentials), ["responsible.local"])
            with psycopg.connect(target) as conn:
                self.assertEqual(conn.execute("SELECT mode FROM deployment_source").fetchone()[0], "edu")
                self.assertEqual(conn.execute("SELECT login FROM accounts").fetchall(), [("responsible.local",)])
                for table in ("modules", "groups", "lessons", "assignments", "edu_journals", "edu_refreshes"):
                    self.assertEqual(conn.execute(sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(table))).fetchone()[0], 0)
            wrong = subprocess.run([sys.executable, "-m", "app.seed"], env={**environment, "EDU_READ_SOURCE": "fixture"},
                                   capture_output=True, timeout=15)
            self.assertNotEqual(wrong.returncode, 0)
            self.assertIn("Режим источника базы".encode(), wrong.stderr)
            # Start a real-mode API without a token. The refresh is blocked by
            # HttpTransport configuration before any network request to Edu.
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)],
                                    env=environment, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            cookies = http.cookiejar.CookieJar()
            opener = build_opener(HTTPCookieProcessor(cookies))
            def request(path, data=None):
                req = Request(f"http://127.0.0.1:{port}"+path,
                              data=json.dumps(data).encode() if data is not None else None,
                              headers={"Content-Type": "application/json"})
                with opener.open(req, timeout=5) as response:
                    return json.load(response)
            try:
                for _ in range(80):
                    if proc.poll() is not None:
                        self.fail("Штатный локальный API завершился при запуске")
                    try:
                        health = request("/api/health")
                        break
                    except OSError:
                        time.sleep(.15)
                else:
                    self.fail("Штатный локальный API не запустился")
                self.assertEqual(health, {"status": "ok", "mode": "edu-read"})
                request("/api/auth/login", {"login":"responsible.local", "password":credentials["responsible.local"]})
                self.assertEqual({cookie.name for cookie in cookies}, {"edu_buffer_live_session"})
                self.assertEqual(request("/api/admin/catalog"), [])
                status = request("/api/admin/edu/refresh", {"month":"2026-12-01"})
                self.assertEqual((status["source"],status["status"],status["error_code"]), ("edu","error","configuration"))
                self.assertEqual(request("/api/admin/catalog"), [])
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)
            with psycopg.connect(target) as conn:
                self.assertEqual(conn.execute("SELECT count(*) FROM modules").fetchone()[0], 0)
                self.assertEqual(conn.execute("SELECT count(*) FROM edu_journals").fetchone()[0], 0)
                self.assertEqual(conn.execute("SELECT count(*) FROM edu_refreshes WHERE source_context LIKE 'fixture:%'").fetchone()[0], 0)

    @staticmethod
    def drop_database(database):
        with psycopg.connect(DATABASE_URL, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(database)))


class SourceLockTest(unittest.TestCase):
    def test_reads_share_source_lock_but_refresh_remains_exclusive(self):
        from app.work import drafts

        with psycopg.connect(DATABASE_URL, row_factory=psycopg.rows.dict_row) as first:
            user = first.execute("SELECT id,role FROM accounts WHERE login='teacher.demo'").fetchone()
            source = first.execute("SELECT source_context FROM modules WHERE id='M1'").fetchone()["source_context"]
            drafts.view(first, user, "plan", "M1")
            with psycopg.connect(DATABASE_URL, row_factory=psycopg.rows.dict_row) as second:
                second.execute("SET LOCAL lock_timeout='500ms'")
                # Two readers do not serialize through the whole source context.
                drafts.view(second, user, "plan", "M1")
                self.assertFalse(second.execute("SELECT pg_try_advisory_xact_lock(hashtextextended(%s,0)) AS acquired", (source,)).fetchone()["acquired"])
            first.rollback()
        with psycopg.connect(DATABASE_URL) as third:
            self.assertTrue(third.execute("SELECT pg_try_advisory_xact_lock(hashtextextended(%s,0))", (source,)).fetchone()[0])
