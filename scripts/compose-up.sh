#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077
export EDU_READ_SOURCE=${EDU_READ_SOURCE:-fixture}
project=()
case "$EDU_READ_SOURCE" in
  fixture)
    export EDU_BUFFER_COMPOSE_DATA=compose
    ;;
  edu)
    export EDU_BUFFER_COMPOSE_DATA=compose-live
    export EDU_BUFFER_WEB_PORT=${EDU_BUFFER_WEB_PORT:-5176}
    project=(--project-name edu-buffer-live)
    ;;
  *) echo "EDU_READ_SOURCE должен быть fixture или edu" >&2; exit 1 ;;
esac
mkdir -p ".local/$EDU_BUFFER_COMPOSE_DATA"
env_file=".local/$EDU_BUFFER_COMPOSE_DATA.env"
if [[ ! -f "$env_file" ]]; then
  printf 'EDU_BUFFER_DB_PASSWORD=%s\nEDU_BUFFER_UID=%s\nEDU_BUFFER_GID=%s\n' "$(python3 -c 'import secrets; print(secrets.token_hex(24))')" "$(id -u)" "$(id -g)" > "$env_file"
fi
docker compose "${project[@]}" --env-file "$env_file" up --build "$@"
