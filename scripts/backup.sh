#!/bin/sh
# Writes one backup of the production data: the database and the uploaded files.
# Usage: sh scripts/backup.sh [FOLDER]. The files hold personal data. Keep them encrypted.
set -eu
umask 077
cd "$(dirname "$0")/.."
root=${1:-backups}
target=$root/$(date -u +%Y%m%dT%H%M%SZ)
prod() { sh scripts/prod.sh "$@"; }
mkdir -p "$root"
mkdir "$target.part"
prod exec -T postgres pg_dump -U prooflead -Fc --create prooflead > "$target.part/database.dump"
# A pause stops all writes, so the files in the copy agree. It takes some seconds.
trap 'prod unpause storage >/dev/null 2>&1 || true' EXIT
prod pause storage >/dev/null 2>&1
prod run --rm --no-deps -T --entrypoint tar storage -C /data -cf - . > "$target.part/storage.tar"
prod unpause storage >/dev/null 2>&1
trap - EXIT
# A name without ".part" shows that the backup is complete.
(cd "$target.part" && sha256sum database.dump storage.tar > SHA256SUMS)
mv "$target.part" "$target"
echo "$target"
