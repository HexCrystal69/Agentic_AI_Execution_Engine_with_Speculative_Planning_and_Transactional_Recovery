# Hardened non-root multi-stage Dockerfile for the FastAPI backend (Python 3.12)
# Pin base image digest before production release (Phase 6).

FROM python:3.12-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14 AS builder

WORKDIR /build
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

COPY pyproject.toml README.md ./
COPY requirements/runtime.lock.txt ./requirements/runtime.lock.txt
COPY backend/src ./backend/src

# Remediate CVE-2025-47273 by removing build-time setuptools/wheel from the runtime venv.
RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install --upgrade pip \
    && /opt/venv/bin/pip install --no-cache-dir -r requirements/runtime.lock.txt \
    && /opt/venv/bin/pip install --no-cache-dir --no-deps . \
    && /opt/venv/bin/pip uninstall -y setuptools wheel pip

FROM python:3.12-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14 AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH"

# Remediate CVE-2025-47273 (setuptools 70.3.0 bundled in base image) by removing it from runtime.
RUN /usr/local/bin/python -m pip uninstall -y setuptools wheel pip \
    && groupadd --system --gid 10001 appgroup \
    && useradd --system --uid 10001 --gid appgroup --home /nonexistent --shell /usr/sbin/nologin appuser

COPY --from=builder /opt/venv /opt/venv

WORKDIR /app
COPY backend/src ./backend/src

USER 10001:10001
EXPOSE 8000

CMD ["uvicorn", "agent_engine.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
