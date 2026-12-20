# Hardened Redis 8 Alpine image.
# Remediates upstream Alpine 3.23 busybox CVEs and pins the upstream digest.
FROM redis:8-alpine@sha256:7c001f908c1ff6b7cb87fabf75dce17abea4de0f4a4a1e26d94a43a7c2a4ddb2

RUN apk upgrade --no-cache busybox busybox-binsh ssl_client || apk upgrade --no-cache
