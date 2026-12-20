"""Regression tests for Phase 1 security hardening and deterministic fixtures."""

from __future__ import annotations

import asyncio
import json
import logging

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from agent_engine.core.config import Settings
from agent_engine.core.errors import DagValidationError, PolicyViolationError
from agent_engine.core.logging import (
    REDACTED,
    StructuredJsonFormatter,
    redact_string,
    redact_value,
)
from agent_engine.domain.contracts import (
    AuthorizationPolicyProtocol,
    BudgetManagerProtocol,
    CheckpointRepository,
    ExecutionEventRepository,
    ExecutionRepository,
    LLMProviderProtocol,
    SchedulerProtocol,
    TaskAttemptRepository,
    ToolRegistryProtocol,
    TransactionCoordinatorProtocol,
    WorkerProtocol,
    WorkflowRepository,
)
from agent_engine.domain.dag import validate_dag
from agent_engine.domain.schemas import DagNodeSpec, WorkflowDagSpec
from agent_engine.domain.states import (
    ExecutionState,
    SideEffectClass,
    assert_tool_side_effect_allowed,
)
from agent_engine.main import create_app
from tests.fixtures.deterministic_providers import (
    DeterministicLLMFixture,
    DeterministicToolFixture,
    FixtureScenario,
    SimulatedBudgetExhaustedError,
    SimulatedToolError,
    SimulatedWorkerCrashError,
    ensure_test_fixtures_allowed,
)

KEY_A = "x9K2mP7qR4tV8wZ1bN6cF3hJ5lM0yQ2sU4vW7xZ9aB1c"
KEY_B = "p4L8nR2vX6zB0dF3hJ7kM1qS5uW9yA3cE7gI1kM5oQ9s"


@pytest.mark.api
@pytest.mark.security
async def test_streaming_body_limit_blocks_chunked_request_without_content_length() -> None:
    cfg = Settings(app_env="test", max_request_body_bytes=1024)
    app = create_app(settings=cfg)

    async def oversized_chunks():
        for _ in range(4):
            yield b"x" * 512

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as ac:
        resp = await ac.post(
            "/api/v1/workflows/validate",
            content=oversized_chunks(),
            headers={"Content-Type": "application/json"},
        )
    assert resp.status_code == 413
    assert resp.json()["code"] == "PAYLOAD_TOO_LARGE"
    assert resp.headers["X-Content-Type-Options"] == "nosniff"
    assert "X-Correlation-ID" in resp.headers


@pytest.mark.api
@pytest.mark.security
def test_negative_content_length_rejected(client: TestClient) -> None:
    resp = client.post(
        "/api/v1/workflows/validate",
        content=b"{}",
        headers={"Content-Type": "application/json", "Content-Length": "-5"},
    )
    assert resp.status_code == 400
    assert resp.json()["code"] == "INVALID_CONTENT_LENGTH"


@pytest.mark.api
@pytest.mark.security
def test_prod_emits_hsts_header() -> None:
    cfg = Settings(
        app_env="prod",
        debug=False,
        secret_key=KEY_A,
        approval_hmac_key=KEY_B,
        cors_allowed_origins="https://app.internal",
    )
    app = create_app(settings=cfg)
    client = TestClient(app)
    resp = client.get("/health/live")
    assert resp.status_code == 200
    assert "max-age=31536000" in resp.headers["Strict-Transport-Security"]


@pytest.mark.unit
@pytest.mark.security
def test_prod_rejects_same_keys_low_entropy_http_origin_and_test_providers() -> None:
    with pytest.raises(ValidationError, match="must be distinct"):
        Settings(
            app_env="prod",
            secret_key=KEY_A,
            approval_hmac_key=KEY_A,
            cors_allowed_origins="https://app.internal",
        )

    with pytest.raises(ValidationError, match="distinct chars"):
        Settings(
            app_env="prod",
            secret_key="A" * 40,
            approval_hmac_key=KEY_B,
            cors_allowed_origins="https://app.internal",
        )

    with pytest.raises(ValidationError, match="must use HTTPS"):
        Settings(
            app_env="prod",
            secret_key=KEY_A,
            approval_hmac_key=KEY_B,
            cors_allowed_origins="http://external.example.com",
        )

    with pytest.raises(ValidationError, match="ALLOW_TEST_PROVIDERS"):
        Settings(
            app_env="prod",
            secret_key=KEY_A,
            approval_hmac_key=KEY_B,
            cors_allowed_origins="https://app.internal",
            allow_test_providers=True,
        )


@pytest.mark.unit
@pytest.mark.security
def test_extended_redaction_covers_basic_tokens_query_params_sets_and_cycles() -> None:
    raw = (
        "Authorization: Basic dXNlcjpwYXNzd29yZA== "
        "ghp_1234567890abcdefghijklmnop "
        "AKIAIOSFODNN7EXAMPLE "
        "https://svc.local/cb?api_key=MY_SECRET_KEY&ok=1 "
        'payload password="InlinePassword123"'
    )
    cleaned = redact_string(raw)
    assert "dXNlcjpwYXNzd29yZA==" not in cleaned
    assert "ghp_1234567890abcdefghijklmnop" not in cleaned
    assert "AKIAIOSFODNN7EXAMPLE" not in cleaned
    assert "MY_SECRET_KEY" not in cleaned
    assert "InlinePassword123" not in cleaned
    assert "ok=1" in cleaned

    cyclic: dict[str, object] = {"safe": "hello", "tokens": {"sk-abcdefghijklm12345"}}
    cyclic["self"] = cyclic
    out = redact_value(cyclic)
    assert out["safe"] == "hello"
    assert out["tokens"] == REDACTED
    assert out["self"] == "[CIRCULAR_REF]"

    # Exception formatting path also scrubs embedded credentials.
    formatter = StructuredJsonFormatter()
    try:
        raise RuntimeError("DB failed at postgresql://user:SuperSecretDb9@host/db")
    except RuntimeError:
        import sys

        rec = logging.LogRecord(
            name="test",
            level=logging.ERROR,
            pathname=__file__,
            lineno=1,
            msg="boom",
            args=(),
            exc_info=sys.exc_info(),
        )
        parsed = json.loads(formatter.format(rec))
    assert "SuperSecretDb9" not in parsed["exception"]
    assert REDACTED in parsed["exception"]


@pytest.mark.unit
@pytest.mark.security
def test_local_db_mutation_blocked_outside_active_states() -> None:
    for blocked in (
        ExecutionState.PENDING,
        ExecutionState.READY,
        ExecutionState.SPECULATIVE,
        ExecutionState.FAILED,
        ExecutionState.CANCELLED,
        ExecutionState.COMPENSATED,
    ):
        with pytest.raises(PolicyViolationError):
            assert_tool_side_effect_allowed(
                blocked,
                SideEffectClass.LOCAL_DB_MUTATION,
                is_speculative=False,
            )


@pytest.mark.unit
@pytest.mark.security
def test_dag_rejects_intra_spec_group_dependency_and_branch_cap() -> None:
    intra = WorkflowDagSpec(
        workflow_name="bad-intra",
        nodes=[
            DagNodeSpec(node_id="b1", spec_group_id="g1"),
            DagNodeSpec(node_id="b2", spec_group_id="g1", dependencies=["b1"]),
        ],
    )
    with pytest.raises(DagValidationError, match="same speculation group"):
        validate_dag(intra)

    too_wide = WorkflowDagSpec(
        workflow_name="wide",
        nodes=[DagNodeSpec(node_id=f"b{i}", spec_group_id="g1") for i in range(4)],
    )
    with pytest.raises(DagValidationError, match="max_spec_branches"):
        validate_dag(too_wide, max_spec_branches=3)


@pytest.mark.unit
def test_dag_ordering_independent_of_input_order() -> None:
    nodes_forward = [
        DagNodeSpec(node_id="z", dependencies=["m"]),
        DagNodeSpec(node_id="m", dependencies=["a", "b"]),
        DagNodeSpec(node_id="b"),
        DagNodeSpec(node_id="a"),
    ]
    r1 = validate_dag(WorkflowDagSpec(workflow_name="w", nodes=nodes_forward))
    r2 = validate_dag(WorkflowDagSpec(workflow_name="w", nodes=list(reversed(nodes_forward))))
    assert r1.topological_order == r2.topological_order == ["a", "b", "m", "z"]
    assert r1.execution_waves == r2.execution_waves == [["a", "b"], ["m"], ["z"]]


@pytest.mark.unit
@pytest.mark.security
def test_fixture_guard_blocks_production_and_default_settings() -> None:
    with pytest.raises(PolicyViolationError):
        ensure_test_fixtures_allowed(Settings(app_env="dev", allow_test_providers=False))
    ensure_test_fixtures_allowed(Settings(app_env="test", allow_test_providers=True))


@pytest.mark.unit
async def test_deterministic_llm_and_tool_fixtures_cover_all_scenarios() -> None:
    # Seed reproducibility check.
    llm1 = DeterministicLLMFixture(seed=101, scenario=FixtureScenario.SUCCESS_STRUCTURED)
    llm2 = DeterministicLLMFixture(seed=101, scenario=FixtureScenario.SUCCESS_STRUCTURED)
    out1 = await llm1.generate_structured(
        prompt="plan task", output_schema={"properties": {"a": {}}}
    )
    out2 = await llm2.generate_structured(
        prompt="plan task", output_schema={"properties": {"a": {}}}
    )
    assert out1 == out2

    # Key adversarial/fault scenarios.
    for scenario in (
        FixtureScenario.INVALID_JSON,
        FixtureScenario.SCHEMA_VIOLATION,
        FixtureScenario.HALLUCINATED_TOOL,
        FixtureScenario.INVALID_TOOL_ARGS,
        FixtureScenario.PROMPT_INJECTION,
        FixtureScenario.DUPLICATE_RESPONSE,
        FixtureScenario.PARTIAL_EXECUTION,
        FixtureScenario.CONFLICTING_BRANCH,
        FixtureScenario.UNAUTHORIZED_TOOL,
    ):
        fx = DeterministicLLMFixture(seed=7, scenario=scenario)
        res = await fx.generate_structured(prompt="x", output_schema={})
        assert isinstance(res, dict)

    with pytest.raises(TimeoutError):
        await DeterministicLLMFixture(scenario=FixtureScenario.MODEL_TIMEOUT).generate_structured(
            prompt="x", output_schema={}
        )
    with pytest.raises(SimulatedBudgetExhaustedError):
        await DeterministicLLMFixture(
            scenario=FixtureScenario.BUDGET_EXHAUSTION
        ).generate_structured(prompt="x", output_schema={})
    with pytest.raises(asyncio.CancelledError):
        await DeterministicLLMFixture(scenario=FixtureScenario.CANCELLED).generate_structured(
            prompt="x", output_schema={}
        )
    with pytest.raises(SimulatedWorkerCrashError):
        await DeterministicLLMFixture(scenario=FixtureScenario.WORKER_CRASH).generate_structured(
            prompt="x", output_schema={}
        )

    tool = DeterministicToolFixture(seed=7, scenario=FixtureScenario.SUCCESS_STRUCTURED)
    first = await tool.invoke(tool_name="read_doc", arguments={"id": 1}, idempotency_key="k1")
    dup = await tool.invoke(tool_name="read_doc", arguments={"id": 1}, idempotency_key="k1")
    assert first["deduplicated"] is False
    assert dup["deduplicated"] is True

    with pytest.raises(TimeoutError):
        await DeterministicToolFixture(scenario=FixtureScenario.TOOL_TIMEOUT).invoke(
            tool_name="t", arguments={}, idempotency_key="k2"
        )
    with pytest.raises(SimulatedToolError):
        await DeterministicToolFixture(scenario=FixtureScenario.TOOL_FAILURE).invoke(
            tool_name="t", arguments={}, idempotency_key="k3"
        )


@pytest.mark.unit
def test_phase2_contracts_importable_and_runtime_checkable() -> None:
    for proto in (
        WorkflowRepository,
        ExecutionRepository,
        TaskAttemptRepository,
        CheckpointRepository,
        ExecutionEventRepository,
        SchedulerProtocol,
        WorkerProtocol,
        ToolRegistryProtocol,
        LLMProviderProtocol,
        TransactionCoordinatorProtocol,
        AuthorizationPolicyProtocol,
        BudgetManagerProtocol,
    ):
        assert isinstance(proto, type)
    assert isinstance(DeterministicLLMFixture(), LLMProviderProtocol)
