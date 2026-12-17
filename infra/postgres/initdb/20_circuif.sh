#!/usr/bin/env bash
# Prepares the Circuif databases on first start (empty data directory only).
#
# The official entrypoint runs this against a temporary server that only
# listens on the Unix socket. It is the only init script: it enables every
# extension the application needs. Every statement is idempotent so a manual
# re-run is harmless.
#
# Extensions are enabled in template1 first so any database created later
# (for example by test fixtures) inherits them.
set -euo pipefail

readonly test_db="${POSTGRES_TEST_DB:-circuif_test}"
readonly psql_cmd=(psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --no-password --no-psqlrc)

enable_extensions() {
	echo "circuif: enabling extensions in database '$1'"
	"${psql_cmd[@]}" --dbname "$1" <<-'EOSQL'
		CREATE EXTENSION IF NOT EXISTS postgis;
		CREATE EXTENSION IF NOT EXISTS pg_trgm;
		CREATE EXTENSION IF NOT EXISTS citext;
		CREATE EXTENSION IF NOT EXISTS vector;
	EOSQL
}

enable_extensions template1
enable_extensions "$POSTGRES_DB"

echo "circuif: ensuring test database '$test_db' exists"
# CREATE DATABASE cannot run inside a DO block; \gexec runs it only when missing.
"${psql_cmd[@]}" --dbname postgres --set test_db="$test_db" --set owner="$POSTGRES_USER" <<-'EOSQL'
	SELECT format('CREATE DATABASE %I OWNER %I', :'test_db', :'owner')
	WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = :'test_db')
	\gexec
EOSQL

enable_extensions "$test_db"
