"""Iteration 11 handoff via actual ASGI routes and an isolated SQL fixture."""
import asyncio
import json
import unittest
from contextlib import ExitStack
from datetime import datetime
from hashlib import sha256
from unittest.mock import patch
from uuid import UUID

from fastapi import FastAPI
from psycopg.types.json import Jsonb

from app.api import auth, transfer, work
from app.config import COOKIE_NAME, MOSCOW
from app.domain.security import session_hash
from app.storage.database import db
from app.transfer import catalog, service, simulator
from app.work import moves
from test_iteration10_readback import ManualStore, request


class TransitionStore(ManualStore):
    json_columns = ManualStore.json_columns | {"original", "reviewed_source", "payload", "content", "scores", "event"}
    uuid_columns = ManualStore.uuid_columns | {"author_id", "decided_by", "version_id"}

    def __init__(self):
        super().__init__()
        self.conn.executescript("""
            ALTER TABLE transfer_jobs ADD COLUMN object_id TEXT;
            ALTER TABLE transfer_jobs ADD COLUMN version_key TEXT;
            ALTER TABLE transfer_jobs ADD COLUMN created_by TEXT;
            ALTER TABLE transfer_rows ADD COLUMN source_value TEXT;
            CREATE TABLE sessions(account_id TEXT, token_hash TEXT, expires_at TEXT);
            CREATE TABLE groups(id TEXT PRIMARY KEY, external_id TEXT, source_context TEXT);
            CREATE TABLE work_drafts(id TEXT PRIMARY KEY, owner_id TEXT, kind TEXT, module_id TEXT,
                lesson_id TEXT, payload TEXT, revision INT);
            CREATE TABLE work_versions(id TEXT PRIMARY KEY, draft_id TEXT, version INT, content TEXT);
            CREATE TABLE materials(id TEXT PRIMARY KEY, owner_id TEXT, kind TEXT, module_id TEXT,
                archived INT, payload TEXT);
            CREATE TABLE material_versions(id TEXT PRIMARY KEY, material_id TEXT, version INT,
                revision INT, content TEXT);
            CREATE TABLE grade_entries(event_id TEXT, student_id TEXT, student_name TEXT, group_id TEXT,
                revision INT, scores TEXT);
            CREATE TABLE grade_history(id TEXT PRIMARY KEY, event_id TEXT, student_id TEXT,
                revision INT, created_at TEXT);
            CREATE TABLE move_requests(id TEXT PRIMARY KEY, lesson_id TEXT, module_id TEXT, author_id TEXT,
                original TEXT, reviewed_source TEXT, proposed_start TEXT, proposed_end TEXT, proposed_room TEXT,
                reason TEXT, status TEXT DEFAULT 'pending', comment TEXT, decided_by TEXT, decided_at TEXT,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP);
        """)
        self.conn.create_function("hashtextextended", 2, lambda *_: 0)
        self.conn.create_function("pg_advisory_xact_lock_shared", 1, lambda _: None)
        self.conn.create_function("pg_advisory_xact_lock", 1, lambda _: None)

    def row(self, cursor, values):
        result = {}
        for (name, *_), value in zip(cursor.description, values):
            if value is not None and name in self.json_columns:
                value = json.loads(value)
            if value is not None and name in self.uuid_columns:
                try:
                    value = UUID(value)
                except ValueError:
                    # Catalog and synthetic material identifiers need not be UUIDs.
                    pass
            if value is not None and name in {"proposed_start", "proposed_end"}:
                value = datetime.fromisoformat(value)
            result[name] = value
        return result

    def execute(self, query, params=()):
        query = query.rstrip().removesuffix(" FOR UPDATE OF r").removesuffix("FOR SHARE OF a")
        params = tuple(v.isoformat() if isinstance(v, datetime) else v for v in params)
        return super().execute(query, params)


class TransitionTest(unittest.TestCase):
    def setUp(self):
        self.app = FastAPI()
        for router in (auth.router, transfer.router, work.router):
            self.app.include_router(router, prefix="/api")
        self.store = TransitionStore()
        self.addCleanup(self.store.conn.close)
        self.app.dependency_overrides[db] = lambda: self.store
        self.owner, self.actor = UUID(int=30), UUID(int=31)
        self.base_path = f"/api/transfer/accounts/{self.owner}"
        self.context = "fixture:iteration11"
        self.module = {"id": "M", "name": "Fixture module", "external_id": "edu-M",
                       "source_context": self.context, "catalog_active": True}
        self.group = {"id": "G", "name": "Fixture group G"}
        self.other_group = {"id": "H", "name": "Fixture group H"}
        self.plan = {"plan_row_id": "P", "external_id": "edu-P", "topic": "Fixture source", "description": "Notes"}
        self.lesson = {
            "id": "L", "module_id": "M", "module_name": "Fixture module", "topic": "Fixture class",
            "group_id": "G", "group_name": self.group["name"], "date": "2026-01-02", "start_time": "10:00",
            "end_time": "11:00", "starts_at": datetime(2026, 1, 2, 10, tzinfo=MOSCOW),
            "ends_at": datetime(2026, 1, 2, 11, tzinfo=MOSCOW), "room": "A1", "rasp_row_id": "edu-L-old",
            "plan_row_id": "P", "source_context": self.context, "review_reason": None,
        }
        self.tokens = {}
        for account, role in [(self.owner, "teacher"), (self.actor, "responsible")]:
            token = "local-synthetic-" + role
            self.tokens[role] = token
            self.store.execute("INSERT INTO accounts VALUES(%s,%s,%s,%s,'2027-01-01T00:00:00Z',NULL)",
                               (account, "fixture-" + role, role, role))
            self.store.execute("INSERT INTO sessions VALUES(%s,%s,'2027-01-01T00:00:00Z')",
                               (account, session_hash(token)))
        self.store.execute("INSERT INTO transfer_profiles VALUES(%s,%s,NULL,NULL,NULL)", (self.owner, self.context))
        for group in (self.group, self.other_group):
            self.store.execute("INSERT INTO groups VALUES(%s,%s,%s)", (group["id"], "edu-" + group["id"], self.context))
        self.seed()
        stack = self.enterContext(ExitStack())
        stack.enter_context(patch("psycopg.connect", side_effect=AssertionError("PostgreSQL disabled")))
        stack.enter_context(patch.object(service, "EduExchange", side_effect=AssertionError("Edu disabled")))
        stack.enter_context(patch.object(simulator, "write", side_effect=AssertionError("No simulator write expected")))
        # Select manual methods without enabling any live access or live configuration.
        stack.enter_context(patch.object(catalog, "READ_SOURCE", "edu"))
        stack.enter_context(patch.object(catalog, "EDU_WRITE_ENABLED", False))
        for component in (service, catalog):
            stack.enter_context(patch.object(component, "visible_modules", return_value=[self.module]))
            stack.enter_context(patch.object(component, "visible_lessons", return_value=[self.lesson]))
            stack.enter_context(patch.object(component, "visible_groups", return_value=[self.group, self.other_group]))
        stack.enter_context(patch.object(catalog, "visible_plan", return_value=[self.plan]))
        stack.enter_context(patch.object(catalog, "read_journal", return_value={
            "status": "ok", "data": {"students": [{"student_id": "fixture-student"}]},
        }))
        stack.enter_context(patch.object(moves, "authorized_lesson", return_value=self.lesson))

    def seed(self):
        token = catalog.fingerprint([{**self.plan, "row_id": "P"}])
        plan_content = {"context": {"external_module_id": "edu-M"}, "source_token": token,
                        "rows": [{"row_id": "P", "external_id": "edu-P", "position": 1,
                                  "topic": "Fixture plan version", "description": "Notes"}]}
        self.store.execute("INSERT INTO work_drafts VALUES('DRAFT',%s,'plan','M',NULL,%s,1)",
                           (self.owner, Jsonb(plan_content)))
        self.store.execute("INSERT INTO work_versions VALUES('PLAN1','DRAFT',1,%s)", (Jsonb(plan_content),))
        self.checksum = sha256(b"fixture document").hexdigest()
        document = {"title": "Fixture document", "sha256": self.checksum}
        event = {"title": "Fixture event", "published": True, "groups": ["G", "H"], "maximum": "10.00",
                 "criteria": [{"name": "Fixture criterion", "max": "10.00"}],
                 "start": "2026-01-03T10:00:00+03:00", "due": "2026-01-04T10:00:00+03:00"}
        syllabus = {"title": "Fixture syllabus", "goals": "Fixture goals"}
        syllabus_full = {**syllabus, "dependencies": {
            "plan": {"version": {"id": "PLAN1"}, "revision": 1, "source_token": token},
            "document": {"id": "DOC", "version": {"id": "DOC1"}},
            "events": [{"id": "EVENT", "version": {"id": "EVENT1"}}],
        }}
        for object_id, kind, payload, version in (
            ("DOC", "document", document, document), ("EVENT", "event", event, event),
            ("SYLLABUS", "syllabus", syllabus, syllabus_full),
        ):
            self.store.execute("INSERT INTO materials VALUES(%s,%s,%s,'M',0,%s)",
                               (object_id, self.owner, kind, Jsonb(payload)))
            self.store.execute("INSERT INTO material_versions VALUES(%s,%s,1,1,%s)",
                               (object_id + "1", object_id, Jsonb(version)))
        self.store.execute("INSERT INTO grade_entries VALUES('EVENT','fixture-student','Fixture learner','G',1,%s)",
                           (Jsonb([None]),))
        self.store.execute("INSERT INTO grade_history VALUES('GRADE1','EVENT','fixture-student',1,'2026-01-01')")

    def call(self, endpoint, body=None, role="responsible"):
        headers = [(b"cookie", f"{COOKIE_NAME}={self.tokens[role]}".encode())]
        return asyncio.run(request(self.app, endpoint, body, headers))

    def get_item(self, kind):
        status, dashboard = self.call(self.base_path)
        self.assertEqual(status, 200, dashboard)
        return next(item for item in dashboard["items"] if item["kind"] == kind)

    def prepare(self, kind):
        item = self.get_item(kind)
        return self.call(self.base_path + "/jobs", {"key": item["key"], "token": item["token"]})

    def resolve(self, job, reference, **extra):
        return self.call(f'{self.base_path}/jobs/{job["id"]}/rows/{job["rows"][0]["id"]}/resolve',
                         {"decision": "manual_transfer", "reason": "Synthetic readback",
                          "reference": reference, **extra})

    def test_move_dependencies_and_close(self):
        self.assertEqual(self.call("/api/auth/me", role="teacher")[0], 200)
        # Approve a real local request. This is not a publication or history evidence.
        source = moves.snapshot(self.lesson)
        status, move = self.call("/api/work/lessons/L/move", {"original": source, "date": "2026-01-03",
            "start_time": "12:00", "end_time": "13:00", "room": "B2", "reason": "Fixture move"}, role="teacher")
        self.assertEqual(status, 200, move)
        self.assertEqual(move["status"], "pending")
        status, dashboard = self.call(self.base_path)
        self.assertEqual(status, 200)
        self.assertTrue(any("Заявка на перенос ожидает решения" in item["message"] for item in dashboard["remaining"]))
        self.assertEqual(self.call(self.base_path + "/close", {"reason": "Too early"})[0], 409)
        self.assertEqual(self.call("/api/auth/me", role="teacher")[0], 200)

        status, approval = self.call(f'/api/work/moves/{move["id"]}/decision',
                                     {"status": "approved", "comment": "Synthetic approval"})
        self.assertEqual(status, 200, approval)
        self.assertEqual(approval["current_source"], source)
        self.assertEqual(approval["proposed"]["room"], "B2")
        self.assertFalse(self.get_item("move")["complete"])
        self.assertEqual(self.get_item("move")["rows"][0]["target"]["raspRowID"], "edu-L-old")
        self.assertEqual(self.get_item("move")["rows"][0]["expected"],
                         {"start": "2026-01-03T12:00:00+03:00", "end": "2026-01-03T13:00:00+03:00", "room": "B2"})

        # Empty grade never becomes zero. A revision with zero can be prepared, not confirmed before its event.
        self.assertIsNone(self.get_item("grade")["rows"][0]["expected"]["total"])
        self.assertEqual(self.prepare("grade")[0], 409)
        self.store.execute("UPDATE grade_entries SET scores=%s,revision=2", (Jsonb([0]),))
        self.store.execute("INSERT INTO grade_history VALUES('GRADE2','EVENT','fixture-student',2,'2026-01-01')")
        self.assertEqual(self.get_item("grade")["rows"][0]["expected"]["total"], "0")
        jobs = {}
        for kind in ("move", "plan", "event", "grade", "document", "syllabus"):
            status, job = self.prepare(kind)
            self.assertEqual(status, 200, (kind, job))
            self.assertEqual((job["method"], job["rows"][0]["status"]), ("manual", "manual_required"))
            jobs[kind] = job
        self.assertEqual(self.resolve(jobs["grade"], "grade fixture zero")[0], 409)
        self.assertEqual(self.resolve(jobs["syllabus"], "syllabus fixture version 1")[0], 409)
        self.assertEqual(self.resolve(jobs["event"], "Event fixture ID, two groups, maximum 10")[0], 200)

        # A remapped second group changes the event snapshot but not this student's grade snapshot.
        self.store.execute("UPDATE groups SET external_id='edu-H-new' WHERE id='H'")
        self.assertTrue(self.get_item("event")["stale"])
        self.assertFalse(self.get_item("grade")["stale"])
        self.assertIn(self.get_item("event")["key"], self.get_item("grade")["dependency_issues"])
        self.assertEqual(self.resolve(jobs["grade"], "grade fixture zero")[0], 409)
        self.store.execute("UPDATE groups SET external_id='edu-H' WHERE id='H'")
        self.assertEqual(self.resolve(jobs["grade"], "grade fixture zero")[0], 200)
        self.store.execute("UPDATE grade_entries SET scores=%s,revision=3", (Jsonb(["3.25"]),))
        self.store.execute("INSERT INTO grade_history VALUES('GRADE3','EVENT','fixture-student',3,'2026-01-01')")
        self.assertEqual(self.get_item("grade")["rows"][0]["expected"]["total"], "3.25")
        self.assertFalse(self.get_item("grade")["complete"])
        status, correction = self.prepare("grade")
        self.assertEqual(status, 200, correction)
        self.assertEqual(self.resolve(correction, "Grade fixture corrected from zero to 3.25")[0], 200)
        self.assertEqual(self.store.execute("SELECT COUNT(*) AS n FROM grade_history").fetchone()["n"], 3)

        self.assertEqual(self.resolve(jobs["plan"], "Plan fixture version 1")[0], 200)
        self.assertEqual(self.resolve(jobs["syllabus"], "syllabus fixture version 1")[0], 409)
        self.assertEqual(self.resolve(jobs["document"], "fixture document ID", downloaded_sha256=self.checksum)[0], 200)
        # Replacing the document invalidates the syllabus pinned to the prior version.
        replacement_sha = sha256(b"replacement fixture document").hexdigest()
        replacement = {"title": "Fixture document", "sha256": replacement_sha}
        self.store.execute("UPDATE materials SET payload=%s WHERE id='DOC'", (Jsonb(replacement),))
        self.store.execute("INSERT INTO material_versions VALUES('DOC2','DOC',2,2,%s)", (Jsonb(replacement),))
        self.assertIn("Версия документа изменилась или недоступна.", self.get_item("syllabus")["issues"])
        self.assertEqual(self.resolve(jobs["syllabus"], "stale syllabus fixture")[0], 409)
        status, revised_doc = self.prepare("document")
        self.assertEqual(status, 200, revised_doc)
        self.assertEqual(self.resolve(revised_doc, "fixture document ID", downloaded_sha256=self.checksum)[0], 409)
        self.assertEqual(self.resolve(revised_doc, "fixture document ID", downloaded_sha256=replacement_sha)[0], 200)

        syllabus_doc = self.get_item("syllabus")["content"]
        syllabus_doc["dependencies"]["document"]["version"]["id"] = "DOC2"
        self.store.execute("INSERT INTO material_versions VALUES('SYLLABUS2','SYLLABUS',2,2,%s)", (Jsonb(syllabus_doc),))
        status, revised_syllabus = self.prepare("syllabus")
        self.assertEqual(status, 200, revised_syllabus)
        self.assertEqual(self.resolve(revised_syllabus, "syllabus fixture version 2")[0], 200)
        # Every other item complete; unconfirmed publication alone still prevents closure.
        status, blocked = self.call(self.base_path + "/close", {"reason": "Too early"})
        self.assertEqual(status, 409)
        self.assertEqual([r["label"] for r in blocked["detail"]["remaining"]], ["Перенос · Fixture class"])
        self.assertEqual(self.resolve(jobs["move"], "Manual evidence: fixture new lesson key and journal checked")[0], 200)
        self.assertEqual(moves.snapshot(self.lesson), source)

        status, dashboard = self.call(self.base_path)
        self.assertEqual((status, dashboard["complete"], dashboard["total"]), (200, 6, 6))
        self.assertTrue(dashboard["can_close"])
        self.assertEqual(self.call(self.base_path + "/close", {"reason": " "})[0], 422)
        self.assertEqual(self.call(self.base_path + "/close", {"reason": "Synthetic handoff verified"})[0], 200)
        self.assertEqual(self.call(self.base_path + "/close", {"reason": "Repeated closure"})[0], 200)
        self.assertEqual(self.call("/api/auth/me", role="teacher")[0], 401)
        self.assertEqual(self.call("/api/auth/me")[0], 200)
        self.assertEqual(self.store.execute("SELECT COUNT(*) AS n FROM sessions WHERE account_id=%s",
                                            (self.owner,)).fetchone()["n"], 0)
        self.assertEqual(self.call(self.base_path)[1]["complete"], 6)
        status, history = self.call(self.base_path + "/history")
        self.assertEqual(status, 200)
        self.assertEqual(sum(event["action"] == "closed" for event in history), 1)
        self.assertEqual({event["kind"] for event in history if event["action"] == "manual_resolution"}, set(jobs))
