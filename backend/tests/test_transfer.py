import copy
import unittest
from datetime import date
from unittest.mock import patch
from uuid import uuid4

import psycopg
from fastapi import HTTPException
from psycopg.rows import dict_row

from app.api.materials import EventForm, GradeForm, SyllabusForm
from app.api.transfer import Prepare, Resolve, Send
from app.api.work import DraftChange
from app.config import DATABASE_URL
from app.integrations.edu.sync import refresh, read_journal
from app.materials import files, service as materials
from app.storage.catalog import visible_lessons
from app.transfer import service, simulator
from app.work import drafts
from test_materials import pdf_document


class TransferTest(unittest.TestCase):
    def setUp(self):
        self.conn = psycopg.connect(DATABASE_URL, row_factory=dict_row)
        transaction = self.conn.transaction(force_rollback=True)
        transaction.__enter__()
        self.addCleanup(self.conn.close)
        self.addCleanup(transaction.__exit__, None, None, None)
        self.assertEqual(refresh(self.conn, date(2026, 12, 1))["status"], "ok")
        self.owner = uuid4()
        self.user = self.conn.execute(
            """INSERT INTO accounts(id,login,display_name,password_hash,role,expires_at)
               VALUES(%s,%s,'Тест сверки','test','teacher',now()+interval '1 day') RETURNING id,role""",
            (self.owner, "test.transfer." + self.owner.hex)
        ).fetchone()
        self.conn.execute("INSERT INTO assignments(account_id,module_id) VALUES(%s,'M1')", (self.owner,))
        self.actor = self.conn.execute("SELECT id,role FROM accounts WHERE login='responsible.demo'").fetchone()

    def inventory(self):
        return service.dashboard(self.conn, self.owner)

    def plan(self):
        current = drafts.view(self.conn,self.user,"plan","M1")
        rows = [drafts.editable("plan",row) for row in current["rows"]]
        for i,row in enumerate(rows):
            row["topic"] = f"План сверки {i}"
        return drafts.change(self.conn,self.user,"plan","M1",
                             DraftChange(revision=current["revision"],source_token=current["source_token"],rows=rows),submit=True)

    def attendance(self):
        current = drafts.view(self.conn,self.user,"attendance","L1")
        rows = [drafts.editable("attendance",row) for row in current["rows"]]
        for row,status in zip(rows,["absent","present","present"]):
            row["status"] = status
        return drafts.change(self.conn,self.user,"attendance","L1",
                             DraftChange(revision=current["revision"],source_token=current["source_token"],rows=rows),submit=True)

    def item(self,kind):
        return next(i for i in self.inventory()["items"] if i["kind"]==kind)

    def stage(self,kind):
        item=self.item(kind)
        self.assertEqual(item["issues"],[])
        return service.prepare(self.conn,self.owner,self.actor,Prepare(key=item["key"],token=item["token"]))

    def send(self,job,mode,rows=None):
        return service.send(self.conn,self.owner,job["id"],self.actor,Send(mode=mode,row_ids=rows or []))

    def resolve(self,job,row,decision="manual_transfer"):
        return service.resolve(self.conn,self.owner,job["id"],row["id"],self.actor,
                               Resolve(decision=decision,reason="Проверено ответственным",reference="DEMO-123",
                                       downloaded_sha256=row["expected"].get("sha256") if job["kind"]=="document" else None))

    def test_ac09_timeout_conflict_partial_and_close(self):
        self.plan(); self.attendance()
        self.assertIsNone(service.profile(self.conn,self.owner))
        self.assertTrue(self.inventory()["scope_ready"])
        plan=self.stage("plan")
        transition=service.profile(self.conn,self.owner)
        self.assertIsNone(transition["external_user_id"])
        self.assertIsNone(transition["external_teacher_id"])
        self.assertEqual(self.stage("plan")["id"],plan["id"])
        r1,r2,r3=plan["rows"]
        plan=self.send(plan,"success",[r1["id"]])
        self.assertEqual(plan["rows"][0]["status"],"simulated")
        plan=self.send(plan,"timeout",[r2["id"]])
        self.assertEqual(plan["rows"][1]["status"],"unknown")
        with self.assertRaises(HTTPException): self.send(plan,"success",[r2["id"]])
        plan=service.verify(self.conn,self.owner,plan["id"],self.actor)
        self.assertEqual(plan["rows"][1]["status"],"simulated")
        plan=self.send(plan,"conflict",[r3["id"]])
        self.assertEqual(plan["rows"][2]["status"],"conflict")
        plan=self.resolve(plan,plan["rows"][2],"accept_source")
        self.assertEqual(plan["rows"][2]["status"],"manual")
        self.assertEqual(self.send(plan,"success")["rows"][0]["attempts"],1)
        self.assertEqual(self.conn.execute("SELECT writes FROM simulated_values WHERE account_id=%s AND target_key=%s",
                                           (self.owner,simulator.target_key(r2["target"]))).fetchone()["writes"],1)
        with self.assertRaises(HTTPException): service.close(self.conn,self.owner,self.actor,"Готово")
        attendance=self.stage("attendance")
        attendance=self.send(attendance,"partial")
        self.assertEqual([r["status"] for r in attendance["rows"]],["simulated","failed","failed"])
        attendance=self.send(attendance,"success")
        self.assertTrue(service.job_complete(attendance["rows"]))
        self.assertEqual([r["attempts"] for r in attendance["rows"]],[1,2,2])
        self.assertTrue(self.inventory()["can_close"])
        self.assertTrue(service.close(self.conn,self.owner,self.actor,"Репетиция завершена")["ok"])
        self.assertIsNotNone(service.account(self.conn,self.owner)["revoked_at"])

    def test_unknown_not_applied_and_missing_student(self):
        self.attendance()
        lesson=visible_lessons(self.conn,self.user,"L1")[0]
        journal=read_journal(self.conn,lesson)
        missing=copy.deepcopy(journal); missing["data"]["students"].pop()
        with patch("app.transfer.catalog.read_journal",return_value=missing):
            item=self.item("attendance")
            self.assertTrue(any("отсутствует в составе" in issue for issue in item["issues"]))
            with self.assertRaises(HTTPException):
                service.prepare(self.conn,self.owner,self.actor,Prepare(key=item["key"],token=item["token"]))
        job=self.stage("attendance")
        first,second,third=job["rows"]
        job=self.send(job,"timeout_unapplied",[first["id"]])
        job=service.verify(self.conn,self.owner,job["id"],self.actor)
        self.assertEqual(job["rows"][0]["status"],"failed")
        job=self.send(job,"timeout_unknown",[second["id"]])
        job=service.verify(self.conn,self.owner,job["id"],self.actor)
        self.assertEqual(job["rows"][1]["status"],"review")
        job=self.resolve(job,job["rows"][1])
        job=self.send(job,"conflict",[third["id"]])
        job=self.resolve(job,job["rows"][2],"retry_local")
        self.assertEqual(job["rows"][2]["status"],"pending")
        job=self.send(job,"success")
        self.assertTrue(service.job_complete(job["rows"]))

    def test_dependency_order_manual_document_syllabus_and_unsent(self):
        self.plan()
        content=pdf_document()
        doc=materials.save_document(self.conn,self.user,"M1","Документ","Силлабус",files.validate_file("test.pdf",content),content)
        event=materials.save_event(self.conn,self.user,"M1",EventForm(revision=0,title="КМ",groups=["G1"],start="2026-12-15T12:00:00+03:00",
            due="2026-12-17T14:00:00+03:00",maximum=10,criteria=[{"name":"Проект","max":10}],published=True))
        materials.save_grade(self.conn,self.user,event["id"],"G1","60001",GradeForm(revision=0,event_revision=1,scores=[0]))
        form=SyllabusForm(revision=0,goals="Цели",outcomes="Результаты",process="Работа",assessment="Оценка",document_id=doc["id"])
        saved=materials.save_syllabus(self.conn,self.user,"M1",form)
        materials.save_syllabus(self.conn,self.user,"M1",form.model_copy(update={"revision":saved["revision"],"dependency_token":saved["token"],"submit":True}))
        syllabus=self.stage("syllabus")
        grade=self.stage("grade")
        with self.assertRaises(HTTPException): self.send(grade,"success")
        with self.assertRaises(HTTPException): self.resolve(syllabus,syllabus["rows"][0])
        event_job=self.stage("event")
        self.send(event_job,"success")
        self.assertTrue(service.job_complete(self.send(grade,"success")["rows"]))
        doc_job=self.stage("document")
        with self.assertRaises(HTTPException): self.send(doc_job,"success")
        self.resolve(doc_job,doc_job["rows"][0])
        self.send(self.stage("plan"),"success")
        self.assertTrue(service.job_complete(self.resolve(syllabus,syllabus["rows"][0])["rows"]))
        self.assertTrue(self.inventory()["can_close"])
        draft=drafts.view(self.conn,self.user,"attendance","L1")
        drafts.change(self.conn,self.user,"attendance","L1",DraftChange(revision=0,source_token=draft["source_token"],
            rows=[drafts.editable("attendance",r) for r in draft["rows"]]))
        self.assertFalse(self.inventory()["can_close"])

    def test_older_unknown_blocks_new_version(self):
        self.plan()
        job=self.stage("plan")
        self.send(job,"timeout",[job["rows"][0]["id"]])
        draft=drafts.view(self.conn,self.user,"plan","M1")
        rows=[drafts.editable("plan",r) for r in draft["rows"]]
        rows[0]["topic"]="Вторая версия"
        drafts.change(self.conn,self.user,"plan","M1",DraftChange(revision=draft["revision"],source_token=draft["source_token"],rows=rows),submit=True)
        with self.assertRaises(HTTPException): self.stage("plan")
        service.verify(self.conn,self.owner,job["id"],self.actor)
        new=self.stage("plan")
        self.assertNotEqual(job["id"],new["id"])
        self.assertEqual(service.job_rows(self.conn,job["id"])[1]["status"],"obsolete")
        self.assertTrue(service.job_complete(self.send(new,"success")["rows"]))

    def test_return_to_already_transmitted_content(self):
        self.plan()
        current = drafts.view(self.conn,self.user,"plan","M1")
        original = [drafts.editable("plan",row) for row in current["rows"]]
        changed = copy.deepcopy(original)
        changed[0]["topic"] = "Временно изменено"
        edited = drafts.change(self.conn,self.user,"plan","M1",DraftChange(revision=current["revision"],
            source_token=current["source_token"],rows=changed))
        reverted = drafts.change(self.conn,self.user,"plan","M1",DraftChange(revision=edited["revision"],
            source_token=edited["source_token"],rows=original),submit=True)
        self.assertNotEqual(reverted["revision"], reverted["latest_version"]["revision"])
        self.assertEqual(reverted["latest_version"]["version"], 1)
        self.send(self.stage("plan"),"success")
        self.assertTrue(self.inventory()["can_close"])
