#!/usr/bin/env bash
# Runs inside the MySQL image; no host MySQL client is needed.
set +x
set -euo pipefail
: "${GATEWAY_DATABASE_PASSWORD:?Set BISHENG_GATEWAY_DB_PASSWORD before enabling Gateway}"
case "$GATEWAY_DATABASE_PASSWORD" in
  *$'\r'*|*$'\n'*) printf 'Gateway database password must be single-line\n' >&2; exit 1 ;;
esac
mysql --defaults-extra-file=/run/secrets/mysql-client.cnf --host=mysql < /schema.sql
password=${GATEWAY_DATABASE_PASSWORD//\\/\\\\}
password=${password//\'/\'\'}
{
  printf "CREATE USER IF NOT EXISTS 'bisheng_gateway'@'%%' IDENTIFIED BY '%s';\n" "$password"
  printf "GRANT ALL PRIVILEGES ON bisheng_gateway.* TO 'bisheng_gateway'@'%%';\n"
} | mysql --defaults-extra-file=/run/secrets/mysql-client.cnf --host=mysql \
    --init-command="SET SESSION sql_mode = REPLACE(@@sql_mode, 'NO_BACKSLASH_ESCAPES', '')"
# Never rotate an existing business account implicitly. Verify the saved password instead.
client=$(mktemp)
trap 'rm -f -- "$client"' EXIT
option=${GATEWAY_DATABASE_PASSWORD//\\/\\\\}
option=${option//\"/\\\"}
printf '[client]\nuser=bisheng_gateway\npassword="%s"\n' "$option" > "$client"
mysql --defaults-extra-file="$client" --host=mysql --database=bisheng_gateway --execute='SELECT 1' >/dev/null
