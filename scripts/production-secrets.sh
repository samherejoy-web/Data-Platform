#!/bin/sh
# Makes .env.production, or fills the secrets in it that are empty. It keeps the other values.
# Usage: sh scripts/production-secrets.sh [FILE]
set -eu
umask 077
cd "$(dirname "$0")/.."
file=${1:-.env.production}
[ -f "$file" ] || cp .env.production.example "$file"
trap 'rm -f "$file.new"' EXIT
# Hexadecimal, because some of these values are also a part of a URL.
for name in POSTGRES_PASSWORD PL_OWNER_PASSWORD PL_APP_PASSWORD PL_S3_ACCESS_KEY PL_S3_SECRET_KEY; do
  # openssl writes to awk directly, so no command line shows the value.
  openssl rand -hex 24 | NAME=$name awk '
    BEGIN { name = ENVIRON["NAME"]; getline value < "-" }
    $0 == name "=" { print name "=" value; next }
    { print }
  ' "$file" > "$file.new"
  cat "$file.new" > "$file"
done
sh scripts/local-secrets.sh "$file"
echo "$file is ready. Set the values that are still empty:"
for name in SITE_DOMAIN SMTP_HOST SMTP_FROM; do
  grep -q "^$name=$" "$file" && echo "  $name"
done
exit 0
