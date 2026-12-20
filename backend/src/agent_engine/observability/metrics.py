"""Lightweight Prometheus exposition metrics (zero high-cardinality sensitive labels)."""

from __future__ import annotations

import threading
from collections import defaultdict


class MetricsRegistry:
    """Thread-safe in-process counters exposed at /metrics in Prometheus text format."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counters: dict[tuple[str, tuple[tuple[str, str], ...]], float] = defaultdict(float)

    def inc(self, name: str, value: float = 1.0, **labels: str) -> None:
        key = (name, tuple(sorted(labels.items())))
        with self._lock:
            self._counters[key] += value

    def render_prometheus(self) -> str:
        lines: list[str] = [
            "# HELP agent_engine_requests_total Total HTTP requests handled.",
            "# TYPE agent_engine_requests_total counter",
            "# HELP agent_engine_policy_denials_total Policy/security denials.",
            "# TYPE agent_engine_policy_denials_total counter",
            "# HELP agent_engine_speculative_commits_total Speculative winner commits.",
            "# TYPE agent_engine_speculative_commits_total counter",
        ]
        with self._lock:
            for (name, label_items), val in sorted(self._counters.items()):
                if label_items:
                    lbl = ",".join(f'{k}="{v}"' for k, v in label_items)
                    lines.append(f"{name}{{{lbl}}} {val}")
                else:
                    lines.append(f"{name} {val}")
        return "\n".join(lines) + "\n"


METRICS = MetricsRegistry()
