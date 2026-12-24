"""Persistent demo destination; deliberately independent of the Edu read cache."""

from psycopg.types.json import Jsonb
from app.work.drafts import fingerprint


def target_key(target):
    return fingerprint(target)


def read(conn, account_id, target, fallback):
    result = conn.execute("SELECT value FROM simulated_values WHERE account_id=%s AND target_key=%s",
                          (account_id, target_key(target))).fetchone()
    return result["value"] if result else fallback


def write(conn, account_id, target, value):
    conn.execute(
        """INSERT INTO simulated_values(account_id,target_key,value,writes) VALUES(%s,%s,%s,1)
           ON CONFLICT(account_id,target_key) DO UPDATE SET value=EXCLUDED.value,
           writes=simulated_values.writes+1,updated_at=now()""",
        (account_id, target_key(target), Jsonb(value))
    )


def changed_value(expected):
    if "topic" in expected:
        return {**expected, "topic": "Изменено в имитаторе Edu"}
    if "status" in expected:
        return {"status": "absent" if expected["status"] == "present" else "present", "valueID": "sim-conflict"}
    return {"external_change": "Конкурирующее изменение в имитаторе", "value": expected}
