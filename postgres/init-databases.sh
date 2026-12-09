#!/bin/bash
# Creates one database and one login role per service so no service can read another's data.
# Runs once, on first start of an empty data volume (docker-entrypoint-initdb.d).
set -euo pipefail

create_db() {
  local name="$1" password="$2"
  if [ -z "$password" ]; then
    echo "missing password for database '$name'" >&2
    exit 1
  fi
  psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres \
       -v pw="$password" -v role="$name" -v db="$name" <<-'EOSQL'
	SELECT format('CREATE ROLE %I LOGIN PASSWORD %L', :'role', :'pw') \gexec
	SELECT format('CREATE DATABASE %I OWNER %I', :'db', :'role') \gexec
	SELECT format('REVOKE ALL ON DATABASE %I FROM PUBLIC', :'db') \gexec
EOSQL
}

create_db auth    "${AUTH_DB_PASSWORD:-}"
create_db catalog "${CATALOG_DB_PASSWORD:-}"
create_db orders  "${ORDERS_DB_PASSWORD:-}"
