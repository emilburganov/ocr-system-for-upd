FROM node:22-bookworm-slim AS frontend-build
WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/index.html frontend/tsconfig.json frontend/vite.config.ts ./
COPY frontend/src ./src
RUN npm run build

FROM python:3.12-slim-bookworm AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        poppler-utils tesseract-ocr tesseract-ocr-eng tesseract-ocr-rus \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 upd \
    && useradd --uid 10001 --gid 10001 --no-log-init --shell /usr/sbin/nologin upd \
    && install -d -m 0700 -o upd -g upd /data

COPY requirements.txt ./
RUN python -m pip install --no-cache-dir -r requirements.txt
COPY backend/*.py ./backend/
COPY result.schema.json upd_cli.py ./
COPY --from=frontend-build /app/frontend/dist ./frontend/dist

USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=3s --start-period=10s --retries=3 \
    CMD ["python", "-c", "from urllib.request import urlopen; urlopen('http://127.0.0.1:8000/healthz', timeout=2).close()"]
CMD ["python", "-m", "backend.web_server", "--host", "0.0.0.0", "--data-dir", "/data"]
