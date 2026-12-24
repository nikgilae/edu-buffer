"""Offline API regressions: no PostgreSQL, network or credentials."""
import asyncio
import json
import sqlite3
import unittest
from contextlib import ExitStack
from hashlib import sha256
from unittest.mock import patch
from uuid import UUID

from fastapi import FastAPI
from psycopg.types.json import Jsonb

from app.api import transfer
from app.api.dependencies import current_user, responsible
from app.storage.database import db
from app.transfer import service, simulator


async def request(app, path, body=None, headers=()):
    """Drive an ASGI route in-process, without starting either server."""
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
             "method": "GET" if body is None else "POST", "scheme": "http", "path": path, "query_string": b"",
             "headers": [(b"content-type", b"application/json"), *headers]}
    response = []

    async def receive():
        return {"type": "http.request", "body": json.dumps(body).encode(), "more_body": False}

    async def send(message):
        response.append(message)

    # Inline sync handlers: all dependencies in this ASGI test are in-memory.
    async def inline(fn, *args, **kwargs):
        return fn(*args)

    with patch("anyio.to_thread.run_sync", inline):
        await app(scope, receive, send)
    return response[0]["status"], json.loads(b"".join(m["body"] for m in response[1:]))


class ReadbackTest(unittest.TestCase):
    def setUp(self):
        self.app = FastAPI()
        self.app.include_router(transfer.router, prefix="/api")
        self.owner, job_id, self.row_id = (UUID(int=i) for i in (1, 2, 3))
        self.job = {"id": job_id, "method": "simulator"}
        self.path = f"/api/transfer/accounts/{self.owner}/jobs/{job_id}/send"
        self.app.dependency_overrides[db] = lambda: None
        self.app.dependency_overrides[responsible] = lambda: {"id": UUID(int=4)}
        self.rows = []
        self.destination = {}
        self.writes = []
        self.observed_override = None
        mocks = self.enterContext(ExitStack())
        mocks.enter_context(patch("psycopg.connect", side_effect=AssertionError(
            "Offline transfer tests must not connect to a PostgreSQL database."
        )))
        mocks.enter_context(patch.object(service, "locked_job", return_value=({}, {}, self.job)))
        mocks.enter_context(patch.object(service, "validate_current"))
        mocks.enter_context(patch.object(service, "job_rows", return_value=self.rows))
        mocks.enter_context(patch.object(service, "update_row", side_effect=self.record))
        mocks.enter_context(patch.object(simulator, "read", side_effect=self.read))
        mocks.enter_context(patch.object(simulator, "write", side_effect=self.write))

    def stage(self, target, baseline, expected):
        self.rows[:] = [{"id": self.row_id, "status": "pending", "target": target,
                         "baseline": baseline, "expected": expected, "source_value": baseline}]

    def read(self, conn, account, target, fallback):
        return self.destination.get(simulator.target_key(target), fallback)

    def write(self, conn, account, target, value):
        self.writes.append((target, value))
        self.destination[simulator.target_key(target)] = (
            value if self.observed_override is None else self.observed_override)

    def record(self, conn, owner, actor, job, row, status, message, observed, action, **kwargs):
        row.update(status=status, observed=observed, last_outcome=kwargs.get("outcome"))

    def send(self):
        return asyncio.run(request(self.app, self.path, {"mode": "success", "row_ids": [str(self.row_id)]}))

    def test_attendance_mismatch_is_conflict_without_automatic_retry(self):
        baseline = {"status": "unmarked", "valueID": None}
        expected = {"status": "present", "valueID": "fixture-present"}
        self.stage({"studentID": "fixture-A", "dateID": "fixture-day"}, baseline, expected)
        self.observed_override = {"status": "absent", "valueID": "fixture-absent"}
        status, response = self.send()
        self.assertEqual(status, 200)
        row = response["rows"][0]
        self.assertEqual((row["status"], row["observed"]), ("conflict", self.observed_override))
        self.assertFalse(service.job_complete(response["rows"]))
        self.assertEqual(self.send()[0], 409)
        self.assertEqual(len(self.writes), 1)

    def test_attendance_forward_repeat_and_inverse_preserve_neighbours(self):
        target = {
            "raspRowID": "fixture-lesson-1", "groupID": "fixture-group-A",
            "dateID": "fixture-date-1", "studentID": "fixture-student-A",
        }
        baseline = {"status": "present", "valueID": "fixture-present"}
        expected = {"status": "absent", "valueID": "fixture-absent"}
        key = simulator.target_key(target)
        initial = {
            key: baseline,
            simulator.target_key({**target, "studentID": "fixture-student-B"}): expected,
            simulator.target_key({**target, "raspRowID": "fixture-lesson-2",
                                  "dateID": "fixture-date-2"}): baseline,
        }
        self.destination.update(initial)
        self.assertEqual(self.read(None, self.owner, target, None), baseline)

        self.stage(target, baseline, expected)
        for _ in range(2):
            status, response = self.send()
            self.assertEqual(status, 200)
            row = response["rows"][0]
            self.assertEqual((row["status"], row["observed"]), ("simulated", expected))
            self.assertEqual(self.read(None, self.owner, target, None), expected)
            self.assertEqual(self.destination, {**initial, key: expected})
            self.assertEqual(self.writes, [(target, expected)])

        # Model a separately reconciled restoration, not automatic rollback.
        self.stage(target, expected, baseline)
        for _ in range(2):
            status, response = self.send()
            self.assertEqual(status, 200)
            row = response["rows"][0]
            self.assertEqual((row["status"], row["observed"]), ("simulated", baseline))
            self.assertEqual(self.read(None, self.owner, target, None), baseline)
            self.assertEqual(self.destination, initial)
            self.assertEqual(self.writes, [(target, expected), (target, baseline)])

    def test_plan_unchanged_after_write_requires_review_not_retry(self):
        baseline = {"topic": "Fixture A", "description": "Unchanged"}
        expected = {**baseline, "topic": "Fixture B"}
        self.stage({"planRowID": "fixture-1"}, baseline, expected)
        self.observed_override = baseline
        status, response = self.send()
        self.assertEqual(status, 200)
        self.assertEqual(response["rows"][0]["status"], "review")
        self.assertEqual(response["rows"][0]["observed"], baseline)
        self.assertEqual(self.send()[0], 409)
        self.assertEqual(len(self.writes), 1)

    def test_plan_forward_repeat_and_inverse_preserve_adjacent_row(self):
        target = {"planRowID": "fixture-1"}
        baseline = {"topic": "Fixture A", "description": "Unchanged"}
        expected = {**baseline, "topic": "Fixture B"}
        other = simulator.target_key({"planRowID": "fixture-2"})
        self.destination[other] = {"topic": "Fixture neighbour", "description": ""}
        self.stage(target, baseline, expected)
        self.assertEqual(self.send()[1]["rows"][0]["observed"], expected)
        self.assertEqual(self.send()[1]["rows"][0]["status"], "simulated")
        self.assertEqual(len(self.writes), 1)
        # A separately prepared inverse row in the test store is not automatic live rollback.
        self.stage(target, expected, baseline)
        self.assertEqual(self.send()[1]["rows"][0]["observed"], baseline)
        self.assertEqual(len(self.writes), 2)
        self.assertEqual(self.destination[other], {"topic": "Fixture neighbour", "description": ""})


class ManualStore:
    """In-memory SQL fixture for state and audit. PostgreSQL locking is not tested."""
    json_columns = {"baseline", "source_value", "target", "expected", "observed", "snapshot", "detail"}
    uuid_columns = {"id", "account_id", "job_id", "row_id", "actor_id"}

    def __init__(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = self.row
        self.conn.create_function("now", 0, lambda: "2026-01-01T00:00:00Z")
        self.conn.executescript("""
            CREATE TABLE accounts(id TEXT PRIMARY KEY, login TEXT, role TEXT, display_name TEXT,
                                  expires_at TEXT, revoked_at TEXT);
            CREATE TABLE transfer_profiles(account_id TEXT PRIMARY KEY, source_context TEXT,
                   external_user_id TEXT, external_teacher_id TEXT, closed_at TEXT);
            CREATE TABLE transfer_jobs(id TEXT PRIMARY KEY, account_id TEXT, kind TEXT, version_number INT,
                   recipient TEXT, method TEXT, snapshot TEXT, created_at TEXT);
            CREATE TABLE transfer_rows(id TEXT PRIMARY KEY, job_id TEXT, row_key TEXT, target TEXT, expected TEXT,
                   baseline TEXT, observed TEXT, status TEXT, message TEXT, last_outcome TEXT,
                   attempts INT DEFAULT 0, updated_at TEXT);
            CREATE TABLE transfer_audit(id TEXT PRIMARY KEY, account_id TEXT, job_id TEXT, row_id TEXT,
                   actor_id TEXT, action TEXT, detail TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
        """)

    def row(self, cursor, values):
        result = {}
        for (name, *_), value in zip(cursor.description, values):
            if value is not None and name in self.json_columns:
                value = json.loads(value)
            if value is not None and name in self.uuid_columns:
                value = UUID(value)
            result[name] = value
        return result

    def execute(self, query, params=()):
        # Match placeholder and value formats; this fixture does not emulate row locks.
        sql = query.removesuffix(" FOR UPDATE").replace("%s", "?")
        args = tuple(json.dumps(v.obj) if isinstance(v, Jsonb) else str(v) if isinstance(v, UUID) else v
                     for v in params)
        return self.conn.execute(sql, args)


class ManualTransferTest(unittest.TestCase):
    def setUp(self):
        self.app = FastAPI()
        self.app.include_router(transfer.router, prefix="/api")
        self.owner, self.actor, self.job_id, self.row_id = (UUID(int=i) for i in range(10, 14))
        self.base_path = f"/api/transfer/accounts/{self.owner}"
        self.job_path = f"{self.base_path}/jobs/{self.job_id}"
        self.resolve_path = f"{self.job_path}/rows/{self.row_id}/resolve"
        self.store = ManualStore()
        self.addCleanup(self.store.conn.close)
        self.app.dependency_overrides[db] = lambda: self.store
        self.role = "responsible"
        self.app.dependency_overrides[current_user] = lambda: {"id": self.actor, "role": self.role}
        self.enterContext(patch("psycopg.connect", side_effect=AssertionError("PostgreSQL is disabled")))
        self.enterContext(patch.object(service, "EduExchange", side_effect=AssertionError("Edu is disabled")))
        self.enterContext(patch.object(simulator, "write", side_effect=AssertionError("Not a simulator write")))
        self.store.execute("INSERT INTO accounts VALUES(%s,'fixture-owner','teacher','Fixture owner',NULL,NULL)",
                           (self.owner,))
        self.store.execute("INSERT INTO accounts VALUES(%s,'fixture-actor','responsible','Fixture responsible',NULL,NULL)",
                           (self.actor,))
        self.store.execute("INSERT INTO transfer_profiles VALUES(%s,'fixture:iteration10',NULL,NULL,NULL)", (self.owner,))
        self.reason = "Синтетический тест: ответственный проверил запись вручную."
        self.form = {"decision": "manual_transfer", "reason": self.reason}

    def stage(self, kind, expected, target):
        self.row_key = f"fixture-{kind}-1"
        profile = service.profile(self.store, self.owner)
        snapshot = {"key": f"{kind}:fixture:v3", "label": f"Fixture {kind}", "dependencies": [],
                    "token": "b" * 64, "issues": []}
        self.store.execute(
            "INSERT INTO transfer_jobs VALUES(%s,%s,%s,3,%s,'manual',%s,'2026-01-01T00:00:00Z')",
            (self.job_id, self.owner, kind, service.recipient(profile), Jsonb(snapshot)),
        )
        self.store.execute(
            "INSERT INTO transfer_rows(id,job_id,row_key,target,expected,status) VALUES(%s,%s,%s,%s,%s,'manual_required')",
            (self.row_id, self.job_id, self.row_key, Jsonb(target), Jsonb(expected)),
        )
        # Replace only the upstream inventory read with a synthetic snapshot.
        self.inventory = self.enterContext(patch.object(service, "current_inventory", return_value=([snapshot], [])))

    def call(self, endpoint, body=None):
        return asyncio.run(request(self.app, endpoint, body))

    def assert_manual_transfer(self, kind, evidence):
        self.assertEqual(self.call(self.job_path + "/send", {"mode": "success"})[0], 409)
        self.role = "teacher"
        self.assertEqual(self.call(self.resolve_path, {**self.form, "reference": evidence})[0], 403)
        self.role = "responsible"
        self.assertEqual(self.call(self.resolve_path, {**self.form, "reason": " ", "reference": evidence})[0], 422)
        self.assertEqual(self.call(self.resolve_path, {**self.form, "reference": " "})[0], 422)
        self.assertEqual(self.call(self.base_path + "/history"), (200, []))

        status, response = self.call(self.resolve_path, {**self.form, "reference": evidence})
        self.assertEqual(status, 200)
        self.assertEqual(response["version_number"], 3)
        row = response["rows"][0]
        self.assertEqual((row["status"], row["attempts"], row["observed"]), ("manual", 0, None))
        self.assertEqual(self.call(self.resolve_path, {**self.form, "reference": "Second attempt"})[0], 200)

        status, history = self.call(self.base_path + "/history")
        self.assertEqual(status, 200)
        self.assertEqual(len(history), 1)
        saved = history[0]
        self.assertEqual((saved["kind"], saved["version_number"], saved["row_key"]), (kind, 3, self.row_key))
        self.assertEqual((saved["actor"], saved["actor_id"]), ("Fixture responsible", str(self.actor)))
        self.assertEqual(saved["job_id"], str(self.job_id))
        self.assertEqual(saved["action"], "manual_resolution")
        self.assertTrue(saved["created_at"])
        self.assertEqual(saved["detail"]["previous"], "manual_required")
        self.assertEqual(saved["detail"]["status"], "manual")
        self.assertEqual(saved["detail"]["decision"], "manual_transfer")
        self.assertEqual(saved["detail"]["reason"], self.reason)
        self.assertEqual(saved["detail"]["reference"], evidence)

    def test_attendance_manual_decision_and_audit(self):
        self.stage("attendance", {"status": "present", "valueID": "fixture-present"},
                   {"studentID": "fixture-student-A", "dateID": "fixture-date-1",
                    "groupID": "fixture-group-A", "raspRowID": "fixture-lesson-1"})
        self.assert_manual_transfer("attendance", "Синтетическая ведомость, контрольное значение: присутствовал.")

    def test_plan_manual_decision_and_audit(self):
        self.stage("plan", {"topic": "Fixture B", "description": "Fixture note"},
                   {"suggestedModuleID": "fixture-module-1", "planRowID": "fixture-plan-1"})
        self.assert_manual_transfer("plan", "Синтетический темплан, контрольная тема строки 1: Fixture B.")


    def test_document_requires_downloaded_copy_to_match_selected_version(self):
        expected = sha256(b"synthetic document, current version").hexdigest()
        other_version = sha256(b"synthetic document, older version").hexdigest()
        self.stage("document", {"title": "Fixture document", "sha256": expected},
                   {"localDocumentID": "fixture-local-document"})
        evidence = {**self.form, "reference": "fixture-external-document"}

        self.assertEqual(self.call(self.resolve_path, evidence)[0], 422)
        self.assertEqual(self.call(self.resolve_path, {**evidence, "downloaded_sha256": "bad"})[0], 422)
        self.assertEqual(self.call(self.resolve_path, {**evidence, "downloaded_sha256": other_version})[0], 409)
        self.assertEqual(service.job_rows(self.store, self.job_id)[0]["status"], "manual_required")
        self.assertEqual(self.call(self.base_path + "/history"), (200, []))

        status, response = self.call(self.resolve_path, {**evidence, "downloaded_sha256": expected.upper()})
        self.assertEqual(status, 200)
        self.assertEqual((response["rows"][0]["status"], response["rows"][0]["observed"]), ("manual", None))
        self.assertEqual(self.call(self.resolve_path, {**evidence, "downloaded_sha256": expected})[0], 200)

        status, history = self.call(self.base_path + "/history")
        self.assertEqual(status, 200)
        self.assertEqual(len(history), 1)
        self.assertEqual((history[0]["version_number"], history[0]["actor_id"]), (3, str(self.actor)))
        self.assertEqual(history[0]["detail"]["document_evidence"], {
            "external_document_id": "fixture-external-document",
            "downloaded_sha256": expected,
        })

    def test_matching_copy_cannot_close_a_stale_document_transfer(self):
        expected = sha256(b"synthetic document, staged version").hexdigest()
        self.stage("document", {"title": "Fixture document", "sha256": expected},
                   {"localDocumentID": "fixture-local-document"})
        items, _ = self.inventory.return_value
        self.inventory.return_value = ([{**items[0], "token": "c" * 64}], [])
        status, _ = self.call(self.resolve_path, {**self.form,
                                               "reference": "fixture-external-document",
                                               "downloaded_sha256": expected})
        self.assertEqual(status, 409)
        self.assertEqual(service.job_rows(self.store, self.job_id)[0]["status"], "manual_required")
        self.assertEqual(self.call(self.base_path + "/history"), (200, []))
