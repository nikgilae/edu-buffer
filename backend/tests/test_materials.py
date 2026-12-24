import os
import unittest
from datetime import date
from io import BytesIO
from unittest.mock import patch
from uuid import uuid4
from zipfile import ZipFile

import psycopg
from fastapi import HTTPException
from psycopg.rows import dict_row

from app.api.materials import EventForm, GradeForm, SyllabusForm
from app.config import DATABASE_URL
from app.integrations.edu.sync import refresh
from app.materials import files, service
from app.work import drafts
from app.api.work import DraftChange


def pdf_document():
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Contents 4 0 R >>",
        b"<< /Length 0 >>\nstream\n\nendstream",
    ]
    content = b"%PDF-1.4\n"
    offsets = []
    for index, obj in enumerate(objects, 1):
        offsets.append(len(content))
        content += str(index).encode() + b" 0 obj\n" + obj + b"\nendobj\n"
    start = len(content)
    content += b"xref\n0 5\n0000000000 65535 f \n"
    for offset in offsets:
        content += f"{offset:010d} 00000 n \n".encode()
    return content + f"trailer\n<< /Size 5 /Root 1 0 R >>\nstartxref\n{start}\n%%EOF\n".encode()


class FileProcessSecurityTest(unittest.TestCase):
    def test_pdf_parser_does_not_inherit_edu_credentials(self):
        with patch.dict(os.environ, {"EDU_ACCESS_TOKEN": "fixture-test-token", "DATABASE_URL": "fixture-test-db"}):
            with patch.object(files.subprocess, "run", wraps=files.subprocess.run) as run:
                self.assertEqual(files.validate_file("test.pdf", pdf_document())["mime"], files.MIMES["pdf"])
                self.assertEqual(set(run.call_args.kwargs["env"]), {"PATH", "LC_ALL"})


class MaterialsTest(unittest.TestCase):
    def setUp(self):
        self.conn = psycopg.connect(DATABASE_URL, row_factory=dict_row)
        transaction = self.conn.transaction(force_rollback=True)
        transaction.__enter__()
        self.addCleanup(self.conn.close)
        self.addCleanup(transaction.__exit__, None, None, None)
        self.assertEqual(refresh(self.conn, date(2026, 12, 1))["status"], "ok")
        account_id = uuid4()
        self.teacher = self.conn.execute(
            """INSERT INTO accounts(id,login,display_name,password_hash,role,expires_at)
               VALUES(%s,%s,'Тест материалов','test','teacher',now()+interval '1 day') RETURNING id,role""",
            (account_id, "test.material." + account_id.hex)).fetchone()
        self.conn.execute("INSERT INTO assignments(account_id,module_id) VALUES(%s,'M1')", (account_id,))
        self.other = self.conn.execute("SELECT id,role FROM accounts WHERE login='teacher.other'").fetchone()

    def document(self):
        content = pdf_document()
        return service.save_document(self.conn, self.teacher, "M1", "Документ", "Силлабус",
                                     files.validate_file("test.pdf", content), content)

    def event(self, **values):
        base = dict(revision=0, title="Защита проекта", groups=["G1"], start="2026-12-15T12:00:00+03:00",
                    due="2026-12-17T14:00:00+03:00", maximum=10,
                    criteria=[{"name":"Проект","max":6},{"name":"Защита","max":4}], published=True)
        return EventForm(**{**base, **values})

    def test_file_validation_and_version_rollback(self):
        item = self.document()
        with self.assertRaises(HTTPException):
            files.validate_file("bad.pdf", b"%PDF-1.4\ncorrupt\n%%EOF")
        self.assertEqual(service.last_version(self.conn, item["id"])["version"], 1)
        with self.assertRaises(RuntimeError):
            with self.conn.transaction():
                content = pdf_document()
                service.save_document(self.conn, self.teacher, "M1", "Замена", "Силлабус",
                                      files.validate_file("new.pdf", content), content, item["id"], 1)
                raise RuntimeError("rollback")
        self.assertEqual(service.last_version(self.conn, item["id"])["content"]["filename"], "test.pdf")
        with self.assertRaises(HTTPException) as error:
            service.item_scope(self.conn, self.other, item["id"], "document")
        self.assertEqual(error.exception.status_code, 404)
        stream = BytesIO()
        with ZipFile(stream, "w") as archive:
            archive.writestr("[Content_Types].xml", '<Types><Override ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
            archive.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body/></w:document>')
        self.assertEqual(files.validate_file("test.docx", stream.getvalue())["mime"], files.MIMES["docx"])

    def test_event_and_grades(self):
        for form in (self.event(due="2026-12-14T12:00:00+03:00"), self.event(criteria=[{"name":"Проект","max":6},{"name":"Защита","max":5}])):
            with self.assertRaises(HTTPException):
                service.save_event(self.conn, self.teacher, "M1", form)
        item = service.save_event(self.conn, self.teacher, "M1", self.event())
        book = service.gradebook(self.conn, self.teacher, item["id"], "G1")
        self.assertEqual(len(book["students"]), 3)
        def grade(student, scores, revision=0, reason=""):
            return service.save_grade(self.conn,self.teacher,item["id"],"G1",student,
                GradeForm(revision=revision,event_revision=1,scores=scores,reason=reason))
        grade("60001",[5,3])
        with self.assertRaises(HTTPException): grade("60001",[6,3],1)
        grade("60001",[6,3],1,"Исправление")
        with self.assertRaises(HTTPException): grade("60001",[7,3],2,"Ошибка")
        grade("60002",[0,0])
        book = service.gradebook(self.conn,self.teacher,item["id"],"G1")
        self.assertEqual([r["total"] for r in book["students"]], ["9.00","0.00",None])
        with self.assertRaises(HTTPException): service.gradebook(self.conn,self.teacher,item["id"],"G2")
        with self.assertRaises(HTTPException): service.gradebook(self.conn,self.other,item["id"],"G1")
        with self.assertRaises(HTTPException):
            service.save_event(self.conn,self.teacher,"M1",self.event(revision=1,criteria=[{"name":"Проект","max":5},{"name":"Защита","max":5}]),item["id"])
        edited=service.save_event(self.conn,self.teacher,"M1",self.event(revision=1,due="2026-12-18T14:00:00+03:00"),item["id"])
        self.assertEqual(edited["latest_version"]["version"],2)
        history=self.conn.execute("SELECT old_scores,new_scores,reason FROM grade_history WHERE event_id=%s AND student_id='60001' ORDER BY revision DESC",(item["id"],)).fetchone()
        self.assertEqual((service.total(history["old_scores"]),service.total(history["new_scores"]),history["reason"]),("8.00","9.00","Исправление"))

    def test_syllabus_snapshot_review(self):
        doc=self.document()
        service.save_event(self.conn,self.teacher,"M1",self.event())
        form=SyllabusForm(revision=0,goals="Цели",outcomes="Результаты",process="Работа",assessment="Оценка",document_id=doc["id"])
        first=service.save_syllabus(self.conn,self.teacher,"M1",form)
        sent=service.save_syllabus(self.conn,self.teacher,"M1",form.model_copy(update={"revision":first["revision"],"dependency_token":first["token"],"submit":True}))
        self.assertEqual(sent["latest_version"]["version"],1)
        plan=drafts.view(self.conn,self.teacher,"plan","M1")
        rows=[drafts.editable("plan",row) for row in plan["rows"]]
        rows[0]["topic"]="Новая тема"
        drafts.change(self.conn,self.teacher,"plan","M1",DraftChange(revision=plan["revision"],source_token=plan["source_token"],rows=rows))
        changed=service.syllabus(self.conn,self.teacher,"M1")
        self.assertTrue(changed["needs_review"])
        self.assertNotEqual(changed["dependencies"]["plan"]["rows"][0]["topic"],sent["latest_version"]["content"]["dependencies"]["plan"]["rows"][0]["topic"])
        with self.assertRaises(HTTPException):
            service.save_syllabus(self.conn,self.teacher,"M1",form.model_copy(update={"revision":first["revision"],"dependency_token":first["token"],"submit":True}))
        second=service.save_syllabus(self.conn,self.teacher,"M1",form.model_copy(update={"revision":first["revision"],"dependency_token":changed["token"],"submit":True}))
        self.assertEqual(second["latest_version"]["version"],2)
        self.assertFalse(second["needs_review"])
