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

RUN mkdir -p /app/uploads /app/backups app/static/uploads

EXPOSE 8000

# Uses SSL cert if present in ssl/, otherwise plain HTTP.
# --no-proxy-headers: uvicorn would otherwise trust X-Forwarded-For from
# 127.0.0.1 and rewrite the client address before the app sees it. Proxy
# headers are handled only by the app, via TRUSTED_PROXIES (see app/main.py).
CMD ["sh", "-c", \
  "if [ -f /app/ssl/localhost.crt ] && [ -f /app/ssl/localhost.key ]; then \
     uvicorn app.main:app --host 0.0.0.0 --port 8000 \
       --ssl-certfile /app/ssl/localhost.crt \
       --ssl-keyfile  /app/ssl/localhost.key \
       --timeout-keep-alive 300 --no-proxy-headers; \
   else \
     uvicorn app.main:app --host 0.0.0.0 --port 8000 \
       --timeout-keep-alive 300 --no-proxy-headers; \
   fi"]
