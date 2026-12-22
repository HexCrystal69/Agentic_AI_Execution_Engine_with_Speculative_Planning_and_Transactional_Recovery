# Hardened PostgreSQL 16 Alpine image (flattened multi-stage build).
# Replaces bundled Go-based gosu (4 CRITICAL / 33 HIGH Go stdlib 1.24.6 CVEs) and its
# symlink with Alpine's native C su-exec package, then flattens into scratch so gosu
# is absent from every image layer.
FROM postgres:16-alpine@sha256:e7642ac3e515e24afb33f63eb6a21f3326e4c0ae6110129f5ef206ee48502c93 AS base

RUN set -eux; \
    apk upgrade --no-cache; \
    rm -f /usr/local/bin/gosu /usr/local/bin/su-exec; \
    apk add --no-cache su-exec; \
    test -x /sbin/su-exec; \
    sed -i 's/exec gosu postgres/exec \/sbin\/su-exec postgres/g' /usr/local/bin/docker-entrypoint.sh; \
    ! grep -q 'gosu' /usr/local/bin/docker-entrypoint.sh

FROM scratch
COPY --from=base / /
ENV PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
    LANG=en_US.utf8 \
    PG_MAJOR=16 \
    PG_VERSION=16.16 \
    PGDATA=/var/lib/postgresql/data
WORKDIR /
STOPSIGNAL SIGINT
EXPOSE 5432
VOLUME ["/var/lib/postgresql/data"]
ENTRYPOINT ["docker-entrypoint.sh"]
CMD ["postgres"]
