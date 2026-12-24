#!/bin/sh
# Creates pl_web, the database role of the web app. You can run this file again.
# PostgreSQL runs it on its first start. For an old volume, use "make web-role".
# pl_web owns the tables in the schema public. It has no rights in the schema core.
set -eu

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  -v web_password="${PL_WEB_PASSWORD:?}" <<'SQL'
SELECT 'CREATE ROLE pl_web'
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'pl_web') \gexec
ALTER ROLE pl_web LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS
    PASSWORD :'web_password';
-- The SSO library also makes tables when the web app starts.
GRANT USAGE, CREATE ON SCHEMA public TO pl_web;
SQL
