"""Structured JSON logging with correlation ID context and secret redaction."""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Mapping
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any

REDACTED = "[REDACTED]"

correlation_id_ctx: ContextVar[str | None] = ContextVar("correlation_id", default=None)

_SENSITIVE_KEY_TOKENS = (
    "password",
    "passwd",
    "secret",
    "token",
    "api_key",
    "apikey",
    "authorization",
    "cookie",
    "set-cookie",
    "hmac",
    "private_key",
    "credential",
    "dsn",
)

_SECRET_REPLACEMENT_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-+/=]{8,}"), rf"\1{REDACTED}"),
    (re.compile(r"(?i)(basic\s+)[A-Za-z0-9+/=]{8,}"), rf"\1{REDACTED}"),
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{12,}\b"), REDACTED),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9_]{16,}\b"), REDACTED),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"), REDACTED),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), REDACTED),
    (re.compile(r"(?i)(postgres(?:ql)?(?:\+\w+)?://[^:\s]+:)([^@\s]+)(@)"), rf"\1{REDACTED}\3"),
    (re.compile(r"(?i)(redis(?:s)?://:?)(?!@)([^@\s]+)(@)"), rf"\1{REDACTED}\3"),
    (
        re.compile(
            r"(?i)([?&](?:api_?key|access_?token|refresh_?token|token|password|secret)=)([^&\s]+)"
        ),
        rf"\1{REDACTED}",
    ),
    (
        re.compile(
            r'(?i)(\b(?:password|passwd|secret|api_?key|access_?token|token)\b["\']?\s*[:=]\s*["\']?)'
            r'([^"\'\s,;}\]]+)'
        ),
        rf"\1{REDACTED}",
    ),
)

_STANDARD_RECORD_ATTRS = frozenset(
    {
        "args",
        "asctime",
        "created",
        "exc_info",
        "exc_text",
        "filename",
        "funcName",
        "levelname",
        "levelno",
        "lineno",
        "module",
        "msecs",
        "message",
        "msg",
        "name",
        "pathname",
        "process",
        "processName",
        "relativeCreated",
        "stack_info",
        "thread",
        "threadName",
    }
)


def is_sensitive_key(key: str) -> bool:
    """Return True if a mapping key likely contains a secret or credential."""
    lowered = key.lower().replace("-", "_")
    return any(tok in lowered for tok in _SENSITIVE_KEY_TOKENS)


def redact_string(value: str) -> str:
    """Scrub known credential/token formats from free-form text."""
    result = value
    for pattern, replacement in _SECRET_REPLACEMENT_RULES:
        result = pattern.sub(replacement, result)
    return result


def redact_value(value: Any, *, _depth: int = 0, _seen: set[int] | None = None) -> Any:
    """Recursively redact sensitive keys and credential patterns with cycle safety."""
    if _depth > 8:
        return "[TRUNCATED_DEPTH]"
    if isinstance(value, str):
        return redact_string(value)
    if value is None or isinstance(value, (bool, int, float)):
        return value

    seen = _seen if _seen is not None else set()
    obj_id = id(value)
    if isinstance(value, (Mapping, list, tuple, set, frozenset)):
        if obj_id in seen:
            return "[CIRCULAR_REF]"
        seen.add(obj_id)
        try:
            if isinstance(value, Mapping):
                return {
                    str(k): (
                        REDACTED
                        if is_sensitive_key(str(k))
                        else redact_value(v, _depth=_depth + 1, _seen=seen)
                    )
                    for k, v in value.items()
                }
            if isinstance(value, (set, frozenset)):
                return (
                    sorted(redact_value(item, _depth=_depth + 1, _seen=seen) for item in value)
                    if all(isinstance(x, str) for x in value)
                    else [redact_value(item, _depth=_depth + 1, _seen=seen) for item in value]
                )
            return [redact_value(item, _depth=_depth + 1, _seen=seen) for item in value]
        finally:
            seen.discard(obj_id)
    return redact_string(str(value))


class StructuredJsonFormatter(logging.Formatter):
    """Emits single-line JSON logs with secret redaction and correlation IDs."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": redact_string(record.getMessage()),
        }
        cid = correlation_id_ctx.get()
        if cid:
            payload["correlation_id"] = cid

        extras = {
            k: v
            for k, v in record.__dict__.items()
            if k not in _STANDARD_RECORD_ATTRS and not k.startswith("_")
        }
        if extras:
            payload["context"] = redact_value(extras)

        if record.exc_info:
            payload["exception"] = redact_string(self.formatException(record.exc_info))

        return json.dumps(payload, default=str, ensure_ascii=True)


def configure_logging(level: str = "INFO") -> None:
    """Configure root logger with structured JSON output."""
    root = logging.getLogger()
    root.setLevel(level)
    handler = logging.StreamHandler()
    handler.setFormatter(StructuredJsonFormatter())
    root.handlers.clear()
    root.addHandler(handler)
