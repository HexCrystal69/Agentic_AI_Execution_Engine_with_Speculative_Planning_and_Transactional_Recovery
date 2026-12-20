"""Unit tests covering Ollama/OpenAI adapters, circuit breaker recovery, and built-in tools."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from agent_engine.domain.states import ExecutionState
from agent_engine.llm.ollama import OllamaProvider
from agent_engine.llm.openai_compat import OpenAICompatibleProvider
from agent_engine.llm.provider import (
    CircuitBreaker,
    CircuitState,
    LLMSchemaError,
    LLMUnavailableError,
    ModelCapabilities,
    estimate_cost_usd,
)
from agent_engine.tools.builtin_tools import register_builtin_tools
from agent_engine.tools.gateway import GatewayContext, ZeroTrustToolGateway
from agent_engine.tools.registry import ZeroTrustToolRegistry


@pytest.mark.unit
def test_cost_estimation_and_circuit_breaker_transitions() -> None:
    local = ModelCapabilities(provider="ollama", model="qwen3:8b", is_local=True)
    assert estimate_cost_usd(local, 1000, 500) == 0.0
    ext = ModelCapabilities(
        provider="openai-compatible",
        model="gpt-x",
        is_local=False,
        cost_per_1k_prompt_usd=0.002,
        cost_per_1k_completion_usd=0.004,
    )
    assert estimate_cost_usd(ext, 1000, 500) == 0.004

    cb = CircuitBreaker(failure_threshold=1, recovery_seconds=1.0)
    assert cb.state == CircuitState.CLOSED
    cb.record_failure()
    assert cb.state == CircuitState.OPEN
    cb.record_success()
    assert cb.state == CircuitState.CLOSED


@pytest.mark.unit
async def test_ollama_and_openai_adapters_via_mock_transport(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "qwen3:8b"}]})
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models": [{"size_vram": 1000}]})
        if request.url.path == "/api/chat":
            return httpx.Response(
                200,
                json={
                    "message": {"content": '{"status":"ok"}', "tool_calls": []},
                    "prompt_eval_count": 10,
                    "eval_count": 5,
                },
            )
        if request.url.path == "/models":
            return httpx.Response(200, json={"data": []})
        if request.url.path == "/chat/completions":
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": '{"ok":true}'}}],
                    "usage": {"prompt_tokens": 12, "completion_tokens": 6},
                },
            )
        return httpx.Response(404)

    orig_init = httpx.AsyncClient.__init__

    def patched_init(self: Any, *args: Any, **kwargs: Any) -> None:
        kwargs["transport"] = httpx.MockTransport(handler)
        orig_init(self, *args, **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "__init__", patched_init)

    ol = OllamaProvider(model="qwen3:8b")
    assert ol.provider_name == "ollama"
    assert ol.model_name == "qwen3:8b"
    assert await ol.check_available() is True
    assert await ol.get_running_vram_bytes() == 1000
    r = await ol.generate_structured(prompt="p", output_schema={"type": "object"}, seed=1)
    assert r.parsed_json == {"status": "ok"}
    rt = await ol.generate_with_tools(messages=[{"role": "user", "content": "hi"}], tools=[])
    assert rt.provider == "ollama"

    # Capability check blocks tool calling on deepseek-r1:14b.
    r1 = OllamaProvider(model="deepseek-r1:14b")
    with pytest.raises(LLMUnavailableError, match="native tool calling"):
        await r1.generate_with_tools(messages=[], tools=[])

    oa = OpenAICompatibleProvider(
        base_url="https://api.example.com",
        model="m",
        api_key="test-key",
        explicitly_authorized=True,
    )
    assert oa.provider_name == "openai-compatible"
    assert await oa.check_available() is True
    ro = await oa.generate_structured(prompt="p", output_schema={}, seed=2)
    assert ro.parsed_json == {"ok": True}
    with pytest.raises(LLMUnavailableError):
        await oa.generate_with_tools(messages=[], tools=[])

    # Invalid JSON path raises LLMSchemaError.
    def bad_json_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"message": {"content": "not-json"}})

    def patched_bad_init(self: Any, *args: Any, **kwargs: Any) -> None:
        kwargs["transport"] = httpx.MockTransport(bad_json_handler)
        orig_init(self, *args, **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "__init__", patched_bad_init)
    with pytest.raises(LLMSchemaError):
        await ol.generate_structured(prompt="p", output_schema={})


@pytest.mark.unit
async def test_builtin_transform_operations_direct() -> None:
    registry = ZeroTrustToolRegistry()
    register_builtin_tools(registry)
    # Test fill_median and deduplicate handlers directly (gateway approval tested in PG suite).
    tool = registry.get("data.transform_dataset")
    assert tool is not None and tool.handler is not None
    med = await tool.handler(
        {
            "dataset_name": "d",
            "operation": "fill_median",
            "target_column": "v",
            "rows": [{"v": 10}, {"v": None}, {"v": 30}],
        }
    )
    assert med["rows"][1]["v"] == 20.0
    dedup = await tool.handler(
        {
            "dataset_name": "d",
            "operation": "deduplicate",
            "target_column": "v",
            "rows": [{"v": 1}, {"v": 1}, {"v": 2}],
        }
    )
    assert dedup["output_rows"] == 2

    gw = ZeroTrustToolGateway(registry)
    ctx = GatewayContext(
        tenant_id="t1",
        actor_id="u1",
        actor_role="admin",
        execution_id="e1",
        attempt_id="a1",
        node_id="n1",
        state=ExecutionState.RUNNING,
    )
    anom = await gw.execute(
        ctx=ctx,
        tool_name="data.check_anomalies",
        raw_arguments={"column": "x", "values": [5.0]},
    )
    assert anom.output["anomalies"] == []
