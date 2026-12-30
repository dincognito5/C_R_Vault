#!/bin/sh
# C&R Vault — container entrypoint
#
# Starts as root only long enough to prepare files, then runs the app as the
# unprivileged "crvault" user, so a bug in the app can't act as root inside
# the container:
#   1. Data volumes created by older versions (which ran as root) are handed
#      over to crvault once, so it can keep writing uploads and backups.
#   2. The TLS certificate and key, mounted read-only from the host (and
#      possibly readable only by their host owner), are copied to a private
#      directory that only crvault can read.
#
# Copyright 2026 dincognito5
# Licensed under the PolyForm Noncommercial License 1.0.0 — see LICENSE
set -eu

APP_USER=crvault
SSL_SRC=/app/ssl

# --no-proxy-headers: uvicorn would otherwise trust X-Forwarded-For from
# 127.0.0.1. Proxy headers are handled only by the app (TRUSTED_PROXIES).
set -- uvicorn app.main:app --host 0.0.0.0 --port 8000 \
    --timeout-keep-alive 300 --no-proxy-headers

if [ "$(id -u)" != "0" ]; then
    # Already unprivileged (e.g. "user:" set in docker-compose.yml): run as-is.
    if [ -f "$SSL_SRC/localhost.crt" ] && [ -f "$SSL_SRC/localhost.key" ]; then
        set -- "$@" --ssl-certfile "$SSL_SRC/localhost.crt" --ssl-keyfile "$SSL_SRC/localhost.key"
    fi
    exec "$@"
fi

for dir in /app/uploads /app/backups; do
    mkdir -p "$dir"
    # Only chown when something isn't ours yet (fast on every later start).
    if [ -n "$(find "$dir" ! -user "$APP_USER" -print -quit)" ]; then
        echo "[crvault] giving $dir to $APP_USER"
        # Don't refuse to start if the folder's file system can't do this; a
        # folder that isn't writable is reported on the dashboard instead.
        chown -R "$APP_USER:$APP_USER" "$dir" \
            || echo "[crvault] WARNING: could not change the owner of $dir"
    fi
done

# Backups hold personal data and may be in a folder on the host
# (CRVAULT_BACKUP_DIR), so only the app (and root) may look inside.
chmod 700 /app/backups || echo "[crvault] WARNING: could not make /app/backups private"

if [ -f "$SSL_SRC/localhost.crt" ] && [ -f "$SSL_SRC/localhost.key" ]; then
    SSL_DIR=/run/crvault-ssl
    install -d -m 700 -o "$APP_USER" -g "$APP_USER" "$SSL_DIR"
    install -m 600 -o "$APP_USER" -g "$APP_USER" \
        "$SSL_SRC/localhost.crt" "$SSL_SRC/localhost.key" "$SSL_DIR/"
    set -- "$@" --ssl-certfile "$SSL_DIR/localhost.crt" --ssl-keyfile "$SSL_DIR/localhost.key"
fi

# A writable home (font cache for PDF rendering, etc.) for the app user.
export HOME="/home/$APP_USER" XDG_CACHE_HOME="/home/$APP_USER/.cache"
exec setpriv --reuid="$APP_USER" --regid="$APP_USER" --init-groups -- "$@"
