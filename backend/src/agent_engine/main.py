"""FastAPI application factory with pure-ASGI zero-trust middleware and safe error handling."""

from __future__ import annotations

import logging
import re
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from agent_engine import __version__
from agent_engine.api.health import router as health_router
from agent_engine.api.v1.approvals import router as approvals_router
from agent_engine.api.v1.auth import router as auth_router
from agent_engine.api.v1.dashboard import router as dashboard_router
from agent_engine.api.v1.executions import router as executions_router
from agent_engine.api.v1.routes import router as v1_router
from agent_engine.api.v1.tools import router as tools_router
from agent_engine.api.v1.workflows import router as workflows_router
from agent_engine.core.config import Settings, get_settings
from agent_engine.core.errors import EngineError, ErrorEnvelope
from agent_engine.core.logging import configure_logging, correlation_id_ctx
from agent_engine.state.database import build_async_engine, build_session_factory
from agent_engine.tools.builtin_tools import register_builtin_tools
from agent_engine.tools.registry import ZeroTrustToolRegistry

logger = logging.getLogger(__name__)

_SAFE_CORRELATION_ID_RE = re.compile(r"^[A-Za-z0-9_.\-]{1,64}$")

_BASE_SECURITY_HEADERS: tuple[tuple[bytes, bytes], ...] = (
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
    (b"permissions-policy", b"camera=(), microphone=(), geolocation=(), payment=()"),
    (b"content-security-policy", b"default-src 'none'; frame-ancestors 'none'; base-uri 'none'"),
    (b"cross-origin-resource-policy", b"same-origin"),
    (b"cache-control", b"no-store"),
)

_HSTS_HEADER: tuple[bytes, bytes] = (
    b"strict-transport-security",
    b"max-age=31536000; includeSubDomains",
)


def _sanitize_correlation_id(raw: str | None) -> str:
    """Accept only strictly bounded alphanumeric/safe correlation IDs; otherwise mint UUID4."""
    if raw and _SAFE_CORRELATION_ID_RE.fullmatch(raw):
        return raw
    return str(uuid.uuid4())


class _BodyTooLargeError(Exception):
    """Internal control-flow signal raised when streamed bytes exceed configured cap."""


class ZeroTrustRequestGuardMiddleware:
    """Pure-ASGI middleware enforcing correlation IDs, streaming body caps, and security headers.

    Unlike Content-Length-only checks, this also caps chunked and headerless request bodies
    and attaches security headers to every HTTP response (including errors and preflight).
    """

    def __init__(self, app: ASGIApp, *, max_body_bytes: int, enable_hsts: bool) -> None:
        self.app = app
        self.max_body_bytes = max_body_bytes
        self.security_headers = (
            (*_BASE_SECURITY_HEADERS, _HSTS_HEADER) if enable_hsts else _BASE_SECURITY_HEADERS
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = dict(scope.get("headers", ()))
        raw_cid = headers.get(b"x-correlation-id")
        cid = _sanitize_correlation_id(raw_cid.decode("latin-1") if raw_cid else None)
        token = correlation_id_ctx.set(cid)

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                resp_headers: list[tuple[bytes, bytes]] = list(message.get("headers", ()))
                existing = {k.lower() for k, _ in resp_headers}
                resp_headers.append((b"x-correlation-id", cid.encode("ascii")))
                for name, value in self.security_headers:
                    if name not in existing:
                        resp_headers.append((name, value))
                message["headers"] = resp_headers
            await send(message)

        try:
            # Validate Content-Length header when present (reject non-integer and negative values).
            raw_cl = headers.get(b"content-length")
            if raw_cl is not None:
                try:
                    content_length = int(raw_cl.decode("ascii"))
                except (UnicodeDecodeError, ValueError):
                    await _send_error(
                        send_with_headers,
                        status_code=400,
                        code="INVALID_CONTENT_LENGTH",
                        message="Invalid Content-Length header.",
                        cid=cid,
                    )
                    return

                if content_length < 0:
                    await _send_error(
                        send_with_headers,
                        status_code=400,
                        code="INVALID_CONTENT_LENGTH",
                        message="Content-Length header cannot be negative.",
                        cid=cid,
                    )
                    return

                if content_length > self.max_body_bytes:
                    await _send_error(
                        send_with_headers,
                        status_code=413,
                        code="PAYLOAD_TOO_LARGE",
                        message="Request body exceeds configured maximum size.",
                        cid=cid,
                    )
                    return

            # Stream-count actual received bytes to block chunked/missing Content-Length bypasses.
            received_bytes = 0
            body_too_large = False
            sent_413 = False
            response_started = False

            async def guarded_send(message: Message) -> None:
                nonlocal response_started, sent_413
                if body_too_large:
                    if not sent_413 and not response_started:
                        sent_413 = True
                        response_started = True
                        await _send_error(
                            send_with_headers,
                            status_code=413,
                            code="PAYLOAD_TOO_LARGE",
                            message="Request body exceeds configured maximum size.",
                            cid=cid,
                        )
                    return
                if message["type"] == "http.response.start":
                    response_started = True
                await send_with_headers(message)

            async def limited_receive() -> Message:
                nonlocal received_bytes, body_too_large
                message = await receive()
                if message["type"] == "http.request":
                    body = message.get("body", b"")
                    received_bytes += len(body)
                    if received_bytes > self.max_body_bytes:
                        body_too_large = True
                        raise _BodyTooLargeError()
                return message

            try:
                await self.app(scope, limited_receive, guarded_send)
            except _BodyTooLargeError:
                body_too_large = True
            if body_too_large and not sent_413 and not response_started:
                await _send_error(
                    send_with_headers,
                    status_code=413,
                    code="PAYLOAD_TOO_LARGE",
                    message="Request body exceeds configured maximum size.",
                    cid=cid,
                )
        finally:
            correlation_id_ctx.reset(token)


async def _send_error(
    send: Send,
    *,
    status_code: int,
    code: str,
    message: str,
    cid: str,
) -> None:
    envelope = ErrorEnvelope(code=code, message=message, correlation_id=cid)
    response = JSONResponse(status_code=status_code, content=envelope.model_dump())
    empty_scope: Scope = {"type": "http", "headers": []}

    async def _noop_receive() -> Message:
        return {"type": "http.request", "body": b"", "more_body": False}

    await response(empty_scope, _noop_receive, send)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build and configure a FastAPI application instance."""
    cfg = settings or get_settings()
    configure_logging(cfg.log_level)

    docs_url = "/docs" if cfg.app_env != "prod" else None
    redoc_url = "/redoc" if cfg.app_env != "prod" else None
    openapi_url = "/openapi.json" if cfg.app_env != "prod" else None

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        engine = None
        redis_client = None
        if cfg.database_url:
            engine = build_async_engine(cfg.database_url)
            application.state.db_engine = engine
            application.state.session_factory = build_session_factory(engine)
        if cfg.redis_url:
            try:
                import redis.asyncio as aioredis

                redis_client = aioredis.from_url(
                    cfg.redis_url,
                    socket_connect_timeout=cfg.readiness_check_timeout_seconds,
                    socket_timeout=cfg.readiness_check_timeout_seconds,
                )
                application.state.redis_client = redis_client
            except Exception:
                logger.warning("Redis async client initialization failed")
        try:
            yield
        finally:
            if redis_client is not None:
                await redis_client.aclose()
            if engine is not None:
                await engine.dispose()

    app = FastAPI(
        title=cfg.app_name,
        version=__version__,
        debug=cfg.debug,
        docs_url=docs_url,
        redoc_url=redoc_url,
        openapi_url=openapi_url,
        lifespan=lifespan,
    )
    app.state.settings = cfg
    app.state.db_engine = None
    app.state.session_factory = None
    app.state.redis_client = None
    app.state.llm_provider = None
    if cfg.llm_provider == "ollama":
        try:
            from agent_engine.llm.ollama import OllamaProvider

            app.state.llm_provider = OllamaProvider(
                base_url=cfg.ollama_base_url,
                model=cfg.ollama_default_model,
            )
        except Exception:
            logger.warning("Ollama provider initialization failed; planning endpoints fail closed")
    registry = ZeroTrustToolRegistry()
    register_builtin_tools(registry)
    app.state.tool_registry = registry

    # Explicit CORS allowlist only; credentials disabled until cookie auth is configured in Phase 2.
    if cfg.cors_origins_list:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=cfg.cors_origins_list,
            allow_credentials=False,
            allow_methods=["GET", "POST", "OPTIONS"],
            allow_headers=["Content-Type", "Authorization", "X-Correlation-ID", "Idempotency-Key"],
        )

    # Outer pure-ASGI guard ensures headers & body caps apply even to CORS and error responses.
    app.add_middleware(
        ZeroTrustRequestGuardMiddleware,
        max_body_bytes=cfg.max_request_body_bytes,
        enable_hsts=(cfg.app_env == "prod"),
    )

    @app.exception_handler(EngineError)
    async def engine_error_handler(_request: Request, exc: EngineError) -> JSONResponse:
        cid = correlation_id_ctx.get()
        envelope = ErrorEnvelope(
            code=exc.code,
            message=exc.message,
            correlation_id=cid,
            details=exc.details,
        )
        return JSONResponse(status_code=exc.status_code, content=envelope.model_dump())

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(
        _request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        cid = correlation_id_ctx.get()
        safe_details: list[dict[str, Any]] = [
            {
                "loc": [str(part) for part in err.get("loc", ())],
                "msg": str(err.get("msg", "Invalid input")),
                "type": str(err.get("type", "value_error")),
            }
            for err in exc.errors()
        ]
        envelope = ErrorEnvelope(
            code="REQUEST_VALIDATION_ERROR",
            message="Request payload failed schema validation.",
            correlation_id=cid,
            details=safe_details,
        )
        return JSONResponse(status_code=422, content=envelope.model_dump())

    @app.exception_handler(Exception)
    async def unhandled_error_handler(_request: Request, exc: Exception) -> JSONResponse:
        cid = correlation_id_ctx.get()
        logger.exception("Unhandled server exception", extra={"error_type": type(exc).__name__})
        envelope = ErrorEnvelope(
            code="INTERNAL_SERVER_ERROR",
            message="An internal error occurred." if not cfg.debug else str(exc)[:256],
            correlation_id=cid,
        )
        return JSONResponse(status_code=500, content=envelope.model_dump())

    app.include_router(health_router)
    app.include_router(v1_router)
    app.include_router(auth_router)
    app.include_router(workflows_router)
    app.include_router(executions_router)
    app.include_router(approvals_router)
    app.include_router(tools_router)
    app.include_router(dashboard_router)
    return app
