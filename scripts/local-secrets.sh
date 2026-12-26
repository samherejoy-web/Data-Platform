#!/bin/sh
# Fills the local secrets that are empty or missing in an .env file. It keeps the other values.
# Usage: sh scripts/local-secrets.sh .env
set -eu
umask 077
file=$1
# A stop between the two steps of put must not leave the secrets in this file.
trap 'rm -f "$file.new"' EXIT
# Only the owner can read the secrets.
chmod 600 "$file"

value() { sed -n "s/^$1=//p" "$file" | tail -n 1; }

# Writes one line. The value goes through the environment, so no command line shows it.
put() {
  NAME=$1 VALUE=$2 awk '
    BEGIN { name = ENVIRON["NAME"]; line = name "=" ENVIRON["VALUE"] }
    index($0, name "=") == 1 { if (!done) print line; done = 1; next }
    { print }
    END { if (!done) print line }
  ' "$file" > "$file.new"
  # cat keeps the permissions of the file.
  cat "$file.new" > "$file"
  rm "$file.new"
}

one_line() { awk '{ printf "%s%s", separator, $0; separator = "\\n" }'; }

# Hexadecimal, because the password is also a part of a URL.
[ -n "$(value PL_WEB_PASSWORD)" ] ||
  put PL_WEB_PASSWORD "$(openssl rand -hex 24)"

[ -n "$(value NEXTAUTH_SECRET)" ] ||
  put NEXTAUTH_SECRET "$(openssl rand -base64 32)"

[ -n "$(value PL_DATA_KEYS)" ] ||
  put PL_DATA_KEYS "1:$(openssl rand -hex 32)"

[ -n "$(value PL_HASH_KEY)" ] ||
  put PL_HASH_KEY "$(openssl rand -hex 32)"

[ -n "$(value PL_TOTP_KEY)" ] ||
  put PL_TOTP_KEY "$(openssl rand -hex 32)"

if [ -z "$(value PL_TOKEN_PRIVATE_KEY)" ]; then
  if [ -n "$(value PL_TOKEN_PUBLIC_KEY)" ]; then
    echo "$file has PL_TOKEN_PUBLIC_KEY, but not PL_TOKEN_PRIVATE_KEY. Add it, or empty both." >&2
    exit 1
  fi
  put PL_TOKEN_PRIVATE_KEY "$(openssl genpkey -algorithm ed25519 | one_line)"
fi
if [ -z "$(value PL_TOKEN_PUBLIC_KEY)" ]; then
  put PL_TOKEN_PUBLIC_KEY "$(value PL_TOKEN_PRIVATE_KEY |
    awk '{ gsub(/\\n/, "\n"); print }' | openssl pkey -pubout | one_line)"
fi
