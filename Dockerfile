# syntax=docker/dockerfile:1

# ---------- 前端构建 ----------
FROM node:24-bookworm-slim AS frontend

WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json ./
# 锁文件同时收录了 linux 与 win32 的原生绑定，容器里直接 npm ci 即可
RUN npm ci
COPY frontend/ ./
RUN npm run build

# ---------- 运行时 ----------
FROM python:3.13-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    AIRSS_DATA_DIR=/data \
    WEB_CONCURRENCY=1

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY airss/ ./airss/
# 前端产物放在包内 static，配置的默认查找会先命中这里
COPY --from=frontend /build/frontend/dist/ ./airss/static/

# 固定 uid/gid，避免宿主卷出现 root 拥有的文件
RUN groupadd --gid 10001 airss \
    && useradd --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin airss \
    && mkdir -p /data \
    && chown -R 10001:10001 /data /app

USER 10001:10001

VOLUME ["/data"]
EXPOSE 8080

# slim 镜像里没有 curl，用 Python 标准库发请求
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=3).status == 200 else 1)"

# 单 worker 写死：多个 worker 会各起一套调度器并争抢同一 SQLite 文件
CMD ["python", "-m", "uvicorn", "airss.main:app", "--host", "0.0.0.0", "--port", "8080", "--workers", "1"]
