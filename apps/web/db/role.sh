#!/bin/sh
# Creates pl_web, the database role of the web app. You can run this file again.
# PostgreSQL runs it on its first start. For an old volume, "make up" runs it.
# pl_web owns the tables in the schema public. It has no rights in the schema core.
# The tests set PL_WEB_ROLE to make a role with a different name.
set -eu
: "${PL_WEB_PASSWORD:?}"
export PL_WEB_PASSWORD PL_WEB_ROLE="${PL_WEB_ROLE:-pl_web}"

# \getenv keeps the password out of the process list.
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<'SQL'
\getenv web_role PL_WEB_ROLE
\getenv web_password PL_WEB_PASSWORD
SELECT format('CREATE ROLE %I', :'web_role')
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = :'web_role') \gexec
ALTER ROLE :"web_role" LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS
    PASSWORD :'web_password';
-- The SSO library also makes tables when the web app starts.
GRANT USAGE, CREATE ON SCHEMA public TO :"web_role";
SQL
