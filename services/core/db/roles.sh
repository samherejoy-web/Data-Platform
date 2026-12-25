#!/bin/sh
# Creates the two database roles. PostgreSQL runs this file on its first start. CI runs it too.
# pl_owner runs the migrations. pl_app is the application. Neither role is a superuser.
set -eu
: "${PL_OWNER_PASSWORD:?}" "${PL_APP_PASSWORD:?}"
export PL_OWNER_PASSWORD PL_APP_PASSWORD

# \getenv keeps the passwords out of the process list.
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<'SQL'
\getenv owner_password PL_OWNER_PASSWORD
\getenv app_password PL_APP_PASSWORD
CREATE ROLE pl_owner LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS
    PASSWORD :'owner_password';
CREATE ROLE pl_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS
    PASSWORD :'app_password';
-- The migrations make the schemas.
GRANT CREATE ON DATABASE :"DBNAME" TO pl_owner;
SQL
