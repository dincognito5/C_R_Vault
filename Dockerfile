FROM python:3.12-slim

# PostgreSQL client tools (pg_dump / psql) must be the SAME major version as
# the database server (postgres:16 in docker-compose.yml). Debian's own
# postgresql-client follows the Debian release (17 on trixie), and a newer
# pg_dump writes settings an older server rejects, which breaks restores.
# Keep PG_MAJOR in step with the db image.
ARG PG_MAJOR=16

RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl \
    && install -d /usr/share/postgresql-common/pgdg \
    && curl -fsSL -o /usr/share/postgresql-common/pgdg/apt.postgresql.org.asc \
         https://www.postgresql.org/media/keys/ACCC4CF8.asc \
    && . /etc/os-release \
    && echo "deb [signed-by=/usr/share/postgresql-common/pgdg/apt.postgresql.org.asc] https://apt.postgresql.org/pub/repos/apt ${VERSION_CODENAME}-pgdg main" \
         > /etc/apt/sources.list.d/pgdg.list \
    && apt-get update && apt-get install -y \
    libpango-1.0-0 libpangoft2-1.0-0 libpangocairo-1.0-0 \
    libgdk-pixbuf-xlib-2.0-0 libffi-dev shared-mime-info libharfbuzz-subset0 \
    fonts-liberation fonts-dejavu-core \
    postgresql-client-${PG_MAJOR} \
    && apt-get purge -y --auto-remove curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip \
 && pip install --no-cache-dir -r requirements.txt

COPY . .

# Unprivileged account the app runs as (see docker-entrypoint.sh).
# COPY keeps the build folder's file modes, which may be owner/group-only; the
# code must be readable (not writable) by crvault whatever the host folder's
# permissions are. Nothing secret is in the image (see .dockerignore).
RUN useradd --system --uid 10001 --create-home --home-dir /home/crvault \
            --shell /usr/sbin/nologin crvault \
 && chmod -R a+rX,go-w /app \
 && mkdir -p /app/uploads /app/backups app/static/uploads \
 && chown crvault:crvault /app/uploads /app/backups \
 && chmod 755 /app/docker-entrypoint.sh

EXPOSE 8000

# Starts as root to prepare volumes and the TLS files, then drops to the
# crvault user and runs uvicorn (with HTTPS if ssl/ has a certificate).
ENTRYPOINT ["/app/docker-entrypoint.sh"]
