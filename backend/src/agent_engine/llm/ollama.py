"""Local Ollama HTTP adapter with GPU admission control and capability checks."""

from __future__ import annotations

import json
import time
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlparse

import httpx

from agent_engine.llm.gpu_admission import LOCAL_MODEL_CATALOG, LocalGPUAdmissionController
from agent_engine.llm.provider import (
    InferenceResult,
    LLMProvider,
    LLMSchemaError,
    LLMTimeoutError,
    LLMUnavailableError,
    ModelCapabilities,
    TokenUsage,
)

_ALLOWED_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "host.docker.internal", "ollama"})


class OllamaProvider(LLMProvider):
    """Production async adapter for local Ollama inference (no paid API required)."""

    def __init__(
        self,
        *,
        base_url: str = "http://127.0.0.1:11434",
        model: str = "qwen3:8b",
        admission: LocalGPUAdmissionController | None = None,
        allowed_hosts: frozenset[str] = _ALLOWED_LOCAL_HOSTS,
    ) -> None:
        parsed = urlparse(base_url)
        if parsed.scheme not in {"http", "https"} or (parsed.hostname or "") not in allowed_hosts:
            raise LLMUnavailableError(
                f"Ollama base_url host '{parsed.hostname}' is not in approved local allowlist."
            )
        self._base_url = base_url.rstrip("/")
        self._model = model
        self._admission = admission or LocalGPUAdmissionController(max_concurrent=1)
        self._capabilities = LOCAL_MODEL_CATALOG.get(
            model,
            ModelCapabilities(provider="ollama", model=model, is_local=True),
        )

    @property
    def provider_name(self) -> str:
        return "ollama"

    @property
    def model_name(self) -> str:
        return self._model

    @property
    def capabilities(self) -> ModelCapabilities:
        return self._capabilities

    async def check_available(self) -> bool:
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.get(f"{self._base_url}/api/tags")
                if resp.status_code != 200:
                    return False
                names = {m.get("name", "") for m in resp.json().get("models", [])}
                return self._model in names
        except Exception:
            return False

    async def get_running_vram_bytes(self) -> int:
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.get(f"{self._base_url}/api/ps")
                if resp.status_code != 200:
                    return 0
                return sum(int(m.get("size_vram", 0)) for m in resp.json().get("models", []))
        except Exception:
            return 0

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

        options: dict[str, Any] = {
            "temperature": 0,
            "num_predict": min(max_output_tokens, self._capabilities.max_output_tokens),
        }
        if seed is not None:
            options["seed"] = seed

        # Ollama's grammar compiler rejects complex nested $defs/$ref schemas (HTTP 500).
        # Fall back to strict JSON object mode when $defs/$ref appear; Pydantic always
        # validates the full schema outside the model afterwards.
        raw_schema = dict(output_schema)
        ollama_format: str | dict[str, Any] = (
            "json" if ("$defs" in raw_schema or "$ref" in str(raw_schema)) else raw_schema
        )

        payload: dict[str, Any] = {
            "model": self._model,
            "messages": messages,
            "format": ollama_format,
            "stream": False,
            "think": False,
            "options": options,
        }

        async with self._admission.reserve(estimated_vram_gb=self._capabilities.estimated_vram_gb):
            t0 = time.perf_counter()
            try:
                async with httpx.AsyncClient(timeout=timeout_seconds) as client:
                    resp = await client.post(f"{self._base_url}/api/chat", json=payload)
            except httpx.TimeoutException as exc:
                raise LLMTimeoutError(f"Ollama timed out after {timeout_seconds}s.") from exc
            except httpx.HTTPError as exc:
                raise LLMUnavailableError(f"Ollama unavailable: {type(exc).__name__}") from exc

            latency_ms = (time.perf_counter() - t0) * 1000.0
            if resp.status_code != 200:
                detail = resp.text[:200]
                if "memory" in detail.lower() or "oom" in detail.lower():
                    raise LLMUnavailableError("Local GPU out-of-memory during inference.")
                raise LLMUnavailableError(f"Ollama returned HTTP {resp.status_code}.")

            data = resp.json()
            content = str(data.get("message", {}).get("content", ""))
            try:
                parsed = json.loads(content)
            except json.JSONDecodeError as exc:
                raise LLMSchemaError("Model returned invalid JSON for structured output.") from exc
            if not isinstance(parsed, dict):
                raise LLMSchemaError("Structured output root must be a JSON object.")

            usage = TokenUsage(
                prompt_tokens=int(data.get("prompt_eval_count", 0)),
                completion_tokens=int(data.get("eval_count", 0)),
                latency_ms=round(latency_ms, 2),
                estimated_cost_usd=0.0,
            )
            return InferenceResult(
                provider="ollama",
                model=self._model,
                content=content,
                parsed_json=parsed,
                usage=usage,
                raw_metadata={"load_duration_ns": data.get("load_duration", 0)},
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
        if not self._capabilities.tool_calling:
            raise LLMUnavailableError(
                f"Model '{self._model}' does not advertise native tool calling."
            )

        options: dict[str, Any] = {
            "temperature": 0,
            "num_predict": min(max_output_tokens, self._capabilities.max_output_tokens),
        }
        if seed is not None:
            options["seed"] = seed

        payload: dict[str, Any] = {
            "model": self._model,
            "messages": messages,
            "tools": tools,
            "stream": False,
            "think": False,
            "options": options,
        }

        async with self._admission.reserve(estimated_vram_gb=self._capabilities.estimated_vram_gb):
            t0 = time.perf_counter()
            try:
                async with httpx.AsyncClient(timeout=timeout_seconds) as client:
                    resp = await client.post(f"{self._base_url}/api/chat", json=payload)
            except httpx.TimeoutException as exc:
                raise LLMTimeoutError(
                    f"Ollama tool call timed out after {timeout_seconds}s."
                ) from exc
            except httpx.HTTPError as exc:
                raise LLMUnavailableError(f"Ollama unavailable: {type(exc).__name__}") from exc

            latency_ms = (time.perf_counter() - t0) * 1000.0
            if resp.status_code != 200:
                raise LLMUnavailableError(f"Ollama returned HTTP {resp.status_code}.")

            data = resp.json()
            msg = data.get("message", {})
            tool_calls = tuple(msg.get("tool_calls") or ())
            usage = TokenUsage(
                prompt_tokens=int(data.get("prompt_eval_count", 0)),
                completion_tokens=int(data.get("eval_count", 0)),
                latency_ms=round(latency_ms, 2),
                estimated_cost_usd=0.0,
            )
            return InferenceResult(
                provider="ollama",
                model=self._model,
                content=str(msg.get("content", "")),
                tool_calls=tool_calls,
                usage=usage,
            )
