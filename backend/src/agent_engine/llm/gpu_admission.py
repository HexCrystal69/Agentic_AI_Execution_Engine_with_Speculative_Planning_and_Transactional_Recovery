"""GPU/VRAM-aware inference admission controller tuned for RTX 5070 Ti (16 GB VRAM)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

from agent_engine.llm.provider import LLMUnavailableError, ModelCapabilities

# Verified local Ollama model profiles (RTX 5070 Ti 16 GB VRAM, measured 2026-12-20).
LOCAL_MODEL_CATALOG: dict[str, ModelCapabilities] = {
    "qwen3:8b": ModelCapabilities(
        provider="ollama",
        model="qwen3:8b",
        structured_output=True,
        tool_calling=True,
        thinking=True,
        streaming=True,
        context_window=32768,
        max_output_tokens=4096,
        estimated_vram_gb=10.7,  # Empirically measured via Ollama /api/ps
        is_local=True,
    ),
    "qwen3:14b": ModelCapabilities(
        provider="ollama",
        model="qwen3:14b",
        structured_output=True,
        tool_calling=True,
        thinking=True,
        streaming=True,
        context_window=32768,
        max_output_tokens=4096,
        estimated_vram_gb=13.5,
        is_local=True,
    ),
    "deepseek-r1:14b": ModelCapabilities(
        provider="ollama",
        model="deepseek-r1:14b",
        structured_output=True,
        tool_calling=False,
        thinking=True,
        streaming=True,
        context_window=32768,
        max_output_tokens=4096,
        estimated_vram_gb=13.0,
        is_local=True,
    ),
    "qwen2.5-coder:1.5b-base": ModelCapabilities(
        provider="ollama",
        model="qwen2.5-coder:1.5b-base",
        structured_output=False,
        tool_calling=False,
        thinking=False,
        streaming=True,
        context_window=16384,
        max_output_tokens=2048,
        estimated_vram_gb=2.0,
        is_local=True,
    ),
}


@dataclass(frozen=True)
class AdmissionSnapshot:
    max_concurrent: int
    active: int
    queued: int
    max_queue_depth: int
    vram_budget_gb: float
    reserved_vram_gb: float


class LocalGPUAdmissionController:
    """Bounds concurrent local GPU inference and queue depth to prevent VRAM thrashing/OOM."""

    def __init__(
        self,
        *,
        max_concurrent: int = 1,
        max_queue_depth: int = 8,
        vram_budget_gb: float = 15.0,
        acquire_timeout_seconds: float = 30.0,
    ) -> None:
        self._max_concurrent = max(1, max_concurrent)
        self._max_queue_depth = max(1, max_queue_depth)
        self._vram_budget_gb = max(1.0, vram_budget_gb)
        self._acquire_timeout = acquire_timeout_seconds
        self._semaphore = asyncio.Semaphore(self._max_concurrent)
        self._lock = asyncio.Lock()
        self._active = 0
        self._queued = 0
        self._reserved_vram_gb = 0.0

    def snapshot(self) -> AdmissionSnapshot:
        return AdmissionSnapshot(
            max_concurrent=self._max_concurrent,
            active=self._active,
            queued=self._queued,
            max_queue_depth=self._max_queue_depth,
            vram_budget_gb=self._vram_budget_gb,
            reserved_vram_gb=round(self._reserved_vram_gb, 2),
        )

    @asynccontextmanager
    async def reserve(self, *, estimated_vram_gb: float = 10.7) -> AsyncIterator[None]:
        if estimated_vram_gb > self._vram_budget_gb:
            raise LLMUnavailableError(
                f"Model requires ~{estimated_vram_gb:.1f} GB VRAM exceeding budget "
                f"({self._vram_budget_gb:.1f} GB)."
            )
        async with self._lock:
            if self._queued >= self._max_queue_depth:
                raise LLMUnavailableError("Local GPU inference queue is full (backpressure).")
            self._queued += 1

        acquired = False
        try:
            await asyncio.wait_for(self._semaphore.acquire(), timeout=self._acquire_timeout)
            acquired = True
            async with self._lock:
                self._queued -= 1
                self._active += 1
                self._reserved_vram_gb += estimated_vram_gb
            yield
        except asyncio.TimeoutError as exc:
            async with self._lock:
                self._queued -= 1
            raise LLMUnavailableError("Timed out waiting for local GPU inference slot.") from exc
        except asyncio.CancelledError:
            if not acquired:
                async with self._lock:
                    self._queued -= 1
            raise
        finally:
            if acquired:
                async with self._lock:
                    self._active -= 1
                    self._reserved_vram_gb = max(0.0, self._reserved_vram_gb - estimated_vram_gb)
                self._semaphore.release()
