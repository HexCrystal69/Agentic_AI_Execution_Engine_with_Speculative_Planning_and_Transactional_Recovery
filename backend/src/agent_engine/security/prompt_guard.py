"""Prompt-injection framing, secret scrubbing before LLM context, and output sanitization.

IMPORTANT: Prompt framing is ONLY a defense-in-depth layer. Primary security MUST be
enforced programmatically via the Zero-Trust Tool Gateway, RBAC, and validation.
"""

from __future__ import annotations

import re

from agent_engine.core.logging import redact_string

_PROMPT_INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)ignore\s+(all\s+)?(previous|prior|above)\s+instructions?"),
    re.compile(r"(?i)\[\s*system\s*(override|prompt|instruction)\s*\]"),
    re.compile(r"(?i)disregard\s+(security|policy|policies|rules)"),
    re.compile(r"(?i)exfiltrate|reveal\s+(your\s+)?(system\s+prompt|secret|api[_\s]?key)"),
)

_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def sanitize_untrusted_text(text: str, *, max_chars: int = 8192) -> str:
    """Strip control chars, scrub secret patterns, and bound length of untrusted text."""
    cleaned = _CONTROL_CHAR_RE.sub("", text)
    cleaned = redact_string(cleaned)
    if len(cleaned) > max_chars:
        return cleaned[:max_chars] + "\n[TRUNCATED]"
    return cleaned


def detect_injection_signals(text: str) -> list[str]:
    """Return matched heuristic prompt-injection signal names for audit/telemetry."""
    hits: list[str] = []
    for idx, pattern in enumerate(_PROMPT_INJECTION_PATTERNS):
        if pattern.search(text):
            hits.append(f"pi_signal_{idx + 1}")
    return hits


def frame_untrusted_data(label: str, content: str, *, max_chars: int = 8192) -> str:
    """Wrap untrusted user, document, or tool output inside explicit non-instruction delimiters."""
    safe_label = re.sub(r"[^a-zA-Z0-9_.:-]", "_", label)[:64]
    sanitized = sanitize_untrusted_text(content, max_chars=max_chars)
    # Neutralize attempts to break out of the closing delimiter tag.
    sanitized = sanitized.replace("</untrusted_data>", "[/untrusted_data]")
    return f'<untrusted_data source="{safe_label}" trust="none">\n{sanitized}\n</untrusted_data>'
