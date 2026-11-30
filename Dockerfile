FROM python:3.12-slim

RUN apt-get update && apt-get install -y \
    libpango-1.0-0 libpangoft2-1.0-0 libpangocairo-1.0-0 \
    libgdk-pixbuf-xlib-2.0-0 libffi-dev shared-mime-info \
    fonts-liberation fonts-dejavu-core \
    postgresql-client \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

RUN mkdir -p /app/uploads app/static/uploads

EXPOSE 8000

# Uses SSL cert if present in ssl/, otherwise plain HTTP
CMD ["sh", "-c", \
  "if [ -f /app/ssl/localhost.crt ] && [ -f /app/ssl/localhost.key ]; then \
     uvicorn app.main:app --host 0.0.0.0 --port 8000 \
       --ssl-certfile /app/ssl/localhost.crt \
       --ssl-keyfile  /app/ssl/localhost.key \
       --timeout-keep-alive 300; \
   else \
     uvicorn app.main:app --host 0.0.0.0 --port 8000 \
       --timeout-keep-alive 300; \
   fi"]
