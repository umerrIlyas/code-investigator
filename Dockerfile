# Single-image deploy. Stage 1 builds the React frontend into static files;
# stage 2 is the Python runtime that serves both the API and those static
# files. Run anywhere that runs a Docker image (Railway, Fly, Cloud Run, …).
#
# Runtime needs `git` available because the investigator clones the target
# repo at session-create time.

# ---------- stage 1: build the frontend ----------
FROM node:20-alpine AS frontend-builder
WORKDIR /build

# Cache deps separately from source so an unrelated frontend code change
# doesn't bust the install layer.
COPY frontend/package.json frontend/package-lock.json* ./
RUN npm ci --no-audit --no-fund

COPY frontend/ ./
RUN npm run build

# ---------- stage 2: python runtime ----------
FROM python:3.12-slim AS runtime

# git: for cloning target repos; ca-certificates: HTTPS to github.com.
RUN apt-get update \
    && apt-get install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/*

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Copy source first because hatchling needs the package files present to
# build the wheel. Acceptable cache trade-off — the deps list is small and
# pip is fast on slim.
COPY backend/pyproject.toml ./
COPY backend/app ./app
RUN pip install .

COPY --from=frontend-builder /build/dist ./static

# Railway / Fly / Render etc. provide a PORT env var. Default to 8000 locally.
ENV PORT=8000
EXPOSE 8000

# `sh -c` so $PORT is expanded at runtime, not build time.
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT}"]
