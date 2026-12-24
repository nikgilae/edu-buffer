#!/bin/sh
set -eu
# Run only during creation of a new PostgreSQL volume. The application owns its
# database for migrations but receives no cluster-wide superuser permissions.
psql --username "$POSTGRES_USER" --dbname postgres --set ON_ERROR_STOP=1 <<'SQL'
\getenv app_password EDU_BUFFER_DB_PASSWORD
CREATE ROLE edu_buffer LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION PASSWORD :'app_password';
CREATE DATABASE edu_buffer OWNER edu_buffer;
SQL
