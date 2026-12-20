"""Prompt 8 regression tests for Ollama JSON fallback, planner validation, and bounded replan."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

import httpx
import pytest

from agent_engine.core.errors import PolicyViolationError
from agent_engine.domain.schemas import WorkflowDagSpec
from agent_engine.domain.states import ExecutionState
from agent_engine.llm.ollama import OllamaProvider
from agent_engine.llm.provider import (
    InferenceResult,
    LLMProvider,
    LLMSchemaError,
    LLMTimeoutError,
    LLMUnavailableError,
    ModelCapabilities,
    TokenUsage,
)
from agent_engine.planner.planner import StructuredDagPlanner
from agent_engine.tools.builtin_tools import register_builtin_tools
from agent_engine.tools.gateway import GatewayContext, ZeroTrustToolGateway
from agent_engine.tools.registry import ZeroTrustToolRegistry


class _QueuedProvider(LLMProvider):
    def __init__(self, responses: list[InferenceResult | Exception]) -> None:
        self._responses = list(responses)
        self._caps = ModelCapabilities(provider="queued-test", model="test-model", is_local=True)

    @property
    def provider_name(self) -> str:
        return "queued-test"

    @property
    def model_name(self) -> str:
        return "test-model"

    @property
    def capabilities(self) -> ModelCapabilities:
        return self._caps

    async def check_available(self) -> bool:
        return True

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
        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    async def generate_with_tools(
        self,
        *,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        seed: int | None = None,
        max_output_tokens: int = 1024,
        timeout_seconds: float = 60.0,
    ) -> InferenceResult:
        raise LLMUnavailableError("not implemented in queued test provider")


def _ok_result(payload: dict[str, Any], *, tokens: int = 120) -> InferenceResult:
    return InferenceResult(
        provider="queued-test",
        model="test-model",
        content=json.dumps(payload),
        parsed_json=payload,
        usage=TokenUsage(prompt_tokens=tokens // 2, completion_tokens=tokens // 2, latency_ms=5.0),
    )


@pytest.mark.unit
async def test_ollama_nested_defs_schema_uses_json_fallback_and_handles_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen_formats: list[Any] = []
    valid_dag = {
        "workflow_name": "nested_check",
        "nodes": [
            {
                "node_id": "n1",
                "tool_name": "data.inspect_schema",
                "side_effect_class": "read_only",
                "dependencies": [],
            }
        ],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/chat":
            body = json.loads(request.content.decode())
            seen_formats.append(body.get("format"))
            return httpx.Response(
                200,
                json={
                    "message": {"content": json.dumps(valid_dag)},
                    "prompt_eval_count": 40,
                    "eval_count": 20,
                },
            )
        return httpx.Response(404)

    orig_init = httpx.AsyncClient.__init__

    def patched_init(self: Any, *args: Any, **kwargs: Any) -> None:
        kwargs["transport"] = httpx.MockTransport(handler)
        orig_init(self, *args, **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "__init__", patched_init)

    ol = OllamaProvider(model="qwen3:8b")
    nested_schema = WorkflowDagSpec.model_json_schema()
    assert "$defs" in nested_schema
    res = await ol.generate_structured(prompt="plan", output_schema=nested_schema, seed=7)
    assert seen_formats[-1] == "json"
    parsed = WorkflowDagSpec.model_validate(res.parsed_json)
    assert parsed.workflow_name == "nested_check"

    # Non-dict JSON root must fail schema parsing.
    def list_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"message": {"content": "[1, 2, 3]"}})

    monkeypatch.setattr(
        httpx.AsyncClient,
        "__init__",
        lambda self, *a, **kw: orig_init(
            self, *a, transport=httpx.MockTransport(list_handler), **kw
        ),
    )
    with pytest.raises(LLMSchemaError, match="JSON object"):
        await ol.generate_structured(prompt="plan", output_schema=nested_schema)

    # Timeout maps to LLMTimeoutError.
    def timeout_handler(_req: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out")

    monkeypatch.setattr(
        httpx.AsyncClient,
        "__init__",
        lambda self, *a, **kw: orig_init(
            self, *a, transport=httpx.MockTransport(timeout_handler), **kw
        ),
    )
    with pytest.raises(LLMTimeoutError, match="timed out"):
        await ol.generate_structured(
            prompt="plan", output_schema=nested_schema, timeout_seconds=1.0
        )

    # OOM HTTP 500 maps cleanly without leaking payload details.
    def oom_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="CUDA out of memory while allocating tensor")

    monkeypatch.setattr(
        httpx.AsyncClient,
        "__init__",
        lambda self, *a, **kw: orig_init(
            self, *a, transport=httpx.MockTransport(oom_handler), **kw
        ),
    )
    with pytest.raises(LLMUnavailableError, match="out-of-memory"):
        await ol.generate_structured(prompt="plan", output_schema=nested_schema)


@pytest.mark.unit
async def test_ollama_rejects_unapproved_host() -> None:
    with pytest.raises(LLMUnavailableError, match="allowlist"):
        OllamaProvider(base_url="http://evil.example.com:11434")


@pytest.mark.unit
async def test_planner_rejects_malformed_json_unknown_tool_cycle_and_budget() -> None:
    registry = ZeroTrustToolRegistry()
    register_builtin_tools(registry)

    # 1. Malformed JSON followed by valid plan recovers cleanly in revision 2.
    valid = {
        "workflow_name": "valid_plan",
        "nodes": [
            {
                "node_id": "step_1",
                "tool_name": "data.inspect_schema",
                "side_effect_class": "read_only",
                "dependencies": [],
            }
        ],
    }
    p1 = StructuredDagPlanner(
        _QueuedProvider([LLMSchemaError("bad json"), _ok_result(valid)]),
        registry,
        max_replans=2,
    )
    o1 = await p1.plan(tenant_id="t1", objective="profile data")
    assert o1.accepted is True
    assert len(o1.revisions) == 2

    # 2. Unknown tool rejected on every attempt -> escalates.
    unknown_tool = {
        "workflow_name": "bad_tool",
        "nodes": [
            {
                "node_id": "s1",
                "tool_name": "shell.exec_arbitrary",
                "side_effect_class": "read_only",
                "dependencies": [],
            }
        ],
    }
    p2 = StructuredDagPlanner(
        _QueuedProvider([_ok_result(unknown_tool)]),
        registry,
        max_replans=0,
    )
    o2 = await p2.plan(tenant_id="t1", objective="run shell")
    assert o2.accepted is False and o2.escalated_to_human is True
    assert "unavailable tool" in o2.failure_reason

    # 3. Circular dependency rejected by deterministic DAG validator.
    cyclic = {
        "workflow_name": "cyclic_plan",
        "nodes": [
            {
                "node_id": "a",
                "tool_name": "data.inspect_schema",
                "side_effect_class": "read_only",
                "dependencies": ["b"],
            },
            {
                "node_id": "b",
                "tool_name": "data.check_anomalies",
                "side_effect_class": "read_only",
                "dependencies": ["a"],
            },
        ],
    }
    p3 = StructuredDagPlanner(_QueuedProvider([_ok_result(cyclic)]), registry, max_replans=0)
    o3 = await p3.plan(tenant_id="t1", objective="cycle")
    assert o3.accepted is False and o3.escalated_to_human is True
    assert "cycle" in o3.failure_reason.lower()

    # 4. Side-effect mismatch overridden/rejected by server policy.
    mismatch = {
        "workflow_name": "mismatch",
        "nodes": [
            {
                "node_id": "s1",
                "tool_name": "data.transform_dataset",
                "side_effect_class": "read_only",
                "dependencies": [],
            }
        ],
    }
    p4 = StructuredDagPlanner(_QueuedProvider([_ok_result(mismatch)]), registry, max_replans=0)
    o4 = await p4.plan(tenant_id="t1", objective="transform")
    assert o4.accepted is False and "mismatches trusted tool class" in o4.failure_reason

    # 5. Token budget exhaustion halts replanning and escalates.
    p5 = StructuredDagPlanner(
        _QueuedProvider([_ok_result(mismatch, tokens=300), _ok_result(valid, tokens=100)]),
        registry,
        max_replans=2,
        max_planning_tokens=256,
    )
    o5 = await p5.plan(tenant_id="t1", objective="transform")
    assert o5.accepted is False and o5.escalated_to_human is True
    assert "budget exhausted" in o5.failure_reason.lower()

    # 6. Repeated identical invalid plan triggers loop detection.
    p6 = StructuredDagPlanner(
        _QueuedProvider([_ok_result(mismatch), _ok_result(mismatch)]),
        registry,
        max_replans=2,
    )
    o6 = await p6.plan(tenant_id="t1", objective="loop")
    assert o6.accepted is False and "loop detected" in o6.failure_reason.lower()

    # 7. Replan dropping already-committed node rejected.
    p7 = StructuredDagPlanner(
        _QueuedProvider([_ok_result(valid)]),
        registry,
        max_replans=0,
    )
    o7 = await p7.plan(
        tenant_id="t1",
        objective="replan",
        committed_nodes=frozenset({"already_done"}),
    )
    assert o7.accepted is False and "dropped committed nodes" in o7.failure_reason


@pytest.mark.unit
async def test_gateway_rejects_invalid_tool_arguments_and_unknown_tool() -> None:
    registry = ZeroTrustToolRegistry()
    register_builtin_tools(registry)
    gw = ZeroTrustToolGateway(registry)
    ctx = GatewayContext(
        tenant_id="t1",
        actor_id="u1",
        actor_role="operator",
        execution_id="e1",
        attempt_id="a1",
        node_id="n1",
        state=ExecutionState.RUNNING,
    )
    with pytest.raises(PolicyViolationError):
        await gw.execute(
            ctx=ctx,
            tool_name="data.check_anomalies",
            raw_arguments={"column": "x", "values": ["not-a-float"]},
        )
    with pytest.raises(PolicyViolationError):
        await gw.execute(ctx=ctx, tool_name="does.not_exist", raw_arguments={})
