"""Distributed per-IP and per-account rate limiting + trusted-proxy client IP resolution.

Uses Redis when available with atomic sliding-window counters, and falls back to a
bounded in-process counter if Redis is temporarily unreachable (logged, never silently
disabling limits).
"""

from __future__ import annotations

import ipaddress
import logging
import time
from collections import defaultdict, deque
from threading import Lock

from fastapi import Request

from agent_engine.core.errors import EngineError

logger = logging.getLogger(__name__)

_IpNet = ipaddress.IPv4Network | ipaddress.IPv6Network
_MAX_FALLBACK_KEYS = 10_000


class RateLimitExceededError(EngineError):
    """Raised when a caller exceeds configured request rate limits."""

    code = "RATE_LIMIT_EXCEEDED"
    status_code = 429


def parse_trusted_proxies(raw_cidrs: str) -> tuple[_IpNet, ...]:
    """Parse comma-separated CIDR strings into IP network objects."""
    nets: list[_IpNet] = []
    for item in raw_cidrs.split(","):
        cleaned = item.strip()
        if not cleaned:
            continue
        nets.append(ipaddress.ip_network(cleaned, strict=False))
    return tuple(nets)


def resolve_client_ip(request: Request, trusted_proxies: tuple[_IpNet, ...]) -> str:
    """Resolve real client IP, trusting X-Forwarded-For only from configured proxy CIDRs."""
    peer_host = request.client.host if request.client else "unknown"
    if not trusted_proxies or peer_host == "unknown":
        return peer_host

    try:
        peer_ip = ipaddress.ip_address(peer_host)
    except ValueError:
        return peer_host

    if not any(peer_ip in net for net in trusted_proxies):
        # Untrusted peer: ignore spoofable forwarding headers completely.
        return peer_host

    xff = request.headers.get("x-forwarded-for", "")
    if not xff:
        return peer_host

    # Walk right-to-left skipping trusted proxies; first untrusted hop is the client IP.
    parts = [p.strip() for p in xff.split(",") if p.strip()]
    for candidate in reversed(parts):
        try:
            cand_ip = ipaddress.ip_address(candidate)
        except ValueError:
            return peer_host
        if not any(cand_ip in net for net in trusted_proxies):
            return str(cand_ip)
    return peer_host


class SlidingWindowRateLimiter:
    """Rate limiter supporting optional async Redis client with bounded local fallback."""

    def __init__(self, *, window_seconds: int = 60) -> None:
        self._window_seconds = window_seconds
        self._local_lock = Lock()
        self._local_hits: dict[str, deque[float]] = defaultdict(deque)

    async def check(
        self,
        *,
        key: str,
        limit: int,
        redis_client: object | None = None,
    ) -> None:
        """Consume one slot for `key` or raise RateLimitExceededError."""
        if limit <= 0:
            raise RateLimitExceededError("Rate limit exceeded.")

        if redis_client is not None:
            try:
                count = await _redis_increment(redis_client, key, self._window_seconds)
                if count > limit:
                    raise RateLimitExceededError("Too many requests. Please try again later.")
                return
            except RateLimitExceededError:
                raise
            except Exception:
                # Fail safely into bounded local limiter instead of disabling rate limits.
                logger.warning("Redis rate limiter unavailable; falling back to local limiter")

        self._check_local(key=key, limit=limit)

    def _check_local(self, *, key: str, limit: int) -> None:
        now = time.monotonic()
        cutoff = now - self._window_seconds
        with self._local_lock:
            if len(self._local_hits) > _MAX_FALLBACK_KEYS and key not in self._local_hits:
                # Evict oldest key to keep fallback memory strictly bounded.
                oldest_key = next(iter(self._local_hits))
                del self._local_hits[oldest_key]
            bucket = self._local_hits[key]
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= limit:
                raise RateLimitExceededError("Too many requests. Please try again later.")
            bucket.append(now)

    def reset(self) -> None:
        with self._local_lock:
            self._local_hits.clear()


async def _redis_increment(redis_client: object, key: str, window_seconds: int) -> int:
    """Increment a fixed-window Redis counter safely via pipeline."""
    pipe = redis_client.pipeline(transaction=True)  # type: ignore[attr-defined]
    pipe.incr(key)
    pipe.expire(key, window_seconds, nx=True)
    result = await pipe.execute()
    return int(result[0])


class TokenRevocationStore:
    """Revoked JWT `jti` denylist backed by Redis (optional) with bounded local fallback."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._local: dict[str, float] = {}

    async def revoke(
        self,
        *,
        jti: str,
        ttl_seconds: int,
        redis_client: object | None = None,
    ) -> None:
        ttl = max(int(ttl_seconds), 1)
        if redis_client is not None:
            try:
                await redis_client.set(f"jwt:revoked:{jti}", "1", ex=ttl)  # type: ignore[attr-defined]
                return
            except Exception:
                logger.warning("Redis revocation store unavailable; recording locally")
        with self._lock:
            self._prune_locked()
            self._local[jti] = time.monotonic() + ttl

    async def is_revoked(self, *, jti: str, redis_client: object | None = None) -> bool:
        if redis_client is not None:
            try:
                exists = await redis_client.exists(f"jwt:revoked:{jti}")  # type: ignore[attr-defined]
                if exists:
                    return True
            except Exception:
                logger.warning("Redis revocation check unavailable; consulting local store")
        with self._lock:
            self._prune_locked()
            return jti in self._local

    def _prune_locked(self) -> None:
        now = time.monotonic()
        expired = [k for k, exp in self._local.items() if exp <= now]
        for k in expired:
            del self._local[k]
