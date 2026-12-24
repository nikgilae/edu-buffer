#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."
ROOT="$PWD"
umask 077
mkdir -p .local
chmod 700 .local
if [[ -x "$ROOT/.local/node-runtime/node_modules/.bin/node" ]]; then
  export PATH="$ROOT/.local/node-runtime/node_modules/.bin:$PATH"
fi
clear_edu_session() {
  unset EDU_ACCESS_TOKEN EDU_COOKIE EDU_FP EDU_USER_ID EDU_CLIENT_VERSION EDU_CURRENT_PATH
}
without_edu_session() (
  clear_edu_session
  exec "$@"
)
PG_BIN=${PG_BIN:-$(without_edu_session pg_config --bindir)}
export EDU_READ_SOURCE=${EDU_READ_SOURCE:-fixture}
case "$EDU_READ_SOURCE" in
  fixture)
    clear_edu_session
    PG_PORT=${EDU_BUFFER_PG_PORT:-55432}
    API_PORT=${EDU_BUFFER_API_PORT:-8000}
    WEB_PORT=${EDU_BUFFER_WEB_PORT:-5173}
    SOCKET="$ROOT/.local/postgres-socket"
    PG_DATA="$ROOT/.local/postgres"
    PG_LOG="$ROOT/.local/postgres.log"
    DB_NAME=edu_buffer
    CREDENTIALS=${EDU_BUFFER_DEMO_CREDENTIALS_FILE:-"$ROOT/.local/demo-credentials.json"}
    ;;
  edu)
    PG_PORT=${EDU_BUFFER_PG_PORT:-55433}
    API_PORT=${EDU_BUFFER_API_PORT:-8001}
    WEB_PORT=${EDU_BUFFER_WEB_PORT:-5175}
    SOCKET="$ROOT/.local/edu-postgres-socket"
    PG_DATA="$ROOT/.local/edu-postgres"
    PG_LOG="$ROOT/.local/edu-postgres.log"
    DB_NAME=edu_buffer_live
    CREDENTIALS=${EDU_BUFFER_LIVE_CREDENTIALS_FILE:-"$ROOT/.local/edu-credentials.json"}
    ;;
  *) echo "EDU_READ_SOURCE должен быть fixture или edu" >&2; exit 1 ;;
esac

mkdir -p "$SOCKET"
chmod 700 "$SOCKET"
if [[ ! -x .venv/bin/python ]]; then
  without_edu_session uv venv --python "${EDU_BUFFER_PYTHON:-3.12.16}" .venv
fi
without_edu_session uv pip install --python .venv/bin/python -r backend/requirements.txt
[[ -d frontend/node_modules ]] || without_edu_session npm --prefix frontend ci
if [[ ! -f "$PG_DATA/PG_VERSION" ]]; then
  without_edu_session "$PG_BIN/initdb" -D "$PG_DATA" --username=edu_buffer --auth=trust --locale=C.UTF-8 --encoding=UTF8 --no-instructions
fi
started_pg=0
if ! without_edu_session "$PG_BIN/pg_ctl" -D "$PG_DATA" status >/dev/null; then
  without_edu_session "$PG_BIN/pg_ctl" -D "$PG_DATA" -l "$PG_LOG" -o "-k '$SOCKET' -p $PG_PORT -h ''" start
  started_pg=1
fi
api_pid=""
web_pid=""
cleanup() {
  [[ -z "$web_pid" ]] || kill "$web_pid" 2>/dev/null || true
  [[ -z "$api_pid" ]] || kill "$api_pid" 2>/dev/null || true
  if [[ "$started_pg" == 1 ]]; then without_edu_session "$PG_BIN/pg_ctl" -D "$PG_DATA" stop -m fast; fi
}
trap cleanup EXIT
trap 'exit 0' INT TERM
export DATABASE_URL="dbname=$DB_NAME user=edu_buffer host='$SOCKET' port=$PG_PORT"
export PYTHONPATH="$ROOT/backend"
if ! without_edu_session "$PG_BIN/psql" "dbname=postgres user=edu_buffer host='$SOCKET' port=$PG_PORT" -Atc "SELECT 1 FROM pg_database WHERE datname = '$DB_NAME'" | grep -qx 1; then
  without_edu_session "$PG_BIN/createdb" -h "$SOCKET" -p "$PG_PORT" -U edu_buffer "$DB_NAME"
fi
without_edu_session .venv/bin/python -m app.migrate
without_edu_session .venv/bin/python -m app.seed
.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port "$API_PORT" --no-access-log &
api_pid=$!
(
  clear_edu_session
  unset DATABASE_URL
  cd frontend
  export EDU_BUFFER_API_URL="http://127.0.0.1:$API_PORT"
  exec node node_modules/vite/bin/vite.js --host 127.0.0.1 --port "$WEB_PORT" --strictPort
) &
web_pid=$!
printf '\nEdu Buffer (%s): http://127.0.0.1:%s/\nЛокальные данные для входа: %s\n' "$EDU_READ_SOURCE" "$WEB_PORT" "$CREDENTIALS"
wait -n "$api_pid" "$web_pid"
