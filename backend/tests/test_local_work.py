import copy
import unittest
from datetime import date, timedelta
from io import BytesIO
from unittest.mock import patch

import psycopg
from fastapi import HTTPException
from openpyxl import Workbook
from psycopg.rows import dict_row

from app.api.work import DraftChange, MoveCreate, MoveDecision, Reconcile
from app.config import DATABASE_URL
from app.integrations.edu.sync import read_journal, refresh
from app.storage.catalog import visible_lessons
from app.work import drafts, excel, moves
from app.work.drafts import Problem


class LocalWorkTest(unittest.TestCase):
    def setUp(self):
        self.conn = psycopg.connect(DATABASE_URL, row_factory=dict_row)
        self.transaction = self.conn.transaction(force_rollback=True)
        self.transaction.__enter__()
        self.addCleanup(self.conn.close)
        self.addCleanup(self.transaction.__exit__, None, None, None)
        self.teacher = self.account("teacher.demo")
        self.other = self.account("teacher.other")
        self.responsible = self.account("responsible.demo")
        self.assertEqual(refresh(self.conn, date(2026, 12, 1))["status"], "ok")
        # Isolate the test from any existing demo drafts; rolled back on exit.
        self.conn.execute("DELETE FROM work_versions WHERE author_id=%s", (self.teacher["id"],))
        self.conn.execute("DELETE FROM work_drafts WHERE owner_id=%s", (self.teacher["id"],))
        self.conn.execute("DELETE FROM move_requests WHERE author_id=%s", (self.teacher["id"],))

    def account(self, login):
        return self.conn.execute("SELECT id,role FROM accounts WHERE login=%s", (login,)).fetchone()

    def view(self, kind, target):
        return drafts.view(self.conn, self.teacher, kind, target)

    def form(self, view, rows=None, ack=False):
        return DraftChange(revision=view["revision"], source_token=view["source_token"],
                           rows=[drafts.editable(view["kind"], row) for row in (rows if rows is not None else view["rows"])],
                           ack_review=ack)

    def change(self, view, rows=None, submit=False, ack=False):
        target = view["context"]["module_id"] if view["kind"] == "plan" else view["context"]["lesson_id"]
        return drafts.change(self.conn, self.teacher, view["kind"], target, self.form(view, rows, ack), submit=submit)

    def test_plan_versions_conflict_and_rollback(self):
        initial = self.view("plan", "M1")
        rows = copy.deepcopy(initial["rows"])
        rows[1]["topic"] = ""
        saved = self.change(initial, rows)
        self.assertEqual(self.view("plan", "M1")["rows"][1]["topic"], "")
        with self.assertRaises(Problem) as caught:
            self.change(saved, submit=True)
        self.assertEqual(caught.exception.detail["missing"][0]["row_id"], "P2")
        rows[1]["topic"] = "Тема для v1"
        first = self.change(saved, rows, submit=True)
        self.assertEqual(first["latest_version"]["version"], 1)
        rows[1]["topic"] = "Тема для v2"
        edited = self.change(first, rows)
        self.assertEqual(edited["latest_version"]["id"], first["latest_version"]["id"])
        with self.assertRaises(Problem) as caught:
            self.change(first, first["rows"])
        self.assertEqual(caught.exception.detail["code"], "revision_conflict")
        second = self.change(edited, submit=True)
        self.assertEqual(second["latest_version"]["version"], 2)
        duplicate = self.change(edited, submit=True)
        self.assertEqual(duplicate["latest_version"]["id"], second["latest_version"]["id"])
        self.assertEqual(self.conn.execute("SELECT content FROM work_versions WHERE id=%s",
                         (first["latest_version"]["id"],)).fetchone()["content"]["rows"][1]["topic"], "Тема для v1")
        with self.assertRaises(RuntimeError):
            with self.conn.transaction():
                rows[1]["topic"] = "Тема для v3"
                self.change(second, rows, submit=True)
                raise RuntimeError("simulated rollback")
        self.assertEqual(self.view("plan", "M1")["latest_version"]["id"], second["latest_version"]["id"])
        self.assertEqual(self.view("plan", "M1")["rows"][1]["topic"], "Тема для v2")

    def test_attendance_roster_and_source_failure(self):
        initial = self.view("attendance", "L1")
        self.assertEqual([r["status"] for r in initial["rows"]], ["unmarked"] * 3)
        rows = copy.deepcopy(initial["rows"])
        rows[0]["status"], rows[1]["status"] = "present", "absent"
        saved = self.change(initial, rows)
        with self.assertRaises(Problem) as caught:
            self.change(saved, submit=True)
        self.assertEqual(caught.exception.detail["missing"][0]["row_id"], "60003")
        rows[2]["status"] = "present"
        first = self.change(saved, rows, submit=True)
        rows[1]["status"] = "present"
        second = self.change(first, rows, submit=True)
        self.assertEqual(second["latest_version"]["version"], 2)
        self.assertTrue(all(r["status"] == "unmarked" for r in self.view("attendance", "L2")["rows"]))
        journal = read_journal(self.conn, visible_lessons(self.conn, self.teacher, "L1")[0])
        changed = copy.deepcopy(journal)
        changed["data"]["students"] = changed["data"]["students"][:2] + [
            {**changed["data"]["students"][2], "student_id": "60099", "name": "Тест Новый"}]
        with patch("app.work.drafts.read_journal", return_value=changed):
            refreshed = self.view("attendance", "L1")
            self.assertTrue(refreshed["needs_review"])
            self.assertEqual(refreshed["added"], ["60099"])
            self.assertEqual(refreshed["removed"][0]["row_id"], "60003")
            self.assertEqual([x["status"] for x in refreshed["rows"]], ["present", "present", "unmarked"])
            with self.assertRaises(Problem) as caught:
                self.change(second, submit=True)
            self.assertEqual(caught.exception.detail["code"], "source_changed")
            updated = copy.deepcopy(refreshed["rows"])
            updated[-1]["status"] = "absent"
            saved = self.change(refreshed, updated)
            self.assertTrue(saved["needs_review"])
            with self.assertRaises(Problem) as caught:
                self.change(saved, submit=True)
            self.assertEqual(caught.exception.detail["code"], "roster_review")
            third = self.change(saved, submit=True, ack=True)
            self.assertEqual(third["latest_version"]["version"], 3)
            self.assertFalse(third["needs_review"])
        unavailable = {**journal, "status": "error", "data": None, "error_message": "Тестовый сбой"}
        with patch("app.work.drafts.read_journal", return_value=unavailable):
            stale = self.view("attendance", "L1")
            self.assertEqual(len(stale["rows"]), 3)
            with self.assertRaises(Problem) as caught:
                self.change(stale, submit=True)
            self.assertEqual(caught.exception.detail["code"], "source_unavailable")
            self.assertEqual(self.view("attendance", "L1")["latest_version"]["id"], third["latest_version"]["id"])

    def test_move_original_duplicate_and_reconciliation(self):
        original = moves.current_request(self.conn, self.teacher, "L1")["source"]
        form = MoveCreate(date=original["date"], start_time=original["start_time"], end_time=original["end_time"],
                          room=original["room"], reason="Занято", original=original)
        with self.assertRaises(Problem) as caught:
            moves.create(self.conn, self.teacher, "L1", form)
        self.assertEqual(caught.exception.detail["code"], "unchanged")
        form = form.model_copy(update={"date": date(2026, 12, 17)})
        with self.assertRaises(Problem):
            moves.create(self.conn, self.teacher, "L1", form.model_copy(update={"reason": ""}))
        request = moves.create(self.conn, self.teacher, "L1", form)
        self.assertEqual(moves.create(self.conn, self.teacher, "L1", form)["id"], request["id"])
        self.assertEqual(moves.current_request(self.conn, self.teacher, "L1")["source"], original)
        self.conn.execute("UPDATE lessons SET starts_at=starts_at+interval '1 hour',ends_at=ends_at+interval '1 hour' WHERE id='L1'")
        decision = MoveDecision(status="approved", comment="Согласовано")
        with self.assertRaises(Problem) as caught:
            moves.decide(self.conn, self.responsible, request["id"], decision)
        self.assertEqual(caught.exception.detail["code"], "review")
        fresh = moves.current_request(self.conn, self.responsible, "L1")["source"]
        reconciled = moves.decide(self.conn, self.responsible, request["id"], Reconcile(source=fresh), reconcile=True)
        self.assertEqual(reconciled["original"], original)
        item = moves.decide(self.conn, self.responsible, request["id"], decision)
        self.assertEqual(item["status"], "approved")
        self.assertEqual(moves.current_request(self.conn, self.teacher, "L1")["source"], fresh)
        self.assertEqual(moves.decide(self.conn, self.responsible, request["id"], decision)["id"], item["id"])

    def test_excel_preview_and_scope(self):
        initial = self.view("plan", "M1")
        row = initial["rows"][0]
        def workbook(headers, values):
            work = Workbook()
            work.active.append(headers)
            work.active.append(values)
            stream = BytesIO()
            work.save(stream)
            return stream.getvalue()
        headers = ["Тема", "№", "Дисциплина", "Преподаватель", "Тип встречи", "Продолжительность, часов", "Описание"]
        values = ["Импортированная тема", row["position"], row["discipline"], row["teacher_name"], row["meeting_type"], row["hours"], "Описание"]
        valid = excel.preview(workbook(headers, values), initial)
        self.assertEqual(valid["errors"], [])
        self.assertEqual(valid["changes"][0]["row_id"], row["row_id"])
        self.assertEqual(self.view("plan", "M1"), initial)
        ambiguous = excel.preview(workbook(headers[:1] + headers[2:], values[:1] + values[2:]), initial)
        self.assertIn("Несколько соответствий", ambiguous["errors"][0]["message"])
        wrong = values.copy()
        wrong[3] = "Другой преподаватель"
        self.assertEqual(excel.preview(workbook(headers, wrong), initial)["errors"][0]["row"], 2)
        self.assertTrue(excel.preview(workbook(["Тема"], ["Тема"]), initial)["errors"])
        for kind, target in (("plan", "M1"), ("attendance", "L1")):
            with self.assertRaises(HTTPException) as caught:
                drafts.view(self.conn, self.other, kind, target)
            self.assertEqual(caught.exception.status_code, 404)
            with self.assertRaises(HTTPException) as caught:
                drafts.view(self.conn, self.responsible, kind, target)
            self.assertEqual(caught.exception.status_code, 403)
        with self.assertRaises(HTTPException):
            moves.current_request(self.conn, self.other, "L1")


if __name__ == "__main__":
    unittest.main()
