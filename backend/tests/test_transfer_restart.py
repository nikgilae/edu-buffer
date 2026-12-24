"""Verify an uncertain result across two independent API server processes."""

import json
import os
import secrets
import socket
import subprocess
import sys
import time
import unittest
from urllib.request import Request, urlopen
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row

from app.api.transfer import Binding, Prepare
from app.api.work import DraftChange
from app.config import COOKIE_NAME, DATABASE_URL
from app.domain.security import session_hash
from app.transfer import service, simulator
from app.work import drafts


class RestartTest(unittest.TestCase):
    def test_timeout_survives_api_restart(self):
        owner, actor = uuid4(), uuid4()
        token = secrets.token_urlsafe(32)
        with psycopg.connect(DATABASE_URL, row_factory=dict_row) as conn:
            for uid, role in [(owner, "teacher"), (actor, "responsible")]:
                conn.execute(
                    """INSERT INTO accounts(id,login,display_name,password_hash,role,expires_at)
                       VALUES(%s,%s,'Тест перезапуска','test',%s,now()+interval '1 day')""",
                    (uid, "test.restart."+uid.hex, role)
                )
            conn.execute("INSERT INTO assignments(account_id,module_id) VALUES(%s,'M1')", (owner,))
            conn.execute("INSERT INTO sessions(token_hash,account_id,expires_at) VALUES(%s,%s,now()+interval '1 hour')",
                         (session_hash(token),actor))
            teacher={"id":owner,"role":"teacher"}
            responsible={"id":actor,"role":"responsible"}
            current=drafts.view(conn,teacher,"plan","M1")
            rows=[drafts.editable("plan",row) for row in current["rows"]]
            rows[0]["topic"]="Проверка перезапуска API"
            drafts.change(conn,teacher,"plan","M1",DraftChange(revision=current["revision"],source_token=current["source_token"],rows=rows),submit=True)
            service.bind(conn,owner,responsible,Binding(user_id="90002",teacher_id="10001",reason="Тест"))
            item=service.dashboard(conn,owner)["items"][0]
            job=service.prepare(conn,owner,responsible,Prepare(key=item["key"],token=item["token"]))
            row=job["rows"][0]
        self.addCleanup(self.cleanup_records, owner, actor)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1",0))
            port=sock.getsockname()[1]
        host=f"http://127.0.0.1:{port}"
        endpoint=f"/api/transfer/accounts/{owner}/jobs/{job['id']}"

        def request(path, body=None):
            data=json.dumps(body).encode() if body is not None else None
            req=Request(host+path,data=data,headers={"Cookie":COOKIE_NAME+"="+token,"Content-Type":"application/json"})
            with urlopen(req,timeout=5) as response:
                return json.load(response)

        def start():
            proc=subprocess.Popen([sys.executable,"-m","uvicorn","app.main:app","--host","127.0.0.1","--port",str(port)],
                                  env=os.environ.copy(),stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            deadline=time.monotonic()+12
            while time.monotonic()<deadline:
                if proc.poll() is not None:
                    raise RuntimeError("API test process failed to start")
                try:
                    request("/api/health")
                    return proc
                except OSError:
                    time.sleep(.15)
            self.stop(proc)
            raise RuntimeError("API test process startup timed out")

        first=start()
        try:
            uncertain=request(endpoint+"/send",{"mode":"timeout","row_ids":[str(row["id"])]})
            self.assertEqual(uncertain["rows"][0]["status"],"unknown")
        finally:
            self.stop(first)
        second=start()
        try:
            recovered=request(endpoint+"/verify",{})
            self.assertEqual(recovered["rows"][0]["status"],"simulated")
            repeat=request(endpoint+"/send",{"mode":"success","row_ids":[str(row["id"])]})
            self.assertEqual(repeat["rows"][0]["attempts"],1)
            with psycopg.connect(DATABASE_URL,row_factory=dict_row) as conn:
                count=conn.execute("SELECT writes FROM simulated_values WHERE account_id=%s AND target_key=%s",
                                   (owner,simulator.target_key(row["target"]))).fetchone()
                self.assertEqual(count["writes"],1)
        finally:
            self.stop(second)

    @staticmethod
    def stop(proc):
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)

    @staticmethod
    def cleanup_records(owner,actor):
        with psycopg.connect(DATABASE_URL) as conn:
            conn.execute("DELETE FROM transfer_audit WHERE account_id=%s",(owner,))
            conn.execute("DELETE FROM transfer_rows WHERE job_id IN (SELECT id FROM transfer_jobs WHERE account_id=%s)",(owner,))
            conn.execute("DELETE FROM transfer_jobs WHERE account_id=%s",(owner,))
            conn.execute("DELETE FROM simulated_values WHERE account_id=%s",(owner,))
            conn.execute("DELETE FROM transfer_profiles WHERE account_id=%s",(owner,))
            conn.execute("DELETE FROM work_versions WHERE author_id=%s",(owner,))
            conn.execute("DELETE FROM work_drafts WHERE owner_id=%s",(owner,))
            conn.execute("DELETE FROM accounts WHERE id IN (%s,%s)",(owner,actor))
