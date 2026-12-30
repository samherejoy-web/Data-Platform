#!/bin/sh
# Starts the production files as a separate project on this computer, and examines them.
# It uses https://localhost, a mail catcher and new secrets. At the end it removes all of them.
# Usage: sh scripts/check-production.sh [--no-build]
set -eu
umask 077
cd "$(dirname "$0")/.."
work=$(mktemp -d)
export PROJECT=prooflead-check ENV_FILE="$work/env" IMAGE_TAG=check PROXY_BIND=127.0.0.1
mail=prooflead-check-mail
prod() { sh scripts/prod.sh "$@"; }
finish() {
  code=$?
  [ "$code" = 0 ] || prod logs --tail 30 || true
  docker rm -f "$mail" >/dev/null 2>&1 || true
  prod --profile local --profile search down -v >/dev/null 2>&1 || true
  rm -rf "${work:?}"
  exit "$code"
}
trap finish EXIT
trap 'exit 130' INT TERM

# A name that Compose does not read has no effect, and nobody sees a warning.
for name in $(sed -n 's/^\([A-Z0-9_]*\)=.*/\1/p' .env.production.example); do
  grep -q "\${$name[}:]" compose.yaml compose.production.yaml ||
    { echo "FAIL Compose does not read $name of .env.production.example"; exit 1; }
done
echo "PASS Compose reads each name of .env.production.example"

sh scripts/production-secrets.sh "$ENV_FILE" > /dev/null
sed -i -e 's/^SITE_DOMAIN=.*/SITE_DOMAIN=localhost/' -e "s/^SMTP_HOST=.*/SMTP_HOST=$mail/" \
  -e 's/^SMTP_PORT=.*/SMTP_PORT=1025/' -e 's/^SMTP_FROM=.*/SMTP_FROM=no-reply@company.example/' "$ENV_FILE"
[ "${1:-}" = --no-build ] || prod build core web
prod up -d --wait
# Above 90 percent, OpenSearch refuses a new index, and then the restore fails without a clear cause.
used=$(prod exec -T opensearch df -P /usr/share/opensearch/data | awk 'NR == 2 { print $5 + 0 }')
[ "$used" -lt 90 ] || { echo "FAIL the disk is $used percent full. The search needs less than 90."; exit 1; }
docker run -d --name "$mail" --network prooflead-check_default -p 127.0.0.1:18025:8025 \
  axllent/mailpit:v1.35.1 > /dev/null

# Caddy makes its own certificate authority for localhost.
prod exec -T proxy cat /data/caddy/pki/authorities/local/root.crt > "$work/root.crt"
export STAFF_COMMAND="sh scripts/prod.sh exec -T -e STAFF_NAME=Check web node scripts/staff-grant.mts"
# The first argument is "closed" if no market is open.
stack() { MARKETS="${1:-open}" NODE_EXTRA_CA_CERTS="$work/root.crt" node scripts/stack-check.mjs https://localhost http://127.0.0.1:18025; }
closed() { stack closed > "$work/closed" || { grep FAIL "$work/closed"; exit 1; }; }
is() { if [ "$2" = "$3" ]; then echo "PASS $1"; else echo "FAIL $1: $2, not $3"; exit 1; fi; }
users() { prod exec -T postgres psql -U prooflead -tAc 'SELECT count(*) FROM "User"' prooflead; }
# A person who opted out after the backup must stay in the list after the restore.
sql() { prod exec -T postgres psql -U prooflead -tAc "$1" prooflead; }
opted_out() { sql "SELECT count(*) FROM core.suppressions WHERE digest = sha256('$1')"; }
opt_out() { sql "INSERT INTO core.suppressions (kind, digest, source, reason, created_by)
  VALUES ('email', sha256('$1'), 'opt_out', 'An entry of this check', 'check')" > /dev/null; }
# A market that closed after the backup must stay closed after the restore.
open_markets() { sql "SELECT jsonb_array_length(gates -> 'open') FROM core.gate_versions
  ORDER BY id DESC LIMIT 1"; }
# Writes or reads one file through the storage code of the core service.
file() { prod exec -T core /app/.venv/bin/python -c "
import asyncio, sys
from prooflead.config import Settings
from prooflead.storage import S3Storage
store = S3Storage(Settings())
if sys.argv[1] == 'put': asyncio.run(store.put('check', sys.argv[2].encode()))
else: print((asyncio.run(store.get('check')) or b'').decode())" "$@"; }

is "HTTP goes to HTTPS" "$(curl -s -o /dev/null -w '%{http_code} %{redirect_url}' http://localhost/)" "308 https://localhost/"
is "only the proxy has public ports" "$(docker ps --filter label=com.docker.compose.project=prooflead-check --filter publish=1-65535 --format '{{.Label "com.docker.compose.service"}}')" proxy
stack
file put before
opt_out before
before=$(users)
folder=$(sh scripts/backup.sh "$work/backups")
file put after
opt_out after
is "open markets before" "$(open_markets)" 2
sql "$(cat scripts/close-markets.sql)" > /dev/null
closed
is "a new account after the backup" "$(users)" "$((before + 1))"
sh scripts/restore.sh "$folder" replace-all-data > /dev/null
is "accounts after the restore" "$(users)" "$before"
is "opt-outs after the restore" "$(opted_out before) $(opted_out after)" "1 1"
is "open markets after the restore" "$(open_markets)" 0
is "files after the restore" "$(file get)" before
closed
echo "PASS the app works after the restore"
