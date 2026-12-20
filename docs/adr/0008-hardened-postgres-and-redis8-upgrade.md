# ADR-0008: Hardened PostgreSQL 16 (`su-exec`) and Redis 8 Upgrade

- **Status:** Accepted (verified 2026-12-20)
- **Context:** Official `postgres:16-alpine@sha256:e7642ac3...` reported `4 CRITICAL / 33 HIGH` CVEs strictly inside `/usr/local/bin/gosu` (Go `stdlib 1.24.6`). In that image, `/usr/local/bin/su-exec` was a symlink to `gosu`, and removing `gosu` in a single Dockerfile layer still left it in the parent layer. Official `redis:7-alpine@sha256:7f7d30b7...` reported `1 CRITICAL / 11 HIGH` CVEs across Alpine 3.22 `zlib`, `openssl`, and `busybox`.

## Decisions
1. **PostgreSQL (`infra/postgres/Dockerfile` → `agent-engine-postgres:16-hardened`):**
   - Remove `/usr/local/bin/gosu` and the `/usr/local/bin/su-exec` symlink.
   - Install Alpine's native C `su-exec (0.3-r0)` and rewrite `docker-entrypoint.sh` to invoke `exec /sbin/su-exec postgres`.
   - Flatten into `FROM scratch` preserving `ENV`, `VOLUME`, `EXPOSE 5432`, `STOPSIGNAL SIGINT`, `ENTRYPOINT`, `CMD`, and **all `/lib/apk/db/installed` metadata (2,988 lines)** so vulnerability scanners retain full package visibility.
2. **Redis (`infra/redis/Dockerfile` → `agent-engine-redis:8-hardened`):**
   - Upgrade from `redis:7-alpine` to digest-pinned `redis:8-alpine@sha256:7c001f908c1ff6b7cb87fabf75dce17abea4de0f4a4a1e26d94a43a7c2a4ddb2` (`Redis 8.12.2`, Alpine `3.23.8`).
   - Run `apk upgrade --no-cache busybox busybox-binsh ssl_client` (`1.37.0-r30` → `1.37.0-r34`).

## Verification & Compatibility
- Docker Scout (`--only-severity critical,high`):
  - `agent-engine-postgres:16-hardened`: `0C / 0H / 0M / 0L` (`63` pkgs, `118 MB`).
  - `agent-engine-redis:8-hardened`: `0C / 0H / 0M / 0L` (`31` pkgs, `46 MB`).
- PostgreSQL `PID 1` runs as `postgres:postgres`, `PGDATA` is `0700 postgres:postgres`, `gosu` absent, `psql` healthy, existing volume preserved.
- Redis 8 rejects unauthenticated `PING` (`NOAUTH`), authenticates `PONG`, `/lib/apk/db/installed` intact (`2,066` lines), and **Celery worker `inspect ping` returns `OK pong`**.
- **Licensing note:** Redis `8.0+` is tri-licensed under **RSALv2 / SSPLv1 / AGPLv3**. Acceptable for local academic research and internal deployment; review AGPLv3/SSPLv1 obligations (or evaluate Valkey) before commercial SaaS redistribution.
- **Residual note:** `redis:8-alpine` default shell runs as `uid=0` inside the container, mitigated by `cap_drop: [ALL]`, `no-new-privileges:true`, `read_only: true`, and unexposed port `6379`.
