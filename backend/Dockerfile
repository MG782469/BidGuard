FROM python:3.12-slim

# Tesseract for scanned pages; nothing else is installed system-wide.
RUN apt-get update \
    && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY alembic.ini .
COPY alembic ./alembic
COPY app ./app

# Run as an unprivileged user; /data holds generated dev keys and local object storage.
RUN useradd --create-home --uid 10001 bidguard && mkdir -p /data && chown bidguard /data
USER bidguard
ENV BIDGUARD_DATA_DIR=/data PYTHONUNBUFFERED=1

EXPOSE 8080
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080", "--proxy-headers", "--forwarded-allow-ips", "*"]
