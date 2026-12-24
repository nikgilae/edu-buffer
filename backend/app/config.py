import os
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
MOSCOW = ZoneInfo("Europe/Moscow")
DEMO_NOW = datetime(2026, 12, 15, 9, 0, tzinfo=MOSCOW)
DATABASE_URL = os.environ.get(
    "DATABASE_URL",
    f"dbname=edu_buffer user=edu_buffer host='{ROOT / '.local/postgres-socket'}' port=55432",
)
SECURE_COOKIE = os.environ.get("EDU_BUFFER_SECURE_COOKIE", "0") == "1"
READ_SOURCE = os.environ.get("EDU_READ_SOURCE", "fixture")
if READ_SOURCE not in {"fixture", "edu"}:
    raise RuntimeError("EDU_READ_SOURCE должен быть fixture или edu.")
EDU_WRITE_ENABLED = READ_SOURCE == "edu" and os.environ.get("EDU_WRITE_ENABLED") == "1"
COOKIE_NAME = "edu_buffer_live_session" if READ_SOURCE == "edu" else "edu_buffer_session"


def display_now():
    return datetime.now(MOSCOW) if READ_SOURCE == "edu" else DEMO_NOW
