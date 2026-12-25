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
        libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 upd \
    && useradd --uid 10001 --gid 10001 --no-log-init --shell /usr/sbin/nologin upd \
    && install -d -m 0700 -o upd -g upd /data

COPY requirements.txt ./
RUN --mount=type=cache,id=upd-pip,target=/root/.cache/pip python -m pip install -r requirements.txt
# RapidOCR declares the GUI OpenCV wheel. The headless wheel above provides cv2.
RUN --mount=type=cache,id=upd-pip,target=/root/.cache/pip python -m pip install --no-deps rapidocr-onnxruntime==1.4.4
ADD --chmod=0644 --checksum=sha256:1efb65bdc460af1c0e8733d005b20952b17ca5aac10ddb56c968333791c5eaa3 https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/onnx/PP-OCRv4/rec/cyrillic_PP-OCRv3_rec_mobile.onnx /app/models/cyrillic_PP-OCRv3_rec.onnx
ADD --chmod=0644 --checksum=sha256:369a82c6c8c479784a5d726448b83b1eafb5fef0a4129a5eaa3929625ddcd132 https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/paddle/PP-OCRv4/rec/cyrillic_PP-OCRv3_rec_mobile/cyrillic_dict.txt /app/models/cyrillic_dict.txt
ADD --chmod=0644 --checksum=sha256:e8770c967605983d1570cdf5352041dfb68fa0c21664f49f47b155abd3e0e318 https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/onnx/PP-OCRv4/rec/en_PP-OCRv4_rec_mobile.onnx /app/models/en_PP-OCRv4_rec.onnx

COPY backend/*.py ./backend/
COPY docs/result.schema.json ./docs/
COPY --from=frontend-build /app/frontend/dist ./frontend/dist

USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=3s --start-period=10s --retries=3 \
    CMD ["python", "-c", "from urllib.request import urlopen; urlopen('http://127.0.0.1:8000/healthz', timeout=2).close()"]
CMD ["python", "-m", "backend.web_server", "--host", "0.0.0.0", "--data-dir", "/data"]
