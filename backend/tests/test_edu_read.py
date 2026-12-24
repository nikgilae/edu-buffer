import copy
import os
import unittest
from urllib.error import HTTPError, URLError
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from threading import Event
from unittest.mock import MagicMock, patch

import psycopg
from psycopg.rows import dict_row

from app.config import DATABASE_URL
from app.integrations.edu.normalize import calendar_events, normalize_journal, normalize_module
from app.integrations.edu.reader import (
    CALENDAR, CATALOG, JOURNAL, MODULE, SETTINGS, Context, EduReader, FixtureTransport, HttpTransport, ReadError,
)
from app.integrations.edu.sync import lock_refresh, read_journal, refresh, refresh_state
from app.storage.catalog import visible_lessons, visible_plan

CONTEXT = Context("fixture", "1", "2026-2027")
PERIOD = date(2026, 12, 1)


class ControlledTransport(FixtureTransport):
    def __init__(self, overrides=None):
        super().__init__()
        self.overrides = overrides or {}
        self.calls = []

    def get(self, path, params):
        self.calls.append((path, params))
        if path in self.overrides:
            value = self.overrides[path]
            if isinstance(value, Exception):
                raise value
            return copy.deepcopy(value)
        return super().get(path, params)


class ContractsTest(unittest.TestCase):
    def test_http_and_application_errors(self):
        for response, expected in [
            ((401, {}), "session_expired"),
            ((403, {}), "forbidden"),
            ((429, {}), "http"),
            ((500, {}), "http"),
            ((200, {"state": -2, "data": {}}), "application"),
            ((200, {"state": 1, "data": []}), "contract"),
            (ReadError("network", "Источник недоступен"), "network"),
        ]:
            with self.subTest(expected=expected):
                reader = EduReader(CONTEXT, ControlledTransport({CALENDAR: response}))
                with self.assertRaises(ReadError) as caught:
                    reader.calendar(PERIOD)
                self.assertEqual(caught.exception.code, expected)

    def test_catalog_and_identity(self):
        reader = EduReader(CONTEXT)
        catalog = reader.catalog()["list"]
        self.assertEqual([m["id"] for m in catalog], [70001, 70002, 70003])
        entries = [normalize_module(m, reader.module(str(m["id"])), reader.versions(str(m["id"])),
                                    {"2": "Практика", "4": "Защита проекта"}, CONTEXT) for m in catalog]
        lessons, issues = calendar_events(reader.calendar(PERIOD), entries, CONTEXT, PERIOD)
        multi = [lesson for lesson in lessons if lesson["rasp_row_ids"] == ["20005", "20006"]]
        self.assertEqual({(lesson["group_external_id"], lesson["rasp_row_id"]) for lesson in multi},
                         {("30004", "20005"), ("30005", "20006")})
        review = next(lesson for lesson in lessons if lesson["review_reason"])
        self.assertIsNone(review["rasp_row_id"])
        self.assertEqual(review["rasp_row_ids"], ["20007", "20008"])
        self.assertEqual(len(issues), 1)
        wrong_module = reader.module("70002")
        with self.assertRaises(ReadError):
            normalize_module(catalog[0], wrong_module, reader.versions("70001"), {}, CONTEXT)

    def test_next_statuses_mark_columns_and_missing_values(self):
        reader = EduReader(CONTEXT)
        date_of_lesson = date(2026, 12, 15)
        journal = normalize_journal(reader.journal("20001"), "30001", date_of_lesson)
        self.assertEqual(journal["attendance_column"]["date_id"], "70001")
        self.assertEqual(journal["mark_columns"][0]["date_id"], "71001")
        self.assertEqual([row["status"] for row in journal["students"]], ["present", "absent", "unmarked"])
        self.assertEqual([row["marks"][0]["mark"] for row in journal["students"]], [0, 8, None])
        later = normalize_journal(reader.journal("20003"), "30001", date(2026, 12, 17))
        self.assertEqual([row["status"] for row in later["students"]], ["online", "excused", "unmarked"])
        with self.assertRaises(ReadError) as caught:
            normalize_journal(reader.journal("20001"), "30002", date_of_lesson)
        self.assertEqual(caught.exception.code, "review")
        with self.assertRaises(ReadError):
            normalize_journal(reader.journal("20001"), "30001", date(2026, 12, 16))
        unexpected = reader.journal("20001")
        unexpected["values"][0]["valueID"] = 999
        self.assertEqual(normalize_journal(unexpected, "30001", date_of_lesson)["students"][0]["status"], "unknown")

    def test_calendar_single_pair_with_missing_nested_row_ids(self):
        reader = EduReader(CONTEXT)
        entry = reader.catalog()["list"][0]
        module = normalize_module(entry, reader.module(str(entry["id"])), reader.versions(str(entry["id"])), {}, CONTEXT)
        event = reader.calendar(PERIOD)["raspList"][0]
        info = event["info"]
        info.update(raspItemID=99999, groupID=0, teacherID=None)
        info["groups"][0]["raspItemID"] = None
        info["teachers"][0]["raspItemID"] = None
        lessons, issues = calendar_events({"raspList": [event]}, [module], CONTEXT, PERIOD)
        self.assertEqual(issues, [])
        self.assertEqual((lessons[0]["rasp_row_id"], lessons[0]["group_external_id"], lessons[0]["external_teacher_id"]),
                         ("20001", "30001", "10001"))
        event["raspItemsIDs"].append(20002)
        lessons, issues = calendar_events({"raspList": [event]}, [module], CONTEXT, PERIOD)
        self.assertIsNone(lessons[0]["rasp_row_id"])
        self.assertEqual(len(issues), 1)
        event["raspItemsIDs"] = [20001]
        event["teachersIDs"] = [0]
        info["teachers"][0]["teacherID"] = 0
        lessons, issues = calendar_events({"raspList": [event]}, [module], CONTEXT, PERIOD)
        self.assertIsNone(lessons[0]["external_teacher_id"])
        self.assertEqual(len(issues), 1)

    def test_group_schedule_resolves_only_unique_matching_row(self):
        reader = EduReader(CONTEXT)
        entry = reader.catalog()["list"][2]
        module = normalize_module(entry, reader.module(str(entry["id"])), reader.versions(str(entry["id"])), {}, CONTEXT)
        event = reader.calendar(PERIOD)["raspList"][-1]
        sample = {"код": 20007, "кодГруппы": 30004, "кодПреподавателя": 10003,
                  "датаНачала": event["start"], "датаОкончания": event["end"]}
        lessons, issues = calendar_events({"raspList": [event]}, [module], CONTEXT, PERIOD,
                                          {"30004": [sample]})
        self.assertEqual(issues, [])
        self.assertEqual((lessons[0]["rasp_row_id"], lessons[0]["external_teacher_id"]), ("20007", "10003"))
        for rows in ([{**sample, "кодГруппы": 30005}], [{**sample, "кодПреподавателя": 10001}],
                     [{**sample, "датаНачала": "2026-12-19T08:30:00"}], [sample, {**sample, "код": 20008}]):
            lessons, issues = calendar_events({"raspList": [event]}, [module], CONTEXT, PERIOD,
                                              {"30004": rows})
            self.assertIsNone(lessons[0]["rasp_row_id"])
            self.assertEqual(len(issues), 1)

    def test_http_transport_rejects_unapproved_paths_before_network(self):
        with patch.dict(os.environ, {"EDU_READ_SOURCE": "edu", "EDU_ACCESS_TOKEN": "fixture-test-token"}):
            transport = HttpTransport()
            with patch.object(transport.opener, "open") as opener:
                for path in ("https://example.invalid/collect", "/api/tokenauth", "/api/Journals/Next/Values"):
                    with self.assertRaises(ReadError):
                        transport.get(path, {})
                opener.assert_not_called()

    def test_http_transport_retries_transient_get_once(self):
        env = {"EDU_READ_SOURCE": "edu", "EDU_ACCESS_TOKEN": "fixture-test-token",
               "EDU_READ_TIMEOUT_SECONDS": "25"}
        with patch.dict(os.environ, env):
            transport = HttpTransport()
            response = MagicMock()
            response.__enter__.return_value.status = 200
            response.__enter__.return_value.read.return_value = b'{"state":1,"data":{}}'
            with patch.object(transport.opener, "open", side_effect=[URLError(TimeoutError()), response]) as opener, \
                    patch("app.integrations.edu.reader.time.sleep") as delay:
                self.assertEqual(transport.get(CALENDAR, {}), (200, {"state": 1, "data": {}}))
                self.assertEqual(opener.call_count, 2)
                self.assertEqual(opener.call_args.kwargs["timeout"], 25)
                delay.assert_called_once_with(1)
            with patch.object(transport.opener, "open", side_effect=TimeoutError) as opener, \
                    patch("app.integrations.edu.reader.time.sleep"):
                with self.assertRaises(ReadError) as caught:
                    transport.get(CALENDAR, {})
                self.assertEqual(caught.exception.code, "network")
                self.assertEqual(opener.call_count, 2)
            with patch.object(transport.opener, "open", side_effect=HTTPError("", 429, "", {}, None)) as opener:
                self.assertEqual(transport.get(CALENDAR, {}), (429, {}))
                opener.assert_called_once()

    def test_group_filter_and_ambiguous_column(self):
        reader = EduReader(CONTEXT)
        data = reader.journal("20005")
        foreign = reader.journal("20006")
        data["groups"] += foreign["groups"]
        data["students"] += foreign["students"]
        self.assertEqual([row["student_id"] for row in normalize_journal(data, "30004", date(2026,12,15))["students"]], ["60007", "60008"])
        data["dates"].append({**data["dates"][0], "dateID": 999999})
        with self.assertRaises(ReadError) as caught:
            normalize_journal(data, "30004", date(2026,12,15))
        self.assertEqual(caught.exception.code, "review")

    def test_marks_only_column_does_not_create_attendance(self):
        data = EduReader(CONTEXT).journal("20001")
        data["dates"] = [column for column in data["dates"] if column["onlyMarks"]]
        ids = {column["dateID"] for column in data["dates"]}
        data["values"] = [item for item in data["values"] if item["dateID"] in ids]
        result = normalize_journal(data, "30001", date(2026, 12, 15))
        self.assertIsNone(result["attendance_column"])
        self.assertTrue(all(row["status"] == "not_applicable" for row in result["students"]))
        self.assertEqual([row["marks"][0]["mark"] for row in result["students"]], [0, 8, None])

    def test_wrong_month_and_empty_calendar(self):
        reader = EduReader(CONTEXT)
        transport = ControlledTransport()
        second = EduReader(CONTEXT, transport)
        self.assertEqual(second.calendar(date(2027, 1, 1))["raspList"], [])
        self.assertEqual(transport.calls[0][1]["month"], 1)
        self.assertEqual(transport.calls[0][1]["year"], "2026-2027")


class RefreshProgressTest(unittest.TestCase):
    def test_running_refresh_reports_progress_and_keeps_snapshot_readable(self):
        entered = Event()
        proceed = Event()

        class PausedReader(EduReader):
            def module(self, module_id):
                entered.set()
                if not proceed.wait(10):
                    raise ReadError("network", "Test timeout")
                return super().module(module_id)

        def run_refresh():
            with psycopg.connect(DATABASE_URL, row_factory=dict_row) as conn:
                with conn.transaction(force_rollback=True):
                    return refresh(conn, PERIOD, reader=PausedReader(CONTEXT))

        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(run_refresh)
            try:
                self.assertTrue(entered.wait(5))
                with psycopg.connect(DATABASE_URL, row_factory=dict_row) as conn:
                    state = refresh_state(conn, CONTEXT.key, PERIOD)
                    self.assertEqual(state["progress"]["phase"], "modules")
                    self.assertEqual(state["progress"]["total"], 3)
                    self.assertEqual(state["status"], "ok")
                    self.assertTrue(conn.execute("SELECT pg_try_advisory_xact_lock_shared(hashtextextended(%s,0)) AS acquired", (CONTEXT.key,)).fetchone()["acquired"])
                    with self.assertRaises(ReadError) as caught:
                        lock_refresh(conn, CONTEXT.key, wait=False)
                    self.assertEqual(caught.exception.code, "busy")
            finally:
                proceed.set()
            self.assertEqual(future.result(timeout=10)["status"], "ok")
        with psycopg.connect(DATABASE_URL, row_factory=dict_row) as conn:
            self.assertIsNone(refresh_state(conn, CONTEXT.key, PERIOD)["progress"])


class PersistenceTest(unittest.TestCase):
    def setUp(self):
        self.conn = psycopg.connect(DATABASE_URL, row_factory=dict_row)
        self.transaction = self.conn.transaction(force_rollback=True)
        self.transaction.__enter__()
        # The entire test, including failures and cache changes, is rolled back.
        result = refresh(self.conn, PERIOD, reader=EduReader(CONTEXT))
        self.assertEqual(result["status"], "ok")
        self.responsible = {"role": "responsible"}

    def tearDown(self):
        self.transaction.__exit__(None, None, None)
        self.conn.close()

    def lesson(self, lesson_id):
        return visible_lessons(self.conn, self.responsible, lesson_id)[0]

    def test_mapping_and_successful_refresh_preserve_local_assignments(self):
        m = self.conn.execute("SELECT external_id, source_context FROM modules WHERE id='M1'").fetchone()
        self.assertEqual(m, {"external_id": "70001", "source_context": CONTEXT.key})
        lesson = self.lesson("L1")
        self.assertEqual((lesson["module_id"],lesson["plan_row_id"],lesson["group_id"], lesson["rasp_row_id"]), ("M1","P1","G1","20001"))
        assignment = self.conn.execute("SELECT module_id FROM assignments JOIN accounts ON account_id=accounts.id WHERE login='teacher.demo'").fetchone()
        self.assertEqual(assignment["module_id"], "M1")
        self.assertEqual([r["plan_row_id"] for r in visible_plan(self.conn,self.responsible,"M1",[])],["P1","P2","P3"])

    def test_calendar_labels_are_stored_independently_of_plan(self):
        original = self.lesson("L1")
        calendar = EduReader(CONTEXT).calendar(PERIOD)
        calendar["raspList"][0]["name"] = "Пр. Дисциплина из календаря"
        calendar["raspList"][0]["info"]["theme"] = "37. Тема из календаря"
        result = refresh(self.conn, PERIOD, reader=EduReader(CONTEXT, ControlledTransport({CALENDAR: (200, {"state": 1, "data": calendar})})))
        self.assertEqual(result["status"], "ok")
        lesson = self.lesson("L1")
        self.assertEqual((lesson["calendar_title"], lesson["calendar_theme"]),
                         ("Пр. Дисциплина из календаря", "37. Тема из календаря"))
        for key in ("id", "module_id", "plan_row_id", "position", "topic", "discipline", "rasp_row_id"):
            self.assertEqual(lesson[key], original[key])
        calendar["raspList"][0]["info"]["theme"] = ""
        result = refresh(self.conn, PERIOD, reader=EduReader(CONTEXT, ControlledTransport({CALENDAR: (200, {"state": 1, "data": calendar})})))
        self.assertEqual(result["status"], "ok")
        self.assertEqual(self.lesson("L1")["calendar_theme"], "")

    def test_calendar_settings_with_course_numbers(self):
        settings = EduReader(CONTEXT).settings()
        settings["courses"] = [1, 2, 3]
        result = refresh(self.conn, PERIOD, reader=EduReader(CONTEXT, ControlledTransport({SETTINGS: (200, {"state": 1, "data": settings})})))
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["settings"]["courses"], [1, 2, 3])

    def test_failed_refresh_preserves_success_timestamp_and_data(self):
        original = refresh_state(self.conn, CONTEXT.key, PERIOD)
        for response, expected in [
            ((401, {}), "session_expired"),
            ((403, {}), "forbidden"),
            ((429, {}), "http"),
            ((200, {"state": -1, "data": {"raspList": []}}), "application"),
            ((200, {"state": 1, "data": []}), "contract"),
            ((503, {}), "http"),
            (ReadError("network", "Сетевая ошибка"), "network"),
        ]:
            result = refresh(self.conn, PERIOD, reader=EduReader(CONTEXT, ControlledTransport({CALENDAR: response})))
            self.assertEqual(result["status"], "error")
            self.assertEqual(result["error_code"], expected)
            self.assertEqual(result["last_success_at"], original["last_success_at"])
            self.assertEqual(self.lesson("L1")["topic"], "Постановка задачи")

    def test_empty_is_success_not_failure_and_preserves_identity(self):
        result = refresh(self.conn, PERIOD, reader=EduReader(CONTEXT, ControlledTransport({CALENDAR: (200, {"state": 1, "data": {"raspList": []}})})))
        self.assertEqual(result["status"], "ok")
        self.assertEqual(visible_lessons(self.conn, self.responsible), [])
        stored = self.conn.execute("SELECT calendar_active, rasp_row_id FROM lessons WHERE id='L1'").fetchone()
        self.assertEqual(stored, {"calendar_active": False, "rasp_row_id": "20001"})
        self.assertTrue(any("отсутствует" in item["reason"] for item in result["issues"]))
        refresh(self.conn, PERIOD, reader=EduReader(CONTEXT))
        self.assertEqual(self.lesson("L1")["rasp_row_id"], "20001")

    def test_journal_cache_and_review_preserve_context(self):
        lesson = self.lesson("L1")
        good = read_journal(self.conn, lesson, reload=True, reader=EduReader(CONTEXT))
        self.assertEqual(good["status"], "ok")
        bad = read_journal(self.conn, lesson, reload=True, reader=EduReader(CONTEXT, ControlledTransport({JOURNAL:(403,{})})))
        self.assertEqual(bad["status"], "error")
        self.assertEqual(bad["last_success_at"], good["last_success_at"])
        self.assertEqual(bad["data"], good["data"])
        mismatched = {**lesson, "date": date(2026,12,16)}
        result = read_journal(self.conn, mismatched, reload=True, reader=EduReader(CONTEXT))
        self.assertEqual(result["status"], "review")
        self.assertIsNone(result["data"])
        self.assertIsNone(result["last_success_at"])

    def test_multi_group_and_ambiguous_read(self):
        lessons = visible_lessons(self.conn, self.responsible)
        selected = [l for l in lessons if l["rasp_row_ids"] == ["20005","20006"]]
        self.assertEqual(len(selected), 2)
        for lesson in selected:
            result = read_journal(self.conn, lesson, reload=True, reader=EduReader(CONTEXT))
            self.assertEqual(result["status"], "ok")
            self.assertTrue(all(row["group_id"] == lesson["group_external_id"] for row in result["data"]["students"]))
        ambiguous = next(l for l in lessons if l["review_reason"])
        transport = ControlledTransport()
        result = read_journal(self.conn, ambiguous, reload=True, reader=EduReader(CONTEXT, transport))
        self.assertEqual(result["status"], "review")
        self.assertEqual(transport.calls, [])
        self.assertIsNone(result["data"])

    def test_refined_calendar_row_preserves_local_lesson_and_assignment(self):
        previous = next(l for l in visible_lessons(self.conn, self.responsible) if l["review_reason"])
        self.conn.execute("""INSERT INTO assignments(account_id,module_id,lesson_ids)
                           SELECT id,%s,%s FROM accounts WHERE login='teacher.demo'""",
                          (previous["module_id"], [previous["id"]]))
        data = EduReader(CONTEXT).calendar(PERIOD)
        event = data["raspList"][-1]
        event["info"]["groups"] = event["info"]["groups"][:1]
        event["info"]["teachers"] = event["info"]["teachers"][:1]
        reader = EduReader(CONTEXT, ControlledTransport({CALENDAR: (200, {"state": 1, "data": data})}))
        for _ in range(2):
            state = refresh(self.conn, PERIOD, reader=reader)
            self.assertEqual(state["status"], "ok")
            current = self.lesson(previous["id"])
            self.assertEqual(current["rasp_row_id"], "20007")
            stored = self.conn.execute("SELECT external_key FROM lessons WHERE id=%s", (previous["id"],)).fetchone()
            self.assertEqual(stored["external_key"], "row:20007:group:30004")
            self.assertIsNone(current["review_reason"])
            assignment = self.conn.execute("SELECT lesson_ids FROM assignments WHERE module_id=%s", (previous["module_id"],)).fetchone()
            self.assertEqual(assignment["lesson_ids"], [previous["id"]])


if __name__ == "__main__":
    unittest.main()
