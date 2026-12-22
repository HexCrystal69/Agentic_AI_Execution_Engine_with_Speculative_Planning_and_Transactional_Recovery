import { useEffect, useState, type FormEvent } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { apiFetch, downloadCsv } from "../lib/api";
import { useAuth } from "../lib/auth";
import {
  fetchExecutionStream,
  mergeOrderedEvents,
  type StreamExecutionEvent,
} from "../lib/sse";
import { DagEditor } from "../components/DagEditor";
import { DagViewer, type DagNodeItem } from "../components/DagViewer";
import { StatusBadge } from "../components/StatusBadge";

function Card({ title, value, sub }: { title: string; value: string | number; sub?: string }) {
  return (
    <div className="rounded border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
      <div className="text-[11px] font-medium uppercase tracking-wider text-slate-600 dark:text-slate-300">{title}</div>
      <div className="mt-1 font-mono text-2xl font-semibold">{value}</div>
      {sub && <div className="mt-0.5 font-mono text-[11px] text-slate-600 dark:text-slate-300">{sub}</div>}
    </div>
  );
}

function PageHeader({ title, desc }: { title: string; desc: string }) {
  return (
    <div className="mb-5 border-b border-slate-200 pb-3 dark:border-slate-800">
      <h1 className="text-lg font-semibold tracking-tight">{title}</h1>
      <p className="text-xs text-slate-600 dark:text-slate-300">{desc}</p>
    </div>
  );
}

export function LoginPage() {
  const { login } = useAuth();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    setErr(null);
    setBusy(true);
    try {
      await login(email, password);
    } catch (error) {
      setErr(error instanceof Error ? error.message : "Login failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main id="main-content" className="flex min-h-screen items-center justify-center bg-slate-950 p-4 text-slate-100">
      <form
        onSubmit={(e) => void onSubmit(e)}
        aria-label="Sign in form"
        className="w-full max-w-sm space-y-4 rounded border border-slate-800 bg-slate-900 p-6"
      >
        <div>
          <div className="font-mono text-xs font-semibold tracking-wider text-sky-300">
            AGENT ENGINE
          </div>
          <h1 className="mt-1 text-lg font-semibold text-white">Sign in to Control Plane</h1>
          <p className="text-xs text-slate-300">Tokens remain in memory only; never localStorage.</p>
        </div>
        {err && (
          <div role="alert" className="rounded border border-rose-700 bg-rose-950 p-2 text-xs text-rose-100">
            {err}
          </div>
        )}
        <label className="block text-xs text-slate-200">
          Email
          <input
            type="email"
            required
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            className="mt-1 w-full rounded border border-slate-600 bg-slate-950 px-3 py-2 font-mono text-xs text-white"
          />
        </label>
        <label className="block text-xs text-slate-200">
          Password
          <input
            type="password"
            required
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            className="mt-1 w-full rounded border border-slate-600 bg-slate-950 px-3 py-2 font-mono text-xs text-white"
          />
        </label>
        <button
          type="submit"
          disabled={busy}
          className="w-full rounded bg-sky-700 px-3 py-2 text-sm font-medium text-white hover:bg-sky-600 disabled:opacity-50"
        >
          {busy ? "Authenticating…" : "Sign in"}
        </button>
      </form>
    </main>
  );
}

export function OverviewPage() {
  const { data: ov, isError } = useQuery({
    queryKey: ["overview"],
    queryFn: () => apiFetch<Record<string, any>>("/api/v1/overview"),
  });
  const { data: health } = useQuery({
    queryKey: ["health"],
    queryFn: () => apiFetch<Record<string, any>>("/health/ready"),
  });
  if (isError) return <div className="text-sm text-rose-400">Overview unavailable.</div>;
  return (
    <div>
      <PageHeader title="Overview" desc="Live persisted operational telemetry from PostgreSQL, Redis, and Ollama." />
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Card title="Active Executions" value={ov?.executions?.active ?? "unavailable"} />
        <Card title="Completed Workflows" value={ov?.executions?.completed ?? "unavailable"} />
        <Card title="Pending Approvals" value={ov?.pending_approvals ?? "unavailable"} />
        <Card title="Workers Online" value={ov?.workers_online ?? "unavailable"} />
        <Card title="Committed Branches" value={ov?.speculation?.committed_branches ?? "unavailable"} />
        <Card title="Cancelled Branches" value={ov?.speculation?.cancelled_branches ?? "unavailable"} />
        <Card title="OCC Conflicts" value={ov?.speculation?.conflicts ?? "unavailable"} />
        <Card title="Uncertain Tasks" value={ov?.tasks?.uncertain ?? "unavailable"} />
      </div>
      <div className="mt-4 grid gap-4 lg:grid-cols-2">
        <div className="rounded border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
          <h2 className="mb-2 text-xs font-semibold uppercase tracking-wider text-slate-600 dark:text-slate-300">
            Dependency Health
          </h2>
          <div className="space-y-1 font-mono text-xs">
            <div>PostgreSQL: {health?.dependencies?.postgres ?? "unknown"}</div>
            <div>Redis: {health?.dependencies?.redis ?? "unknown"}</div>
            <div>Ollama: {health?.dependencies?.ollama ?? "disabled"}</div>
            <div>Default Model: {ov?.ollama_default_model ?? "unavailable"}</div>
          </div>
        </div>
        <div className="rounded border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
          <h2 className="mb-2 text-xs font-semibold uppercase tracking-wider text-slate-600 dark:text-slate-300">
            Recent Executions
          </h2>
          <div className="space-y-1.5 text-xs">
            {(ov?.recent_executions || []).length === 0 ? (
              <div className="text-slate-600 dark:text-slate-300">No executions yet.</div>
            ) : (
              (ov?.recent_executions || []).map((e: any) => (
                <div key={e.id} className="flex items-center justify-between font-mono text-[11px]">
                  <span className="truncate">{e.id.slice(0, 12)} ({e.mode})</span>
                  <StatusBadge state={e.status} />
                </div>
              ))
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

export function WorkflowsPage() {
  const qc = useQueryClient();
  const { data } = useQuery({
    queryKey: ["workflows"],
    queryFn: () => apiFetch<{ items: any[] }>("/api/v1/workflows"),
  });
  const [mode, setMode] = useState("speculative");
  const [showEditor, setShowEditor] = useState(false);
  const startMut = useMutation({
    mutationFn: (wfId: string) =>
      apiFetch("/api/v1/executions", {
        method: "POST",
        headers: { "Idempotency-Key": `ui-${Date.now()}-${Math.random().toString(36).slice(2, 8)}` },
        body: JSON.stringify({ workflow_id: wfId, mode }),
      }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["executions"] }),
  });
  return (
    <div className="space-y-4">
      <PageHeader title="Workflows" desc="Immutable versioned DAG workflows with interactive builder & 5 execution policies." />
      <div className="flex flex-wrap items-center gap-3 text-xs">
        <label htmlFor="exec-policy">Execution Policy:</label>
        <select
          id="exec-policy"
          value={mode}
          onChange={(e) => setMode(e.target.value)}
          className="rounded border border-slate-700 bg-slate-900 px-2 py-1 font-mono text-xs text-slate-100"
        >
          <option value="sequential">sequential</option>
          <option value="parallel">parallel</option>
          <option value="speculative_fixed">speculative_fixed</option>
          <option value="speculative_confidence">speculative_confidence</option>
          <option value="speculative_adaptive">speculative_adaptive</option>
        </select>
        <button
          type="button"
          onClick={() => setShowEditor((v) => !v)}
          className="rounded bg-sky-700 px-2.5 py-1 text-[11px] text-white"
        >
          {showEditor ? "Hide DAG Editor" : "Open Interactive DAG Editor"}
        </button>
      </div>
      {showEditor && <DagEditor onSaved={() => void qc.invalidateQueries({ queryKey: ["workflows"] })} />}
      <div className="overflow-x-auto rounded border border-slate-800">
        <table className="w-full text-left text-xs">
          <thead className="bg-slate-900 font-mono text-[11px] uppercase text-slate-400">
            <tr>
              <th className="p-2.5">Name</th>
              <th className="p-2.5">Version</th>
              <th className="p-2.5">Created</th>
              <th className="p-2.5">Action</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-800">
            {(data?.items || []).map((w) => (
              <tr key={w.id}>
                <td className="p-2.5 font-mono">{w.name}</td>
                <td className="p-2.5 font-mono">v{w.latest_version}</td>
                <td className="p-2.5 font-mono text-slate-400">{w.created_at}</td>
                <td className="p-2.5">
                  <button
                    type="button"
                    onClick={() => startMut.mutate(w.id)}
                    className="rounded bg-sky-700 px-2.5 py-1 text-[11px] text-white hover:bg-sky-600"
                  >
                    Run
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

const SAMPLE_FIXTURES: Record<string, { label: string; dataset_name: string; rows: Array<Record<string, unknown>> }> = {
  missing_b: {
    label: "Missing B (A=10, B=null, C=0, D=25)",
    dataset_name: "fixture_missing_b",
    rows: [
      { id: "A", amount: 10 },
      { id: "B", amount: null },
      { id: "C", amount: 0 },
      { id: "D", amount: 25 },
    ],
  },
  missing_d: {
    label: "Missing D (A=10, B=0, C=0, D=null)",
    dataset_name: "fixture_missing_d",
    rows: [
      { id: "A", amount: 10 },
      { id: "B", amount: 0 },
      { id: "C", amount: 0 },
      { id: "D", amount: null },
    ],
  },
};

export function PlannerPage() {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const [fixtureKey, setFixtureKey] = useState<string>("missing_b");
  const [datasetId, setDatasetId] = useState<string>(() => `fx-${Date.now()}`);
  const [objective, setObjective] = useState(
    "Create a single-node workflow using tool 'data.inspect_schema' (side_effect_class='read_only', dependencies=[]) to inspect the dataset and identify missing amounts. Treat 0 as present."
  );
  const [execPolicy, setExecPolicy] = useState<string>("sequential");
  const [plan, setPlan] = useState<any>(null);
  const [savedWf, setSavedWf] = useState<{ id: string; version_id: string; latest_version: number; dag_hash: string } | null>(null);
  const [err, setErr] = useState<string | null>(null);

  const selectedFixture = SAMPLE_FIXTURES[fixtureKey];

  const planMut = useMutation({
    mutationFn: () => {
      setSavedWf(null);
      return apiFetch<any>("/api/v1/workflows/plan", {
        method: "POST",
        body: JSON.stringify({
          objective: `${objective} Dataset identifier: ${datasetId}.`,
          max_replans: 2,
          max_planning_tokens: 8000,
        }),
      });
    },
    onSuccess: (d) => {
      setErr(null);
      setPlan(d);
    },
    onError: (e) => setErr(e instanceof Error ? e.message : "Planning failed"),
  });

  const saveMut = useMutation({
    mutationFn: () => {
      const wfName = `${plan.dag.workflow_name}_${datasetId}`.slice(0, 120);
      return apiFetch<any>("/api/v1/workflows", {
        method: "POST",
        body: JSON.stringify({
          name: wfName,
          description: `Generated by ${plan.model || "ollama"} for fixture ${datasetId}`,
          dag: plan.dag,
        }),
      });
    },
    onSuccess: (d) => {
      setErr(null);
      setSavedWf({
        id: d.id,
        version_id: d.version_id,
        latest_version: d.latest_version,
        dag_hash: d.dag_hash,
      });
      void qc.invalidateQueries({ queryKey: ["workflows"] });
    },
    onError: (e) => setErr(e instanceof Error ? e.message : "Save workflow failed"),
  });

  const startMut = useMutation({
    mutationFn: () =>
      apiFetch<any>("/api/v1/executions", {
        method: "POST",
        headers: { "Idempotency-Key": `planner-${datasetId}-${Date.now()}` },
        body: JSON.stringify({
          workflow_id: savedWf!.id,
          workflow_version_id: savedWf!.version_id,
          mode: execPolicy,
          root_input: selectedFixture
            ? { dataset_name: datasetId, rows: selectedFixture.rows }
            : { dataset_name: datasetId },
        }),
      }),
    onSuccess: (d) => {
      setErr(null);
      void qc.invalidateQueries({ queryKey: ["executions"] });
      navigate(`/executions?selected=${encodeURIComponent(d.id)}`);
    },
    onError: (e) => setErr(e instanceof Error ? e.message : "Execution start failed"),
  });

  return (
    <div>
      <PageHeader title="AI Planner" desc="Natural-language objective to validated DAG via configured LLM provider (fails closed when disabled)." />
      <div className="space-y-3 rounded border border-slate-800 bg-slate-900 p-4">
        <div className="grid gap-3 md:grid-cols-2">
          <label className="block text-xs text-slate-200">
            Dataset Fixture
            <select
              value={fixtureKey}
              onChange={(e) => {
                setFixtureKey(e.target.value);
                setDatasetId(`fx-${e.target.value}-${Date.now()}`);
                setSavedWf(null);
              }}
              className="mt-1 w-full rounded border border-slate-600 bg-slate-950 p-2 font-mono text-xs text-white"
            >
              <option value="none">None (no fixture rows)</option>
              <option value="missing_b">{SAMPLE_FIXTURES.missing_b.label}</option>
              <option value="missing_d">{SAMPLE_FIXTURES.missing_d.label}</option>
            </select>
          </label>
          <label className="block text-xs text-slate-200">
            Dataset Identifier (fresh per run)
            <input
              type="text"
              value={datasetId}
              onChange={(e) => setDatasetId(e.target.value)}
              className="mt-1 w-full rounded border border-slate-600 bg-slate-950 p-2 font-mono text-xs text-white"
            />
          </label>
        </div>
        <label className="block text-xs text-slate-200">
          Workflow Objective
          <textarea
            rows={3}
            value={objective}
            onChange={(e) => setObjective(e.target.value)}
            className="mt-1 w-full rounded border border-slate-600 bg-slate-950 p-2 font-mono text-xs text-white"
          />
        </label>
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => planMut.mutate()}
            disabled={planMut.isPending}
            className="rounded bg-sky-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-sky-600 disabled:opacity-50"
          >
            {planMut.isPending ? "Generating plan…" : "Generate Validated Plan"}
          </button>
          {plan?.accepted && plan?.dag && (
            <button
              type="button"
              onClick={() => saveMut.mutate()}
              disabled={saveMut.isPending}
              className="rounded bg-emerald-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-emerald-600 disabled:opacity-50"
            >
              {saveMut.isPending ? "Saving…" : "Save Plan as Workflow"}
            </button>
          )}
          {savedWf && (
            <>
              <select
                aria-label="Run policy"
                value={execPolicy}
                onChange={(e) => setExecPolicy(e.target.value)}
                className="rounded border border-slate-600 bg-slate-950 px-2 py-1 font-mono text-xs text-white"
              >
                <option value="sequential">sequential</option>
                <option value="parallel">parallel</option>
                <option value="speculative_fixed">speculative_fixed</option>
                <option value="speculative_confidence">speculative_confidence</option>
                <option value="speculative_adaptive">speculative_adaptive</option>
              </select>
              <button
                type="button"
                onClick={() => startMut.mutate()}
                disabled={startMut.isPending}
                className="rounded bg-indigo-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-indigo-600 disabled:opacity-50"
              >
                {startMut.isPending ? "Starting…" : "Start Saved Version"}
              </button>
            </>
          )}
        </div>
        {err && <div role="alert" className="rounded border border-amber-700 bg-amber-950 p-2 text-xs text-amber-100">{err}</div>}
        {plan && (
          <div className="space-y-3 pt-2">
            <div className="font-mono text-xs text-slate-200" data-testid="plan-meta">
              accepted={String(plan.accepted)} | model={plan.model || "n/a"} | tokens={plan.total_tokens} | revisions={plan.revisions?.length ?? 0} | dag_hash={String(plan.dag_hash || "").slice(0, 16)}
            </div>
            {savedWf && (
              <div className="rounded border border-emerald-800 bg-emerald-950/60 p-2 font-mono text-xs text-emerald-100" data-testid="saved-version-meta">
                Saved workflow={savedWf.id} | version_id={savedWf.version_id} (v{savedWf.latest_version})
              </div>
            )}
            {plan.dag?.nodes && <DagViewer nodes={plan.dag.nodes as DagNodeItem[]} />}
          </div>
        )}
      </div>
    </div>
  );
}

export function ExecutionsPage() {
  const { can } = useAuth();
  const qc = useQueryClient();
  const [searchParams, setSearchParams] = useSearchParams();
  const { data } = useQuery({
    queryKey: ["executions"],
    queryFn: () => apiFetch<{ items: any[] }>("/api/v1/executions"),
  });
  const [selectedId, setSelectedId] = useState<string | null>(() => searchParams.get("selected"));
  const [streamEvents, setStreamEvents] = useState<StreamExecutionEvent[]>([]);
  const [sseStatus, setSseStatus] = useState<"idle" | "connected" | "error">("idle");
  const { data: detail, refetch: refetchDetail } = useQuery({
    queryKey: ["exec", selectedId],
    enabled: Boolean(selectedId),
    queryFn: () => apiFetch<any>(`/api/v1/executions/${selectedId}`),
    refetchInterval: (q) => {
      const st = (q.state.data as any)?.status;
      return st && ["committed", "failed", "cancelled", "compensated"].includes(st) ? false : 1500;
    },
  });
  useEffect(() => {
    const paramId = searchParams.get("selected");
    if (paramId && paramId !== selectedId) {
      setSelectedId(paramId);
    }
  }, [searchParams, selectedId]);
  useEffect(() => {
    if (!selectedId) {
      setStreamEvents([]);
      setSseStatus("idle");
      return;
    }
    const controller = new AbortController();
    let lastId = 0;
    let cancelled = false;
    setStreamEvents([]);
    async function pollSse() {
      try {
        const res = await fetchExecutionStream(selectedId!, lastId, controller.signal);
        if (cancelled) return;
        lastId = res.lastId;
        setStreamEvents((prev) => mergeOrderedEvents(prev, res.events, 200));
        setSseStatus("connected");
        if (res.events.some((ev) => ev.event_type === "execution.committed" || ev.event_type === "worker.task_failed")) {
          void refetchDetail();
          void qc.invalidateQueries({ queryKey: ["executions"] });
        }
      } catch {
        if (!cancelled) setSseStatus("error");
      }
    }
    void pollSse();
    const timer = window.setInterval(() => void pollSse(), 1500);
    return () => {
      cancelled = true;
      controller.abort();
      window.clearInterval(timer);
    };
  }, [selectedId, refetchDetail, qc]);
  const cancelMut = useMutation({
    mutationFn: (id: string) => apiFetch(`/api/v1/executions/${id}/cancel`, { method: "POST" }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["executions"] });
      void refetchDetail();
    },
  });
  const stopMut = useMutation({
    mutationFn: () => apiFetch("/api/v1/executions/emergency-stop", { method: "POST" }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["executions"] }),
  });
  return (
    <div>
      <PageHeader title="Executions" desc="Live authenticated SSE monitoring (header-only token, Last-Event-ID replay), cancel & emergency stop." />
      {can("admin") && (
        <button
          type="button"
          onClick={() => {
            if (window.confirm("Cancel ALL active executions and speculative branches for this tenant?")) {
              stopMut.mutate();
            }
          }}
          className="mb-3 rounded border border-rose-700 bg-rose-950 px-3 py-1 text-xs text-rose-100 hover:bg-rose-900"
        >
          Emergency Stop
        </button>
      )}
      <div className="grid gap-4 lg:grid-cols-2">
        <div className="space-y-1.5">
          {(data?.items || []).map((e) => (
            <button
              key={e.id}
              type="button"
              onClick={() => {
                setSelectedId(e.id);
                setSearchParams({ selected: e.id });
              }}
              className="flex w-full items-center justify-between rounded border border-slate-800 bg-slate-900 p-2.5 text-left font-mono text-xs text-slate-100 hover:border-sky-600"
            >
              <span className="truncate">{e.id.slice(0, 14)} · {e.mode}</span>
              <StatusBadge state={e.status} />
            </button>
          ))}
        </div>
        {detail && (
          <div className="space-y-2 rounded border border-slate-800 bg-slate-900 p-3 text-xs text-slate-100" data-testid="execution-detail">
            <div className="flex items-center justify-between">
              <div className="font-mono">Execution: {detail.id}</div>
              <span className="font-mono text-[10px] text-slate-300" data-testid="sse-status">SSE: {sseStatus}</span>
            </div>
            <div className="font-mono text-[10px] text-slate-300" data-testid="execution-version">
              version_id: {detail.workflow_version_id}
            </div>
            <div className="flex items-center gap-2">
              <StatusBadge state={detail.status} />
              <button
                type="button"
                onClick={() => cancelMut.mutate(detail.id)}
                className="rounded border border-amber-600 px-2 py-0.5 text-[11px] text-amber-200"
              >
                Cancel
              </button>
            </div>
            {(detail.tasks || []).map((t: any) => (
              <div key={t.node_id} className="space-y-1 border-t border-slate-800 pt-1.5 font-mono text-[11px]">
                <div className="flex items-center justify-between">
                  <span>{t.node_id}</span>
                  <StatusBadge state={t.state} />
                </div>
                {t.output && (
                  <pre
                    data-testid={`task-output-${t.node_id}`}
                    className="max-h-48 overflow-auto rounded border border-slate-700 bg-slate-950 p-2 text-[10px] text-emerald-200"
                  >
                    {JSON.stringify(t.output, null, 2)}
                  </pre>
                )}
              </div>
            ))}
            <div className="border-t border-slate-800 pt-2">
              <div className="mb-1 font-mono text-[10px] uppercase text-slate-300" data-testid="event-stream-count">
                Event Stream ({streamEvents.length})
              </div>
              <div className="max-h-48 space-y-1 overflow-y-auto font-mono text-[10px] text-slate-200" data-testid="event-stream-list">
                {streamEvents.length === 0 ? (
                  <div className="text-slate-300">No events received yet.</div>
                ) : (
                  streamEvents.map((ev) => (
                    <div key={ev.seq}>
                      #{ev.seq} {ev.event_type} {ev.node_id || ""} {ev.to_state ? `→ ${ev.to_state}` : ""}
                    </div>
                  ))
                )}
              </div>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

export function SpeculationPage() {
  const { data: ov } = useQuery({
    queryKey: ["overview"],
    queryFn: () => apiFetch<any>("/api/v1/overview"),
  });
  return (
    <div>
      <PageHeader title="Speculation Inspector" desc="Candidate branch lifecycle, winner commitment, sibling pruning, and OCC conflicts." />
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Card title="Active Branches" value={ov?.speculation?.active_branches ?? 0} />
        <Card title="Committed Winners" value={ov?.speculation?.committed_branches ?? 0} />
        <Card title="Pruned / Cancelled" value={ov?.speculation?.cancelled_branches ?? 0} />
        <Card title="OCC Conflicts" value={ov?.speculation?.conflicts ?? 0} />
      </div>
    </div>
  );
}

export function ApprovalsPage() {
  const qc = useQueryClient();
  const { data } = useQuery({
    queryKey: ["approvals"],
    queryFn: () => apiFetch<{ items: any[] }>("/api/v1/approvals"),
  });
  const decideMut = useMutation({
    mutationFn: ({ id, approve }: { id: string; approve: boolean }) =>
      apiFetch(`/api/v1/approvals/${id}/decision`, {
        method: "POST",
        body: JSON.stringify({ approve }),
      }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["approvals"] }),
  });
  return (
    <div>
      <PageHeader title="Approval Centre" desc="HMAC-bound single-use human approvals for sensitive and irreversible tool calls." />
      <div className="space-y-2">
        {(data?.items || []).map((a) => (
          <div key={a.id} className="flex flex-wrap items-center justify-between gap-2 rounded border border-slate-800 bg-slate-900 p-3 text-xs">
            <div className="font-mono">
              <div>{a.tool_name} ({a.node_id}) — <span className="text-slate-400">{a.status}</span></div>
              <div className="text-[10px] text-slate-300">args_sha256: {String(a.args_sha256).slice(0, 20)}…</div>
            </div>
            {a.status === "pending" && (
              <div className="flex gap-2">
                <button
                  type="button"
                  onClick={() => decideMut.mutate({ id: a.id, approve: true })}
                  className="rounded bg-emerald-700 px-2.5 py-1 text-[11px] text-white"
                >
                  Approve
                </button>
                <button
                  type="button"
                  onClick={() => decideMut.mutate({ id: a.id, approve: false })}
                  className="rounded bg-rose-700 px-2.5 py-1 text-[11px] text-white"
                >
                  Reject
                </button>
              </div>
            )}
          </div>
        ))}
      </div>
    </div>
  );
}

export function RecoveryPage() {
  const { data } = useQuery({
    queryKey: ["recovery"],
    queryFn: () => apiFetch<{ attention_tasks: any[]; compensations: any[] }>("/api/v1/recovery/summary"),
  });
  return (
    <div>
      <PageHeader title="Recovery & Compensation" desc="Failed/uncertain tasks, saga compensation ledger, and explicit reconciliation." />
      <div className="grid gap-4 lg:grid-cols-2">
        <div className="rounded border border-slate-800 bg-slate-900 p-3 text-xs">
          <h2 className="mb-2 font-semibold uppercase tracking-wider text-slate-400">Attention Tasks</h2>
          {(data?.attention_tasks || []).length === 0 ? <div className="text-slate-300">None.</div> : (
            (data?.attention_tasks || []).map((t) => (
              <div key={`${t.execution_id}-${t.node_id}`} className="flex justify-between border-t border-slate-800 py-1.5 font-mono text-[11px]">
                <span>{t.node_id}</span>
                <StatusBadge state={t.state} />
              </div>
            ))
          )}
        </div>
        <div className="rounded border border-slate-800 bg-slate-900 p-3 text-xs">
          <h2 className="mb-2 font-semibold uppercase tracking-wider text-slate-400">Compensation Ledger</h2>
          {(data?.compensations || []).map((c) => (
            <div key={c.id} className="flex justify-between border-t border-slate-800 py-1.5 font-mono text-[11px]">
              <span>#{c.commit_seq} {c.compensation_action}</span>
              <span>{c.status}</span>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

export function ToolsPage() {
  const { data: tools } = useQuery({
    queryKey: ["tools"],
    queryFn: () => apiFetch<{ items: any[] }>("/api/v1/tools"),
  });
  const { data: models } = useQuery({
    queryKey: ["models"],
    queryFn: () => apiFetch<{ items: any[] }>("/api/v1/models"),
  });
  return (
    <div>
      <PageHeader title="Tool Registry & Models" desc="Versioned zero-trust tool metadata fingerprints and verified local LLM catalog." />
      <div className="mb-5 grid gap-2 md:grid-cols-2">
        {(tools?.items || []).map((t) => (
          <div key={t.name} className="rounded border border-slate-800 bg-slate-900 p-3 text-xs">
            <div className="font-mono font-semibold">{t.name} v{t.version}</div>
            <div className="text-slate-400">{t.description}</div>
            <div className="mt-1 font-mono text-[10px] text-slate-300">
              {t.side_effect_class} | approval={String(t.requires_approval)} | fp={String(t.fingerprint).slice(0, 12)}
            </div>
          </div>
        ))}
      </div>
      <h2 className="mb-2 text-xs font-semibold uppercase tracking-wider text-slate-400">Local Models</h2>
      <div className="grid gap-2 md:grid-cols-2">
        {(models?.items || []).map((m) => (
          <div key={m.model} className="rounded border border-slate-800 bg-slate-900 p-3 font-mono text-[11px]">
            {m.model} — {m.estimated_vram_gb} GiB VRAM | tools={String(m.tool_calling)} | structured={String(m.structured_output)}
          </div>
        ))}
      </div>
    </div>
  );
}

export function BenchmarksPage() {
  const { data } = useQuery({
    queryKey: ["benchmarks"],
    queryFn: () => apiFetch<{ suites: { suite: string; records: Record<string, any>[] }[] }>("/api/v1/benchmarks"),
  });
  const fair = data?.suites.find((s) => s.suite === "phase4_fair_policies")?.records || [];
  const abl = data?.suites.find((s) => s.suite === "phase4_ablations")?.records || [];
  const chartData = fair.filter((r) => r.latency_tier_ms === 1500 && r.conflict_prob === 0.05);
  return (
    <div>
      <PageHeader title="Benchmarks & Research" desc="Real JSONL artifacts from benchmarks/raw/ (no hardcoded metrics). Modeled E2E rows are explicitly labeled separately from measured runtime trials." />
      <div className="mb-3 flex gap-2">
        <button
          type="button"
          onClick={() => downloadCsv("phase4_fair_policies.csv", fair)}
          className="rounded border border-slate-700 px-2.5 py-1 text-xs"
        >
          Export CSV (formula-safe)
        </button>
      </div>
      {chartData.length > 0 && (
        <div className="mb-4 h-72 rounded border border-slate-800 bg-slate-900 p-3">
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={chartData}>
              <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
              <XAxis dataKey="policy" stroke="#94a3b8" fontSize={11} />
              <YAxis stroke="#94a3b8" fontSize={11} />
              <Tooltip />
              <Legend />
              <Bar dataKey="modeled_e2e_ms" fill="#0284c7" name="Modeled E2E (ms)" />
              <Bar dataKey="mean_wasted_cost" fill="#f97316" name="Wasted Cost" />
            </BarChart>
          </ResponsiveContainer>
        </div>
      )}
      {abl.length > 0 && (
        <div className="overflow-x-auto rounded border border-slate-800">
          <table className="w-full text-left font-mono text-[11px]">
            <thead className="bg-slate-900 text-slate-400">
              <tr><th className="p-2">Ablation Variant</th><th className="p-2">Admitted</th><th className="p-2">Wasted Cost</th><th className="p-2">Modeled E2E (ms)</th></tr>
            </thead>
            <tbody className="divide-y divide-slate-800">
              {abl.map((r) => (
                <tr key={r.variant}><td className="p-2">{r.variant}</td><td className="p-2">{r.mean_admitted_branches}</td><td className="p-2">{r.mean_wasted_cost}</td><td className="p-2">{r.modeled_e2e_ms}</td></tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

export function ObservabilityPage() {
  const { data: metrics } = useQuery({
    queryKey: ["metrics"],
    queryFn: () => apiFetch<string>("/metrics"),
  });
  const { data: workers } = useQuery({
    queryKey: ["workers"],
    queryFn: () => apiFetch<{ items: any[] }>("/api/v1/workers"),
  });
  return (
    <div>
      <PageHeader title="Observability" desc="Prometheus /metrics exposition and live worker lease heartbeats." />
      <pre className="mb-4 max-h-60 overflow-auto rounded border border-slate-800 bg-slate-950 p-3 font-mono text-[11px] text-emerald-300">
        {metrics || "Loading metrics…"}
      </pre>
      <div className="rounded border border-slate-800 bg-slate-900 p-3 font-mono text-xs">
        Workers tracked: {(workers?.items || []).length}
      </div>
    </div>
  );
}

export function AuditPage() {
  const { data } = useQuery({
    queryKey: ["audit"],
    queryFn: () => apiFetch<{ items: any[] }>("/api/v1/audit"),
  });
  return (
    <div>
      <PageHeader title="Audit Logs" desc="Append-only immutable tenant-scoped security & governance events." />
      <div className="overflow-x-auto rounded border border-slate-800">
        <table className="w-full text-left font-mono text-[11px]">
          <thead className="bg-slate-900 text-slate-400">
            <tr><th className="p-2">Action</th><th className="p-2">Actor Role</th><th className="p-2">Decision</th><th className="p-2">Time</th></tr>
          </thead>
          <tbody className="divide-y divide-slate-800">
            {(data?.items || []).map((r) => (
              <tr key={r.id}><td className="p-2">{r.action}</td><td className="p-2">{r.actor_role}</td><td className="p-2">{r.decision}</td><td className="p-2 text-slate-400">{r.created_at}</td></tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

export function SettingsPage() {
  const { data } = useQuery({
    queryKey: ["settings"],
    queryFn: () => apiFetch<Record<string, unknown>>("/api/v1/settings/runtime"),
  });
  return (
    <div>
      <PageHeader title="Settings & Administration" desc="Server-enforced non-secret runtime policy settings (raw credentials never exposed)." />
      <div className="grid gap-2 md:grid-cols-2">
        {Object.entries(data || {}).map(([k, v]) => (
          <div key={k} className="flex justify-between rounded border border-slate-800 bg-slate-900 px-3 py-2 font-mono text-xs">
            <span className="text-slate-400">{k}</span>
            <span>{String(v)}</span>
          </div>
        ))}
      </div>
    </div>
  );
}
