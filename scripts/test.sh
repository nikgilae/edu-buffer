#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT="$PWD"
if [[ -x "$ROOT/.local/node-runtime/node_modules/.bin/node" ]]; then
  export PATH="$ROOT/.local/node-runtime/node_modules/.bin:$PATH"
fi
export DATABASE_URL=${DATABASE_URL:-"dbname=edu_buffer user=edu_buffer host=$ROOT/.local/postgres-socket port=${EDU_BUFFER_PG_PORT:-55432}"}
export EDU_BUFFER_TEST_DATABASE_URL=${EDU_BUFFER_TEST_DATABASE_URL:-$DATABASE_URL}
export EDU_BUFFER_CREDENTIALS=${EDU_BUFFER_CREDENTIALS:-"$ROOT/.local/demo-credentials.json"}
export EDU_BUFFER_PSQL=${EDU_BUFFER_PSQL:-"$(pg_config --bindir)/psql"}
export EDU_BUFFER_URL=${EDU_BUFFER_URL:-"http://127.0.0.1:${EDU_BUFFER_WEB_PORT:-5173}"}
source "$ROOT/scripts/verify-test-fixture.sh"
for iteration in {1..6}; do
  export "EDU_BUFFER_ITERATION${iteration}_ARTIFACTS=$ROOT/.local/test-artifacts/iteration-$iteration"
done
.venv/bin/python -m unittest discover -s backend/tests -v
npm --prefix frontend run test:e2e
