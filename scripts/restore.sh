#!/bin/sh
# Replaces all production data with a backup. The app is down during this time.
# Usage: sh scripts/restore.sh FOLDER replace-all-data [FILE | no-newer-list]
# FILE has the newest suppression lists, from suppression-export.sh. Without it, the script reads
# the lists of the database that it replaces. The app starts only if the replay of them is good,
# because a person who opted out after the backup must not come back.
set -eu
cd "$(dirname "$0")/.."
folder=${1:-}
if [ ! -f "$folder/SHA256SUMS" ] || [ "${2:-}" != replace-all-data ]; then
  echo "Usage: sh scripts/restore.sh FOLDER replace-all-data [FILE | no-newer-list]" >&2
  exit 2
fi
lists=${3:-}
case $lists in
  ''|no-newer-list) ;;
  *) [ -r "$lists" ] || { echo "The file $lists is not there." >&2; exit 2; } ;;
esac
prod() { sh scripts/prod.sh "$@"; }
# Examine the backup before the first change.
(cd "$folder" && sha256sum -c SHA256SUMS)
prod up -d --wait postgres
prod exec -T postgres pg_restore --list < "$folder/database.dump" > /dev/null
prod stop proxy web core worker storage
if [ -z "$lists" ]; then
  sh scripts/suppression-export.sh "$folder/suppression-$(date -u +%Y%m%dT%H%M%SZ).jsonl" || {
    echo "The database of now gives no suppression lists. Give the newest file of" >&2
    echo "suppression-export.sh, or no-newer-list if there is none. The app is down, and no data" >&2
    echo "changed. To start the app again, run: make prod-up" >&2
    exit 1
  }
fi
# The index is newer than the backup. The worker makes a new one from the restored records.
prod up -d --wait opensearch
prod exec -T opensearch curl -fsS -X DELETE 'http://127.0.0.1:9200/people*,companies*' > /dev/null
prod exec -T postgres pg_restore -U prooflead -d postgres --clean --if-exists --create \
  --exit-on-error < "$folder/database.dump"
prod run --rm --no-deps -T --entrypoint sh storage -c \
  'find /data -mindepth 1 -delete && tar -C /data -xf -' < "$folder/storage.tar"
# The migrations run again, so an old backup works with a newer version of the app.
prod run --rm -T migrate > /dev/null
# The folder can also have lists of a restore that stopped. A replay only adds, so use all of them.
[ -f "$lists" ] || lists=
for file in "$folder"/suppression-*.jsonl ${lists:+"$lists"}; do
  [ -f "$file" ] || continue
  sh scripts/suppression-replay.sh "$file" || {
    echo "The replay of the suppression lists in $file failed. The app stays down." >&2
    exit 1
  }
done
prod up -d --wait
