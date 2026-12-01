#!/bin/sh
# C&R Vault — db-init: set up the web app's database role (see app-role.sql).
#
# Runs in the one-shot "db-init" service with the superuser credentials, which
# only the db and db-init containers have. The web container gets the app
# role's password (DB_APP_PASSWORD) and never the superuser's.
#
# Copyright 2026 dincognito5 — PolyForm Noncommercial License 1.0.0
set -eu

: "${APP_DB_USER:=crvault_app}"
APP_DB_PASSWORD="${APP_DB_PASSWORD:-}"

case "$(printf '%s' "$APP_DB_PASSWORD" | tr 'A-Z' 'a-z')" in
    ""|change_me*|changeme*)
        echo "db-init: DB_APP_PASSWORD in .env is missing or still the example placeholder." >&2
        echo "db-init: set it to a strong, unique password (different from DB_PASSWORD)." >&2
        exit 1 ;;
esac
if [ "${#APP_DB_PASSWORD}" -lt 16 ]; then
    echo "db-init: DB_APP_PASSWORD must be at least 16 characters." >&2
    exit 1
fi
if [ "$APP_DB_PASSWORD" = "${PGPASSWORD:-}" ]; then
    echo "db-init: DB_APP_PASSWORD must differ from DB_PASSWORD (the superuser's)." >&2
    exit 1
fi

psql --no-psqlrc --single-transaction -v ON_ERROR_STOP=1 \
     -v app_user="$APP_DB_USER" -v app_password="$APP_DB_PASSWORD" \
     -f /crvault-db/app-role.sql >/dev/null
echo "db-init: role $APP_DB_USER is ready and owns the application's objects."
