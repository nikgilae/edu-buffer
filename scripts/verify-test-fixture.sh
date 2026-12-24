# Shared check for local acceptance scripts. Source after configuring the test URLs.
export EDU_READ_SOURCE=fixture
export PYTHONPATH="$ROOT/backend"
export DATABASE_URL=${DATABASE_URL:-$EDU_BUFFER_TEST_DATABASE_URL}
"$ROOT/.venv/bin/python" - <<'PY'
import json
import os
from urllib.request import urlopen
import psycopg
from app.storage.source_mode import verify_mode

for database in {os.environ["DATABASE_URL"], os.environ["EDU_BUFFER_TEST_DATABASE_URL"]}:
    with psycopg.connect(database, connect_timeout=5) as conn:
        verify_mode(conn)
with urlopen(os.environ["EDU_BUFFER_URL"].rstrip("/") + "/api/health", timeout=5) as response:
    if json.load(response).get("mode") != "demo":
        raise RuntimeError("Приёмочные сценарии запускаются только на демонстрационном источнике.")
PY
