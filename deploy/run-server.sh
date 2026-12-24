#!/bin/bash
set -euo pipefail
cd /srv/edu-buffer
set -a
if [[ -f /etc/edu-buffer/edu-session.env ]]; then source /etc/edu-buffer/edu-session.env; fi
source /etc/edu-buffer/runtime.env
set +a
exec docker compose --project-name edu-buffer-live --env-file .local/compose-live.env -f compose.yaml -f deploy/compose.server.yaml "$@"
