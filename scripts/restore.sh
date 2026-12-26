#!/bin/sh
# Replaces all production data with a backup. The app is down during this time.
# Usage: sh scripts/restore.sh FOLDER replace-all-data
set -eu
cd "$(dirname "$0")/.."
folder=${1:-}
if [ ! -f "$folder/SHA256SUMS" ] || [ "${2:-}" != replace-all-data ]; then
  echo "Usage: sh scripts/restore.sh FOLDER replace-all-data" >&2
  exit 2
fi
prod() { sh scripts/prod.sh "$@"; }
# Examine the backup before the first change.
(cd "$folder" && sha256sum -c SHA256SUMS)
prod up -d --wait postgres
prod exec -T postgres pg_restore --list < "$folder/database.dump" > /dev/null
prod stop proxy web core worker storage
# The index is newer than the backup. The worker makes a new one from the restored records.
prod up -d --wait opensearch
prod exec -T opensearch curl -fsS -X DELETE 'http://127.0.0.1:9200/people*,companies*' > /dev/null
prod exec -T postgres pg_restore -U prooflead -d postgres --clean --if-exists --create \
  --exit-on-error < "$folder/database.dump"
prod run --rm --no-deps -T --entrypoint sh storage -c \
  'find /data -mindepth 1 -delete && tar -C /data -xf -' < "$folder/storage.tar"
# The migrations run again, so an old backup works with a newer version of the app.
prod up -d --wait
