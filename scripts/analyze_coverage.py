"""Extract exact statement, branch, partial-branch, and missing-branch metrics."""

from __future__ import annotations

import json
from pathlib import Path

CRITICAL_MODULES = (
    "backend/src/agent_engine/api/v1/executions.py",
    "backend/src/agent_engine/api/v1/approvals.py",
    "backend/src/agent_engine/api/v1/dashboard.py",
    "backend/src/agent_engine/auth/service.py",
    "backend/src/agent_engine/auth/dependencies.py",
    "backend/src/agent_engine/auth/permissions.py",
    "backend/src/agent_engine/auth/security.py",
    "backend/src/agent_engine/commit/coordinator.py",
    "backend/src/agent_engine/commit/compensation.py",
    "backend/src/agent_engine/commit/compensation_registry.py",
    "backend/src/agent_engine/commit/checkpoints.py",
    "backend/src/agent_engine/commit/outbox.py",
    "backend/src/agent_engine/commit/occ.py",
    "backend/src/agent_engine/commit/speculation.py",
    "backend/src/agent_engine/commit/speculative_state.py",
    "backend/src/agent_engine/scheduler/runtime.py",
    "backend/src/agent_engine/scheduler/speculative_runtime.py",
    "backend/src/agent_engine/workers/tasks.py",
    "backend/src/agent_engine/tools/gateway.py",
    "backend/src/agent_engine/budgets/manager.py",
    "backend/src/agent_engine/security/approval.py",
    "backend/src/agent_engine/security/rate_limit.py",
    "backend/src/agent_engine/security/ssrf.py",
    "backend/src/agent_engine/state/repositories.py",
    "backend/src/agent_engine/llm/ollama.py",
    "backend/src/agent_engine/planner/planner.py",
)


def main() -> None:
    data = json.loads(Path("reports/coverage.json").read_text(encoding="utf-8"))
    t = data["totals"]
    stmts = t["num_statements"]
    cov_l = t["covered_lines"]
    brs = t["num_branches"]
    cov_b = t["covered_branches"]
    part_b = t.get("num_partial_branches", 0)
    miss_b = t["missing_branches"]
    comb_cov = cov_l + cov_b
    comb_tot = stmts + brs

    print("=== OVERALL COVERAGE (reports/coverage.json) ===")
    print(
        f"Statements : {cov_l}/{stmts} ({cov_l / stmts * 100:.2f}%) "
        f"| missing={t['missing_lines']} | excluded={t['excluded_lines']}"
    )
    print(
        f"Branches   : {cov_b}/{brs} ({cov_b / brs * 100:.2f}%) "
        f"| partial={part_b} | missing={miss_b}"
    )
    print(f"Combined   : {comb_cov}/{comb_tot} ({comb_cov / comb_tot * 100:.2f}%)")
    print()
    print("=== CRITICAL MODULES ===")
    print(
        f"{'Module':<58} {'Stmts':>9} {'Stmt%':>7} {'Branches':>9} "
        f"{'Br%':>7} {'Part':>5} {'MissBr':>6}  MissingBranches"
    )
    files: dict[str, dict] = data["files"]
    below_95: list[str] = []
    for mod in CRITICAL_MODULES:
        key = mod if mod in files else mod.replace("/", "\\")
        info = files.get(key)
        if info is None:
            print(f"{mod:<58} NOT FOUND")
            continue
        s = info["summary"]
        nb = s["num_branches"]
        cb = s["covered_branches"]
        ns = s["num_statements"]
        cl = s["covered_lines"]
        pb = s.get("num_partial_branches", 0)
        mb = s["missing_branches"]
        sp = (cl / ns * 100) if ns else 100.0
        bp_str = f"{cb / nb * 100:6.2f}%" if nb else "    N/A"
        missing_br_list = info.get("missing_branches", [])
        short = ",".join(f"{a}->{b}" for a, b in missing_br_list[:8])
        if len(missing_br_list) > 8:
            short += f",...(+{len(missing_br_list) - 8})"
        label = mod.removeprefix("backend/src/agent_engine/")
        print(
            f"{label:<58} {cl:>4}/{ns:<4} {sp:>6.2f}% "
            f"{cb:>4}/{nb:<4} {bp_str:>7} {pb:>5} {mb:>6}  {short}"
        )
        if nb > 0 and (cb / nb * 100) < 95.0:
            below_95.append(mod.removeprefix("backend/src/agent_engine/"))
    print()
    print(f"Critical modules below 95% branch target ({len(below_95)}): {', '.join(below_95)}")


if __name__ == "__main__":
    main()
