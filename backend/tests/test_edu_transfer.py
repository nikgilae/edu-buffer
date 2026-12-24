"""Edu queue tests against synthetic data, with all external requests replaced."""
from copy import deepcopy
from hashlib import sha256
import unittest
from unittest.mock import MagicMock, patch
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row

from app.api.transfer import Prepare, Resolve, Send
from app.api.work import DraftChange
from app.config import DATABASE_URL, READ_SOURCE
from app.integrations.edu.reader import Context, EduReader, FixtureTransport, ReadError
from app.storage.source_mode import verify_mode
from app.transfer import service
from app.transfer.edu_write import EduExchange, document_digest, published_move
from app.work import drafts
import test_transfer_restart


class EduQueueTest(unittest.TestCase):
    def test_500_readback_partial_and_durable_unknown(self):
        self.assertEqual(READ_SOURCE, "fixture")
        with psycopg.connect(DATABASE_URL) as conn:
            verify_mode(conn)
        owner, actor_id = uuid4(), uuid4()
        actor = {"id": actor_id, "role": "responsible"}
        with psycopg.connect(DATABASE_URL, row_factory=dict_row) as conn:
            for uid, role in [(owner, "teacher"), (actor_id, "responsible")]:
                conn.execute(
                    """INSERT INTO accounts(id,login,display_name,password_hash,role,expires_at)
                       VALUES(%s,%s,'Edu queue test','test',%s,now()+interval '1 day')""",
                    (uid, "test.edu.queue." + uid.hex, role)
                )
            conn.execute("INSERT INTO assignments(account_id,module_id) VALUES(%s,'M1')", (owner,))
            user = {"id": owner, "role": "teacher"}
            current = drafts.view(conn, user, "plan", "M1")
            changes = [drafts.editable("plan", r) for r in current["rows"]]
            for i, change in enumerate(changes):
                change["topic"] = f"Approved synthetic theme {i}"
            drafts.change(conn, user, "plan", "M1", DraftChange(revision=current["revision"],
                source_token=current["source_token"], rows=changes), submit=True)
            item = service.dashboard(conn, owner)["items"][0]
            job = service.prepare(conn, owner, actor, Prepare(key=item["key"], token=item["token"]))
            conn.execute("UPDATE transfer_jobs SET method='edu' WHERE id=%s", (job["id"],))
        self.addCleanup(test_transfer_restart.RestartTest.cleanup_records, owner, actor_id)

        transport = FixtureTransport()
        remote = transport.fixture["modules"]["70001"]
        posts = []
        fail_read = False
        partial = False

        class Reader:
            def module(self, module_id):
                nonlocal fail_read
                if fail_read:
                    fail_read = False
                    raise ReadError("network", "Synthetic read failure")
                return deepcopy(remote)

        def post(path, payload):
            self.assertEqual(path, "/api/SuggestedModules/Module")
            with psycopg.connect(DATABASE_URL, row_factory=dict_row) as other:
                unknown = other.execute("SELECT COUNT(*) AS n FROM transfer_rows WHERE job_id=%s AND status='unknown'",
                                        (job["id"],)).fetchone()["n"]
                self.assertGreater(unknown, 0)  # Committed before the fake POST.
            posts.append(payload)
            updated = [r for r in payload["disciplines"]
                       if r["theme"] != next(s["theme"] for s in remote["module"]["disciplines"]
                                             if s["suggestedModuleDisciplineID"] == r["suggestedModuleDisciplineID"])]
            for row in updated[:1] if partial else updated:
                target = next(s for s in remote["module"]["disciplines"]
                              if s["suggestedModuleDisciplineID"] == row["suggestedModuleDisciplineID"])
                target.update(theme=row["theme"], description=row["description"])
            return "http_500"

        def exchange(job_arg, rows):
            copy = deepcopy(job_arg)
            copy["snapshot"]["module"]["context"] = "edu:1:2026-2027"
            adapter = EduExchange(copy, rows, reader=Reader())
            adapter.post = post
            return adapter

        def send(rows):
            with psycopg.connect(DATABASE_URL, row_factory=dict_row) as conn:
                return service.send(conn, owner, job["id"], actor, Send(mode="success", row_ids=rows))

        def verify():
            with psycopg.connect(DATABASE_URL, row_factory=dict_row) as conn:
                return service.verify(conn, owner, job["id"], actor)

        # The first post succeeds remotely, but the control read fails.
        original_post = post
        def post_then_lose_read(path, payload):
            nonlocal fail_read
            outcome = original_post(path, payload)
            if len(posts) == 1:
                fail_read = True
            return outcome

        def adapter(job_arg, rows):
            result = exchange(job_arg, rows)
            result.post = post_then_lose_read
            return result

        first, second, third = job["rows"]
        with patch.object(service, "EDU_WRITE_ENABLED", True), patch.object(service, "EduExchange", side_effect=adapter):
            uncertain = send([first["id"]])
            self.assertEqual(uncertain["rows"][0]["status"], "unknown")
            recovered = verify()
            self.assertEqual(recovered["rows"][0]["status"], "confirmed")
            self.assertEqual(send([first["id"]])["rows"][0]["attempts"], 1)
            self.assertEqual(len(posts), 1)
            partial = True
            result = send([second["id"], third["id"]])
            self.assertEqual([r["status"] for r in result["rows"]], ["confirmed", "confirmed", "review"])
            with psycopg.connect(DATABASE_URL, row_factory=dict_row) as conn:
                service.resolve(conn, owner, job["id"], third["id"], actor,
                                Resolve(decision="retry_local", reason="Synthetic control review"))
            partial = False
            self.assertTrue(service.job_complete(send([third["id"]])["rows"]))
            self.assertEqual(len(posts), 3)


class AttendanceContractTest(unittest.TestCase):
    def test_write_disabled_and_unapproved_path_blocked_before_transport(self):
        exchange = object.__new__(EduExchange)
        with patch("app.transfer.edu_write.EDU_WRITE_ENABLED", False):
            with self.assertRaises(ReadError):
                exchange.post("/api/Journals/Next/Values", [])
        with patch("app.transfer.edu_write.EDU_WRITE_ENABLED", True):
            with self.assertRaises(ReadError):
                exchange.post("/api/Other", {})

    def test_payload_and_guard_for_new_mark(self):
        fixture = FixtureTransport()
        data = fixture.fixture["journals"]["20001"]
        # Use the first group and attendance date from the synthetic response.
        group = str(data["groups"][0]["groupID"])
        column = next(d for d in data["dates"] if not d["onlyMarks"])
        students = [s for s in data["students"] if str(s["groupID"]) == group]
        rows = [{"row_key": str(s["studentID"]),
                 "target": {"raspRowID": "20001", "groupID": group, "dateID": str(column["dateID"]), "studentID": str(s["studentID"])},
                 "expected": {"valueID": str(data["nullValueID"]), "status": "present"}} for s in students]
        job = {"kind": "attendance", "snapshot": {"module": {"context": "edu:1:2026-2027"},
                                               "content": {"context": {"date": column["value"][:10]}}}}
        reader = EduReader(Context("fixture", "1", "2026-2027"), fixture)
        exchange = EduExchange(job, rows, reader=reader)
        selected = rows[:1]
        path, payload = exchange.payload(data, selected)
        self.assertEqual(path, "/api/Journals/Next/Values")
        self.assertEqual(set(payload[0]), {"studentID", "dateID", "valueID"})
        baseline = deepcopy(data)
        pair = payload[0]
        baseline["values"] = [v for v in baseline["values"]
                              if not (v["studentID"] == pair["studentID"] and v["dateID"] == pair["dateID"])]
        after = deepcopy(baseline)
        after["values"].append({**pair, "mark": None, "dateChange": "synthetic"})
        keys = [selected[0]["row_key"]]
        self.assertEqual(exchange.guard(baseline, keys), exchange.guard(after, keys))
        after["values"][-1]["mark"] = 5
        self.assertNotEqual(exchange.guard(baseline, keys), exchange.guard(after, keys))

class DocumentContractTest(unittest.TestCase):
    def setUp(self):
        self.module = {"context": "edu:1:2026-2027", "external_id": "70001"}
        self.content = b"synthetic file bytes"
        self.file = {"fileID": 42, "fileFormat": ".docx", "size": len(self.content), "link": None}
        self.reader = MagicMock()
        self.reader.module.return_value = {"module": {"suggestedModuleID": 70001, "educationSpaceID": 1,
                                                       "files": [self.file]}}
        self.reader.transport.headers = {"Accept": "application/json"}
        response = self.reader.transport.opener.open.return_value.__enter__.return_value
        response.status = 200
        response.read.return_value = self.content

    def test_hash_is_read_from_verified_official_module_file(self):
        self.assertEqual(document_digest(self.module, "42", self.reader), sha256(self.content).hexdigest())
        request = self.reader.transport.opener.open.call_args.args[0]
        self.assertEqual(request.full_url, "https://edu.donstu.ru/api/SuggestedModules/Files/Download?isDownload=true&fileID=42")
        self.assertEqual(request.get_method(), "GET")

    def test_different_file_or_external_link_is_blocked_before_download(self):
        with self.assertRaises(ReadError):
            document_digest(self.module, "99", self.reader)
        self.file["link"] = "https://unapproved.invalid/file.docx"
        with self.assertRaises(ReadError):
            document_digest(self.module, "42", self.reader)
        self.reader.transport.opener.open.assert_not_called()

class MovePublicationTest(unittest.TestCase):
    def setUp(self):
        self.event = deepcopy(FixtureTransport().fixture["calendar"]["2026-12"]["raspList"][0])
        self.module = {"context": "edu:1:2026-2027", "external_id": "70001"}
        self.target = {"planRowID": "71001", "groupID": "30001", "raspRowID": "29999",
                       "originalStart": "2026-12-14T14:15:00+03:00"}
        self.expected = {"start": self.event["start"], "end": self.event["end"], "room": self.event["info"]["aud"]}
        self.reader = MagicMock()
        self.reader.calendar.return_value = {"raspList": [self.event, {"isClassicItem": True, "info": {}, "raspItemsIDs": None, "groupsIDs": None}]}

    def test_new_unique_row_can_confirm_published_proposal(self):
        self.assertEqual(published_move(self.module, self.target, self.expected, self.reader)["raspRowID"], "20001")

    def test_unpublished_or_duplicate_old_lesson_does_not_confirm(self):
        with self.assertRaises(ReadError):
            published_move(self.module, self.target, {**self.expected, "room": "Other room"}, self.reader)
        old = deepcopy(self.event)
        old.update(start="2026-12-14T14:15:00+03:00", end="2026-12-14T15:50:00+03:00", raspItemsIDs=[29999])
        old["info"].update(raspItemID=29999)
        for group in old["info"]["groups"]:
            group["raspItemID"] = 29999
        for teacher in old["info"]["teachers"]:
            teacher["raspItemID"] = 29999
        self.reader.calendar.return_value = {"raspList": [self.event, old]}
        with self.assertRaises(ReadError):
            published_move(self.module, self.target, self.expected, self.reader)
