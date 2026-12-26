#!/bin/sh
# Runs once, when Postgres starts with an empty data volume.
# Creates the login the interview-db server uses. The migrations grant it read and write on
# the rows only, so the server can't drop or change tables even if it is fooled.
set -eu
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  -v app_password="$INTERVIEW_DB_APP_PASSWORD" <<'SQL'
CREATE ROLE interview_db_app LOGIN PASSWORD :'app_password';
SQL
