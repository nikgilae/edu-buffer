#!/usr/bin/env bash
# Pull complete, checksum-verified pilot snapshots into the existing local
# protected workspace. A disconnected laptop can catch up at the next run.
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077
host=${EDU_BUFFER_SSH_HOST:?Set the SSH user and host}
key=${EDU_BUFFER_SSH_KEY:?Set the SSH private-key path}
known_hosts=${EDU_BUFFER_SSH_KNOWN_HOSTS:?Set the verified SSH known-hosts file}
destination=.local/yandex-server-backups
mkdir -p "$destination"
chmod 700 "$destination"
exec 9>"$destination/.pull.lock"
flock -n 9 || exit 0
ssh_options=(-F /dev/null -i "$key" -o IdentitiesOnly=yes -o BatchMode=yes -o ConnectTimeout=10 -o StrictHostKeyChecking=yes -o "UserKnownHostsFile=$known_hosts")
# rsync's remote shell takes a command string, so quote the SSH arguments.
printf -v remote_shell '%q ' ssh "${ssh_options[@]}"
verify() {
  python3 - "$1" <<'PY'
import hashlib
import json
import sys
from pathlib import Path
folder = Path(sys.argv[1])
try:
    manifest = json.loads((folder / 'manifest.json').read_text())
    with (folder / 'database.dump').open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    if manifest['mode'] != 'edu' or digest != manifest['dump_sha256']:
        raise ValueError('Incompatible snapshot')
except (OSError, ValueError, KeyError):
    raise SystemExit(1)
PY
}
list=$(ssh "${ssh_options[@]}" "$host" 'cd /srv/edu-buffer && sudo -u edu-buffer find .local/backups/edu -mindepth 1 -maxdepth 1 -type d -name "edu-*" -printf "%f\n"')
if [[ -z "$list" ]]; then
  echo 'No completed server backups found' >&2
  exit 1
fi
while IFS= read -r snapshot; do
  if [[ ! "$snapshot" =~ ^edu-[0-9]{8}T[0-9]{12}Z$ ]]; then
    echo 'Unexpected server snapshot name' >&2
    exit 1
  fi
  if [[ -d "$destination/$snapshot" ]]; then
    if ! verify "$destination/$snapshot"; then
      echo "Existing local snapshot failed verification: $snapshot" >&2
      exit 1
    fi
    continue
  fi
  temporary=$(mktemp -d "$destination/.pending-XXXXXX")
  trap 'rm -rf -- "$temporary"' EXIT
  rsync -a --no-owner --no-group --chmod=D700,F600 -e "$remote_shell" \
    --rsync-path='cd /srv/edu-buffer && sudo -u edu-buffer rsync' \
    "$host:/srv/edu-buffer/.local/backups/edu/$snapshot/" "$temporary/"
  verify "$temporary"
  mv "$temporary" "$destination/$snapshot"
  trap - EXIT
  echo "Verified local backup: $snapshot"
done <<< "$list"
