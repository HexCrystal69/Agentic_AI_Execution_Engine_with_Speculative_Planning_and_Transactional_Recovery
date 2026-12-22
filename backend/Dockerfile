# Hardened non-root multi-stage Dockerfile on zero-CVE python:3.12-alpine (ADR-0001).
# Eliminates upstream Debian Trixie Perl CVEs (CVE-2026-151128/151129/148636) and
# build-time setuptools CVE-2025-47273.

FROM python:3.12-alpine@sha256:3ed2b2d6f92e4b4fce1ae0ea0e6759f05799626387ec288962e947565ab7d3dc AS builder

WORKDIR /build
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

COPY pyproject.toml README.md ./
COPY requirements/runtime.lock.txt ./requirements/runtime.lock.txt
COPY backend/src ./backend/src

RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install --upgrade pip \
    && /opt/venv/bin/pip install --no-cache-dir -r requirements/runtime.lock.txt \
    && /opt/venv/bin/pip install --no-cache-dir --no-deps . \
    && /opt/venv/bin/pip uninstall -y setuptools wheel pip

FROM python:3.12-alpine@sha256:3ed2b2d6f92e4b4fce1ae0ea0e6759f05799626387ec288962e947565ab7d3dc AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH"

# Patch OS packages (CVE-2026-124747/119586), remove base pip, and create unprivileged user.
RUN apk upgrade --no-cache \
    && /usr/local/bin/python -m pip uninstall -y setuptools wheel pip \
    && addgroup -S -g 10001 appgroup \
    && adduser -S -u 10001 -G appgroup -h /nonexistent -s /sbin/nologin appuser

COPY --from=builder /opt/venv /opt/venv

WORKDIR /app
COPY backend/src ./backend/src

USER 10001:10001
EXPOSE 8000

CMD ["uvicorn", "agent_engine.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
