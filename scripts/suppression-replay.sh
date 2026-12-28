#!/bin/sh
# Adds the entries of a file from suppression-export.sh to the production database.
# It is one transaction: after a fault, the lists stay the same.
# Usage: sh scripts/suppression-replay.sh FILE
set -eu
cd "$(dirname "$0")/.."
file=${1:?Usage: sh scripts/suppression-replay.sh FILE}
[ -r "$file" ] || { echo "The file $file is not there." >&2; exit 2; }
{
  echo 'CREATE TEMP TABLE suppression_lines (line jsonb) ON COMMIT DROP;'
  echo 'COPY suppression_lines FROM STDIN;'
  cat "$file"
  echo '\.'
  cat scripts/suppression-replay.sql
} | sh scripts/prod.sh exec -T postgres psql -qX -1 -v ON_ERROR_STOP=1 -U prooflead -d prooflead > /dev/null
