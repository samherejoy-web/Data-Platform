#!/bin/sh
# Writes the suppression lists of the production database to a file. A restore of an old backup
# needs the newest file. The file has only keyed hashes, and no contact value.
# Usage: sh scripts/suppression-export.sh [FILE]
set -eu
umask 077
cd "$(dirname "$0")/.."
file=${1:-backups/suppression.jsonl}
mkdir -p "$(dirname "$file")"
{ echo 'COPY ('; cat scripts/suppression-export.sql; echo ') TO STDOUT;'; } |
  sh scripts/prod.sh exec -T postgres psql -qX -v ON_ERROR_STOP=1 -U prooflead -d prooflead > "$file.part"
# The last line shows that the file is complete. A fault keeps the file from before.
tail -n 1 "$file.part" | grep -q '"end"'
mv "$file.part" "$file"
