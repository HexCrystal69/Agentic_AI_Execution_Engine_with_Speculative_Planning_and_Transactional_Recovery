"""Provider-independent LLM abstraction, circuit breaker, usage tracking, and cost model."""

from __future__ import annotations

import asyncio
import time
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from agent_engine.core.errors import EngineError


class LLMError(EngineError):
    """Base error normalized across all LLM providers."""

    code = "LLM_ERROR"
    status_code = 502


class LLMUnavailableError(LLMError):
    """Raised when a model/provider is unreachable, unhealthy, or circuit-open."""

    code = "LLM_UNAVAILABLE"
    status_code = 503


class LLMTimeoutError(LLMError):
    """Raised when inference exceeds configured timeout."""

    code = "LLM_TIMEOUT"
    status_code = 504


class LLMSchemaError(LLMError):
    """Raised when model output cannot be parsed or fails schema validation."""

    code = "LLM_SCHEMA_ERROR"
    status_code = 422


class CircuitState(str, Enum):
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


@dataclass(frozen=True)
class ModelCapabilities:
    """Verified runtime metadata for a model."""

    provider: str
    model: str
    structured_output: bool = True
    tool_calling: bool = False
    thinking: bool = False
    streaming: bool = True
    context_window: int = 8192
    max_output_tokens: int = 2048
    estimated_vram_gb: float = 0.0
    cost_per_1k_prompt_usd: float = 0.0
    cost_per_1k_completion_usd: float = 0.0
    is_local: bool = True


@dataclass(frozen=True)
class TokenUsage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: float = 0.0
    estimated_cost_usd: float = 0.0

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


@dataclass(frozen=True)
class InferenceResult:
    """Normalized response returned by any LLM provider adapter."""

    provider: str
    model: str
    content: str
    parsed_json: dict[str, Any] | None = None
    tool_calls: tuple[dict[str, Any], ...] = ()
    usage: TokenUsage = field(default_factory=TokenUsage)
    raw_metadata: dict[str, Any] = field(default_factory=dict)


class CircuitBreaker:
    """Simple async-safe circuit breaker guarding unhealthy LLM endpoints."""

    def __init__(self, *, failure_threshold: int = 3, recovery_seconds: float = 30.0) -> None:
        self._failure_threshold = max(1, failure_threshold)
        self._recovery_seconds = max(1.0, recovery_seconds)
        self._failures = 0
        self._opened_at: float | None = None
        self._state = CircuitState.CLOSED

    @property
    def state(self) -> CircuitState:
        if (
            self._state == CircuitState.OPEN
            and self._opened_at is not None
            and (time.monotonic() - self._opened_at) >= self._recovery_seconds
        ):
            return CircuitState.HALF_OPEN
        return self._state

    def allow_request(self) -> bool:
        return self.state in {CircuitState.CLOSED, CircuitState.HALF_OPEN}

    def record_success(self) -> None:
        self._failures = 0
        self._opened_at = None
        self._state = CircuitState.CLOSED

    def record_failure(self) -> None:
        self._failures += 1
        if self._failures >= self._failure_threshold:
            self._opened_at = time.monotonic()
            self._state = CircuitState.OPEN


def estimate_cost_usd(caps: ModelCapabilities, prompt_tokens: int, completion_tokens: int) -> float:
    """Compute estimated inference cost (0.0 for local GPU models)."""
    if caps.is_local:
        return 0.0
    return round(
        (prompt_tokens / 1000.0) * caps.cost_per_1k_prompt_usd
        + (completion_tokens / 1000.0) * caps.cost_per_1k_completion_usd,
        8,
    )


class LLMProvider(ABC):
    """Abstract provider-independent LLM interface (ADR-0007)."""

    @property
    @abstractmethod
    def provider_name(self) -> str: ...

    @property
    @abstractmethod
    def model_name(self) -> str: ...

    @property
    @abstractmethod
    def capabilities(self) -> ModelCapabilities: ...

    @abstractmethod
    async def check_available(self) -> bool: ...

    @abstractmethod
    async def generate_structured(
        self,
        *,
        prompt: str,
        output_schema: Mapping[str, Any],
        system_prompt: str = "",
        seed: int | None = None,
        max_output_tokens: int = 1024,
        timeout_seconds: float = 60.0,
    ) -> InferenceResult: ...

    @abstractmethod
    async def generate_with_tools(
        self,
        *,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        seed: int | None = None,
        max_output_tokens: int = 1024,
        timeout_seconds: float = 60.0,
    ) -> InferenceResult: ...

    async def stream_text(
        self,
        *,
        prompt: str,
        system_prompt: str = "",
        timeout_seconds: float = 60.0,
    ) -> AsyncIterator[str]:
        """Default non-token streaming wrapper emitting the completed response."""
        res = await self.generate_structured(
            prompt=prompt,
            output_schema={"type": "object"},
            system_prompt=system_prompt,
            timeout_seconds=timeout_seconds,
        )
        yield res.content


async def invoke_with_resilience(
    provider: LLMProvider,
    breaker: CircuitBreaker,
    *,
    prompt: str,
    output_schema: Mapping[str, Any],
    system_prompt: str = "",
    seed: int | None = None,
    max_output_tokens: int = 1024,
    timeout_seconds: float = 60.0,
    max_retries: int = 1,
) -> InferenceResult:
    """Invoke structured generation with circuit breaker, bounded retries, and cancellation."""
    if not breaker.allow_request():
        raise LLMUnavailableError(
            f"Circuit open for provider '{provider.provider_name}' model '{provider.model_name}'."
        )

    last_exc: Exception | None = None
    for attempt in range(max_retries + 1):
        try:
            result = await asyncio.wait_for(
                provider.generate_structured(
                    prompt=prompt,
                    output_schema=output_schema,
                    system_prompt=system_prompt,
                    seed=seed,
                    max_output_tokens=max_output_tokens,
                    timeout_seconds=timeout_seconds,
                ),
                timeout=timeout_seconds,
            )
            breaker.record_success()
            return result
        except asyncio.CancelledError:
            raise
        except (asyncio.TimeoutError, LLMTimeoutError) as exc:
            breaker.record_failure()
            last_exc = LLMTimeoutError(
                f"Model '{provider.model_name}' timed out after {timeout_seconds}s."
            )
            if attempt >= max_retries:
                raise last_exc from exc
        except LLMSchemaError:
            raise
        except LLMError as exc:
            breaker.record_failure()
            last_exc = exc
            if attempt >= max_retries:
                raise
        await asyncio.sleep(0.05 * (2**attempt))

    raise LLMUnavailableError(str(last_exc) if last_exc else "Inference failed.")
