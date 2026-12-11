# Single-service image (Render and similar hosts): the API serves the built React app, so there is one URL.
# The multi-container stack for local and production use is docker-compose.yml.

FROM node:22-alpine AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim
RUN apt-get update \
    && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /srv
COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY backend/alembic.ini .
COPY backend/alembic ./alembic
COPY backend/app ./app
COPY --from=web /web/dist ./web

RUN useradd --create-home --uid 10001 bidguard && mkdir -p /data && chown bidguard /data
USER bidguard
ENV BIDGUARD_DATA_DIR=/data BIDGUARD_WEB_DIR=/srv/web PYTHONUNBUFFERED=1
EXPOSE 8080
# Migrate (idempotent), then serve. Hosts set $PORT.
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8080} --proxy-headers --forwarded-allow-ips '*'"]
