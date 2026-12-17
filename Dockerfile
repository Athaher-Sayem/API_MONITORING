# syntax=docker/dockerfile:1.7
FROM node:22-alpine AS frontend-build
WORKDIR /build
COPY frontend/package.json frontend/package-lock.json ./frontend/
RUN cd frontend && npm ci --no-audit --no-fund
COPY frontend ./frontend
RUN mkdir -p apimon/web && cd frontend && npm run build

FROM python:3.12-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    APIMON_DATA_DIR=/data \
    APIMON_HOST=0.0.0.0 \
    APIMON_PORT=8000 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
WORKDIR /app
RUN groupadd --system apimon && useradd --system --gid apimon --create-home --home-dir /home/apimon apimon \
    && mkdir -p /data && chown -R apimon:apimon /data
COPY pyproject.toml README.md LICENSE ./
# Install Playwright and Chromium before app sources so code-only rebuilds reuse this layer.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libatomic1 \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir "playwright>=1.48" \
    && playwright install --with-deps chromium \
    && rm -rf /var/lib/apt/lists/* /root/.cache \
    && chmod -R a+rX /ms-playwright
COPY apimon ./apimon
COPY --from=frontend-build /build/apimon/web ./apimon/web
RUN pip install --no-cache-dir ".[postgres,webscan]" \
    && rm -rf /root/.cache
USER apimon
VOLUME ["/data"]
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=3).status == 200 else 1)"
CMD ["apimon", "start", "--host", "0.0.0.0", "--port", "8000", "--no-browser"]
