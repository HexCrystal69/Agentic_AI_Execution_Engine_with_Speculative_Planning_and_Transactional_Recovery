"""Optional OpenAI-compatible adapter (strictly disabled unless explicitly authorized)."""

from __future__ import annotations

import json
import time
from collections.abc import Mapping
from typing import Any

import httpx

from agent_engine.llm.provider import (
    InferenceResult,
    LLMProvider,
    LLMSchemaError,
    LLMTimeoutError,
    LLMUnavailableError,
    ModelCapabilities,
    TokenUsage,
    estimate_cost_usd,
)


class OpenAICompatibleProvider(LLMProvider):
    """Adapter for explicitly authorized OpenAI-compatible inference servers.

    External providers must NEVER be enabled silently or used as automatic fallback
    for private local workloads.
    """

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        api_key: str,
        explicitly_authorized: bool = False,
        capabilities: ModelCapabilities | None = None,
    ) -> None:
        if not explicitly_authorized:
            raise LLMUnavailableError(
                "External OpenAI-compatible provider requires explicit operator authorization."
            )
        if not base_url.startswith("https://"):
            raise LLMUnavailableError("External provider endpoints must use HTTPS.")
        self._base_url = base_url.rstrip("/")
        self._model = model
        self._api_key = api_key
        self._capabilities = capabilities or ModelCapabilities(
            provider="openai-compatible",
            model=model,
            structured_output=True,
            tool_calling=True,
            is_local=False,
        )

    @property
    def provider_name(self) -> str:
        return "openai-compatible"

    @property
    def model_name(self) -> str:
        return self._model

    @property
    def capabilities(self) -> ModelCapabilities:
        return self._capabilities

    async def check_available(self) -> bool:
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.get(
                    f"{self._base_url}/models",
                    headers={"Authorization": f"Bearer {self._api_key}"},
                )
                return resp.status_code == 200
        except Exception:
            return False

    async def generate_structured(
        self,
        *,
        prompt: str,
        output_schema: Mapping[str, Any],
        system_prompt: str = "",
        seed: int | None = None,
        max_output_tokens: int = 1024,
        timeout_seconds: float = 60.0,
    ) -> InferenceResult:
        messages: list[dict[str, str]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})

        payload: dict[str, Any] = {
            "model": self._model,
            "messages": messages,
            "response_format": {"type": "json_object"},
            "max_tokens": min(max_output_tokens, self._capabilities.max_output_tokens),
            "temperature": 0,
        }
        if seed is not None:
            payload["seed"] = seed
        _ = output_schema

        t0 = time.perf_counter()
        try:
            async with httpx.AsyncClient(timeout=timeout_seconds) as client:
                resp = await client.post(
                    f"{self._base_url}/chat/completions",
                    json=payload,
                    headers={"Authorization": f"Bearer {self._api_key}"},
                )
        except httpx.TimeoutException as exc:
            raise LLMTimeoutError("External provider timed out.") from exc
        except httpx.HTTPError as exc:
            raise LLMUnavailableError(f"External provider error: {type(exc).__name__}") from exc

        if resp.status_code != 200:
            raise LLMUnavailableError(f"External provider returned HTTP {resp.status_code}.")

        data = resp.json()
        content = str(data["choices"][0]["message"]["content"])
        try:
            parsed = json.loads(content)
        except json.JSONDecodeError as exc:
            raise LLMSchemaError("External provider returned invalid JSON.") from exc
        if not isinstance(parsed, dict):
            raise LLMSchemaError("Structured output root must be a JSON object.")

        u = data.get("usage", {})
        pt = int(u.get("prompt_tokens", 0))
        ct = int(u.get("completion_tokens", 0))
        return InferenceResult(
            provider="openai-compatible",
            model=self._model,
            content=content,
            parsed_json=parsed,
            usage=TokenUsage(
                prompt_tokens=pt,
                completion_tokens=ct,
                latency_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                estimated_cost_usd=estimate_cost_usd(self._capabilities, pt, ct),
            ),
        )

    async def generate_with_tools(
        self,
        *,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        seed: int | None = None,
        max_output_tokens: int = 1024,
        timeout_seconds: float = 60.0,
    ) -> InferenceResult:
        raise LLMUnavailableError("External tool calling is disabled in Phase 3 baseline.")
