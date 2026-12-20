"""Unit and security tests for rate limiting, trusted proxies, JWT revocation, and readiness."""

from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest
from starlette.requests import Request

from agent_engine.core.config import Settings
from agent_engine.main import create_app
from agent_engine.security.rate_limit import (
    RateLimitExceededError,
    SlidingWindowRateLimiter,
    TokenRevocationStore,
    parse_trusted_proxies,
    resolve_client_ip,
)


def _fake_request(peer: str, xff: str | None = None) -> Request:
    headers = [(b"x-forwarded-for", xff.encode())] if xff else []
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/v1/auth/login",
        "headers": headers,
        "client": (peer, 12345),
        "query_string": b"",
        "scheme": "http",
    }
    return Request(scope)


@pytest.mark.unit
@pytest.mark.security
def test_trusted_proxy_ignores_spoofed_xff_from_untrusted_peer() -> None:
    trusted = parse_trusted_proxies("10.0.0.0/8, 127.0.0.1/32")
    untrusted_req = _fake_request("203.0.113.5", "1.2.3.4, 5.6.7.8")
    assert resolve_client_ip(untrusted_req, trusted) == "203.0.113.5"

    # Trusted proxy chain: rightmost untrusted hop wins.
    proxied = _fake_request("10.0.0.1", "9.9.9.9, 198.51.100.42, 10.0.0.2")
    assert resolve_client_ip(proxied, trusted) == "198.51.100.42"

    # Empty trusted list always ignores X-Forwarded-For.
    assert resolve_client_ip(proxied, ()) == "10.0.0.1"


@pytest.mark.unit
@pytest.mark.security
async def test_rate_limiter_local_and_redis_fallback() -> None:
    limiter = SlidingWindowRateLimiter(window_seconds=60)
    await limiter.check(key="k1", limit=2)
    await limiter.check(key="k1", limit=2)
    with pytest.raises(RateLimitExceededError):
        await limiter.check(key="k1", limit=2)

    # Zero limit denies immediately.
    with pytest.raises(RateLimitExceededError):
        await limiter.check(key="k0", limit=0)

    # Broken Redis falls back safely to local limiter instead of disabling limits.
    class BrokenRedis:
        def pipeline(self, transaction: bool = True) -> object:
            raise ConnectionError("redis down")

    limiter.reset()
    await limiter.check(key="kr", limit=1, redis_client=BrokenRedis())
    with pytest.raises(RateLimitExceededError):
        await limiter.check(key="kr", limit=1, redis_client=BrokenRedis())

    # Working Redis pipeline path.
    class FakePipe:
        def __init__(self, store: dict[str, int]) -> None:
            self._store = store
            self._key = ""

        def incr(self, key: str) -> None:
            self._key = key
            self._store[key] = self._store.get(key, 0) + 1

        def expire(self, key: str, ttl: int, nx: bool = True) -> None:
            _ = (key, ttl, nx)

        async def execute(self) -> list[int]:
            return [self._store[self._key]]

    class FakeRedis:
        def __init__(self) -> None:
            self.store: dict[str, int] = {}

        def pipeline(self, transaction: bool = True) -> FakePipe:
            _ = transaction
            return FakePipe(self.store)

    fr = FakeRedis()
    await limiter.check(key="ok", limit=1, redis_client=fr)
    with pytest.raises(RateLimitExceededError):
        await limiter.check(key="ok", limit=1, redis_client=fr)


@pytest.mark.unit
@pytest.mark.security
async def test_token_revocation_store_local_and_redis_paths() -> None:
    store = TokenRevocationStore()
    assert await store.is_revoked(jti="jti-1") is False
    await store.revoke(jti="jti-1", ttl_seconds=60)
    assert await store.is_revoked(jti="jti-1") is True

    class FakeRedis:
        def __init__(self) -> None:
            self.keys: set[str] = set()

        async def set(self, key: str, val: str, ex: int = 1) -> None:
            _ = (val, ex)
            self.keys.add(key)

        async def exists(self, key: str) -> int:
            return 1 if key in self.keys else 0

    fr = FakeRedis()
    await store.revoke(jti="jti-2", ttl_seconds=60, redis_client=fr)
    assert await store.is_revoked(jti="jti-2", redis_client=fr) is True

    class BrokenRedis:
        async def set(self, key: str, val: str, ex: int = 1) -> None:
            raise ConnectionError("down")

        async def exists(self, key: str) -> int:
            raise ConnectionError("down")

    await store.revoke(jti="jti-3", ttl_seconds=60, redis_client=BrokenRedis())
    assert await store.is_revoked(jti="jti-3", redis_client=BrokenRedis()) is True


@pytest.mark.api
async def test_live_readiness_returns_503_on_down_deps_while_liveness_stays_200() -> None:
    app = create_app(settings=Settings(app_env="test"))

    async def _bad_ping() -> bool:
        raise ConnectionError("redis down")

    app.state.redis_client = SimpleNamespace(ping=_bad_ping)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as ac:
        live = await ac.get("/health/live")
        assert live.status_code == 200
        ready = await ac.get("/health/ready")
        assert ready.status_code == 503
        assert ready.json()["status"] == "degraded"
        assert ready.json()["dependencies"]["redis"] == "unavailable"
