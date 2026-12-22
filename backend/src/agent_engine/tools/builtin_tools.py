"""Safe built-in tools for data quality, controlled research, and approval-gated transforms."""

from __future__ import annotations

import statistics
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from agent_engine.domain.states import SideEffectClass
from agent_engine.tools.registry import RegisteredTool, ZeroTrustToolRegistry


class DatasetInspectArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dataset_name: str = Field(min_length=1, max_length=64)
    rows: list[dict[str, Any]] = Field(min_length=1, max_length=500)


class AnomalyCheckArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    column: str = Field(min_length=1, max_length=64)
    values: list[float] = Field(min_length=1, max_length=500)
    z_threshold: float = Field(default=2.0, ge=0.5, le=10.0)


class LocalResearchArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_id: str = Field(min_length=1, max_length=64)
    query: str = Field(min_length=1, max_length=256)
    simulate_failure: bool = False


class TransformDatasetArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dataset_name: str = Field(min_length=1, max_length=64)
    operation: str = Field(pattern=r"^(drop_nulls|fill_median|deduplicate)$")
    target_column: str = Field(min_length=1, max_length=64)
    rows: list[dict[str, Any]] = Field(min_length=1, max_length=500)


# Isolated local sample corpus (zero network access, zero host filesystem exposure).
SAMPLE_CORPUS: dict[str, dict[str, str]] = {
    "policy_docs": {
        "title": "Zero-Trust Execution Policy",
        "excerpt": "Speculative branches must never execute irreversible external actions.",
    },
    "architecture_notes": {
        "title": "Transactional Recovery Summary",
        "excerpt": "PostgreSQL is authoritative; Redis handles non-authoritative coordination.",
    },
    "benchmark_guide": {
        "title": "Evaluation Methodology",
        "excerpt": "Compare sequential, parallel, and speculative modes across identical seeds.",
    },
}


async def _inspect_dataset(args: dict[str, Any]) -> dict[str, Any]:
    rows: list[dict[str, Any]] = args["rows"]
    all_keys: set[str] = set()
    for row in rows:
        all_keys.update(row.keys())
    null_counts = {
        k: sum(1 for r in rows if r.get(k) is None or r.get(k) == "") for k in sorted(all_keys)
    }
    missing_by_column = {
        k: [
            str(r.get("id", idx))
            for idx, r in enumerate(rows)
            if r.get(k) is None or r.get(k) == ""
        ]
        for k in sorted(all_keys)
    }
    type_sets = {
        k: sorted({type(r.get(k)).__name__ for r in rows if r.get(k) is not None})
        for k in sorted(all_keys)
    }
    inconsistent_columns = [k for k, ts in type_sets.items() if len(ts) > 1]
    return {
        "dataset_name": args["dataset_name"],
        "row_count": len(rows),
        "columns": sorted(all_keys),
        "null_counts": null_counts,
        "missing_by_column": missing_by_column,
        "inconsistent_columns": inconsistent_columns,
    }


async def _check_anomalies(args: dict[str, Any]) -> dict[str, Any]:
    vals: list[float] = args["values"]
    if len(vals) < 2:
        return {"column": args["column"], "anomalies": [], "mean": vals[0], "stdev": 0.0}
    mean = statistics.mean(vals)
    stdev = statistics.pstdev(vals)
    threshold: float = args["z_threshold"]
    anomalies = [
        {"index": idx, "value": v, "z_score": round(abs(v - mean) / stdev, 3)}
        for idx, v in enumerate(vals)
        if stdev > 0 and abs(v - mean) / stdev >= threshold
    ]
    return {
        "column": args["column"],
        "mean": round(mean, 4),
        "stdev": round(stdev, 4),
        "anomalies": anomalies,
    }


async def _local_research(args: dict[str, Any]) -> dict[str, Any]:
    if args.get("simulate_failure"):
        raise RuntimeError("Simulated controlled source outage.")
    doc = SAMPLE_CORPUS.get(args["source_id"])
    if doc is None:
        return {"source_id": args["source_id"], "found": False, "excerpt": ""}
    return {
        "source_id": args["source_id"],
        "found": True,
        "title": doc["title"],
        "excerpt": doc["excerpt"],
        "query": args["query"],
    }


async def _apply_dataset_transform(args: dict[str, Any]) -> dict[str, Any]:
    rows: list[dict[str, Any]] = args["rows"]
    col: str = args["target_column"]
    op: str = args["operation"]
    if op == "drop_nulls":
        out_rows = [r for r in rows if r.get(col) is not None and r.get(col) != ""]
    elif op == "fill_median":
        nums = [float(r[col]) for r in rows if isinstance(r.get(col), (int, float))]
        med = statistics.median(nums) if nums else 0.0
        out_rows = [{**r, col: (med if r.get(col) is None else r[col])} for r in rows]
    else:
        seen: set[str] = set()
        out_rows = []
        for r in rows:
            key = str(sorted(r.items()))
            if key not in seen:
                seen.add(key)
                out_rows.append(r)
    return {
        "dataset_name": args["dataset_name"],
        "operation": op,
        "input_rows": len(rows),
        "output_rows": len(out_rows),
        "rows": out_rows,
    }


def register_builtin_tools(registry: ZeroTrustToolRegistry) -> None:
    """Register safe built-in read-only & approval-gated demo tools."""
    registry.register(
        RegisteredTool(
            name="data.inspect_schema",
            version="1.0.0",
            description="Inspect dataset row count, null counts, and column type consistency.",
            input_model=DatasetInspectArgs,
            side_effect_class=SideEffectClass.READ_ONLY,
            required_permission="execution:start",
            handler=_inspect_dataset,
        ),
        is_admin=True,
    )
    registry.register(
        RegisteredTool(
            name="data.check_anomalies",
            version="1.0.0",
            description="Detect numeric outliers using z-score threshold.",
            input_model=AnomalyCheckArgs,
            side_effect_class=SideEffectClass.READ_ONLY,
            required_permission="execution:start",
            handler=_check_anomalies,
        ),
        is_admin=True,
    )
    registry.register(
        RegisteredTool(
            name="research.local_corpus",
            version="1.0.0",
            description="Retrieve evidence excerpts from approved local sample corpus.",
            input_model=LocalResearchArgs,
            side_effect_class=SideEffectClass.READ_ONLY,
            required_permission="execution:start",
            handler=_local_research,
        ),
        is_admin=True,
    )
    registry.register(
        RegisteredTool(
            name="data.transform_dataset",
            version="1.0.0",
            description="Apply an approval-gated deterministic transformation to a sample dataset.",
            input_model=TransformDatasetArgs,
            side_effect_class=SideEffectClass.REVERSIBLE_EXTERNAL,
            required_permission="execution:start",
            requires_approval=True,
            is_privileged=True,
            handler=_apply_dataset_transform,
        ),
        is_admin=True,
    )
