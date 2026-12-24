# syntax=docker/dockerfile:1
FROM node:22-bookworm-slim@sha256:c88745c2d38bc82ba20d2bdfdb18423b1d2b8968dbcfc6dbae140044ed14b31e AS frontend-build
WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN --mount=type=cache,id=upd-npm,target=/root/.npm npm ci --prefer-offline
COPY frontend/index.html frontend/tsconfig.json frontend/vite.config.ts ./
COPY frontend/src ./src
RUN npm run build

FROM python:3.12-slim-bookworm@sha256:632b142d1919e68b62ff253ce73cec78dc0ea7ae7809f096f50e36311ac3d0b2 AS runtime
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
RUN --mount=type=cache,id=upd-pip,target=/root/.cache/pip python -m pip install -r requirements.txt
COPY backend/*.py ./backend/
COPY docs/result.schema.json ./docs/
COPY --from=frontend-build /app/frontend/dist ./frontend/dist

USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=3s --start-period=10s --retries=3 \
    CMD ["python", "-c", "from urllib.request import urlopen; urlopen('http://127.0.0.1:8000/healthz', timeout=2).close()"]
CMD ["python", "-m", "backend.web_server", "--host", "0.0.0.0", "--data-dir", "/data"]
