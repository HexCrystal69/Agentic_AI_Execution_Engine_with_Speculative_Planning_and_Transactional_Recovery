import { useState } from "react";
import {
  Background,
  Controls,
  MiniMap,
  ReactFlow,
  type Connection,
  type Edge,
  type Node,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { apiFetch } from "../lib/api";

export interface EditableDagNode {
  node_id: string;
  tool_name: string;
  side_effect_class:
    | "read_only"
    | "sandboxed_simulated"
    | "local_db_mutation"
    | "reversible_external"
    | "irreversible_external";
  dependencies: string[];
}

export function hasCycle(nodes: EditableDagNode[]): boolean {
  const adj = new Map<string, string[]>();
  const valid = new Set(nodes.map((n) => n.node_id));
  for (const n of nodes) {
    adj.set(
      n.node_id,
      n.dependencies.filter((d) => valid.has(d))
    );
  }
  const state = new Map<string, number>(); // 0=unvisited, 1=visiting, 2=done
  const dfs = (u: string): boolean => {
    state.set(u, 1);
    for (const v of adj.get(u) || []) {
      const st = state.get(v) || 0;
      if (st === 1 || (st === 0 && dfs(v))) return true;
    }
    state.set(u, 2);
    return false;
  };
  for (const n of nodes) {
    if ((state.get(n.node_id) || 0) === 0 && dfs(n.node_id)) return true;
  }
  return false;
}

export function DagEditor({ onSaved }: { onSaved: () => void }) {
  const [workflowName, setWorkflowName] = useState("custom_dag");
  const [history, setHistory] = useState<EditableDagNode[][]>([
    [
      {
        node_id: "inspect_1",
        tool_name: "data.inspect_schema",
        side_effect_class: "read_only",
        dependencies: [],
      },
    ],
  ]);
  const [histIdx, setHistIdx] = useState(0);
  const [newNodeId, setNewNodeId] = useState("analyze_2");
  const [newTool, setNewTool] = useState("data.check_anomalies");
  const [newSideEffect, setNewSideEffect] =
    useState<EditableDagNode["side_effect_class"]>("read_only");
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [errMsg, setErrMsg] = useState<string | null>(null);

  const nodes = history[histIdx];

  function commitNodes(next: EditableDagNode[]) {
    const sliced = history.slice(0, histIdx + 1);
    sliced.push(next);
    setHistory(sliced);
    setHistIdx(sliced.length - 1);
  }

  function addNode() {
    const id = newNodeId.trim();
    if (!/^[a-zA-Z0-9_-]{1,64}$/.test(id)) {
      setErrMsg("Node ID must match [a-zA-Z0-9_-]{1,64}.");
      return;
    }
    if (nodes.some((n) => n.node_id === id)) {
      setErrMsg(`Duplicate node ID '${id}'.`);
      return;
    }
    setErrMsg(null);
    commitNodes([
      ...nodes,
      { node_id: id, tool_name: newTool, side_effect_class: newSideEffect, dependencies: [] },
    ]);
    setNewNodeId(`step_${nodes.length + 2}`);
  }

  function deleteNode(id: string) {
    commitNodes(
      nodes
        .filter((n) => n.node_id !== id)
        .map((n) => ({ ...n, dependencies: n.dependencies.filter((d) => d !== id) }))
    );
  }

  function onConnect(conn: Connection) {
    if (!conn.source || !conn.target || conn.source === conn.target) return;
    const next = nodes.map((n) =>
      n.node_id === conn.target && !n.dependencies.includes(conn.source!)
        ? { ...n, dependencies: [...n.dependencies, conn.source!] }
        : n
    );
    if (hasCycle(next)) {
      setErrMsg("Edge rejected: creates a cycle in the DAG.");
      return;
    }
    setErrMsg(null);
    commitNodes(next);
  }

  async function validateBackend() {
    setErrMsg(null);
    setStatusMsg(null);
    try {
      const res = await apiFetch<{ valid: boolean; topological_order: string[] }>(
        "/api/v1/workflows/validate",
        { method: "POST", body: JSON.stringify({ workflow_name: workflowName, nodes }) }
      );
      setStatusMsg(`Backend validated: order = ${res.topological_order.join(" → ")}`);
    } catch (e) {
      setErrMsg(e instanceof Error ? e.message : "Validation failed");
    }
  }

  async function saveWorkflow() {
    setErrMsg(null);
    setStatusMsg(null);
    try {
      const res = await apiFetch<{ id: string; latest_version: number }>("/api/v1/workflows", {
        method: "POST",
        body: JSON.stringify({
          name: workflowName,
          description: "Created via interactive DAG editor",
          dag: { workflow_name: workflowName, nodes },
        }),
      });
      setStatusMsg(`Saved workflow ${res.id.slice(0, 8)} (v${res.latest_version}).`);
      onSaved();
    } catch (e) {
      setErrMsg(e instanceof Error ? e.message : "Save failed");
    }
  }

  function exportJson() {
    const blob = new Blob([JSON.stringify({ workflow_name: workflowName, nodes }, null, 2)], {
      type: "application/json",
    });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${workflowName.replace(/[^a-zA-Z0-9_-]/g, "_")}.json`;
    a.click();
    URL.revokeObjectURL(url);
  }

  function importJson(text: string) {
    if (text.length > 262_144) {
      setErrMsg("Import rejected: payload exceeds 256 KB.");
      return;
    }
    try {
      const parsed = JSON.parse(text) as { workflow_name?: string; nodes?: unknown[] };
      if (!Array.isArray(parsed.nodes) || parsed.nodes.length === 0) {
        throw new Error("Missing non-empty nodes array.");
      }
      const clean: EditableDagNode[] = parsed.nodes.map((raw) => {
        const obj = raw as Record<string, unknown>;
        const nid = String(obj.node_id || "").trim();
        if (!/^[a-zA-Z0-9_-]{1,64}$/.test(nid)) throw new Error(`Invalid node_id: ${nid}`);
        return {
          node_id: nid,
          tool_name: String(obj.tool_name || "data.inspect_schema"),
          side_effect_class: (String(obj.side_effect_class || "read_only") as EditableDagNode["side_effect_class"]),
          dependencies: Array.isArray(obj.dependencies)
            ? obj.dependencies.map((d) => String(d))
            : [],
        };
      });
      if (hasCycle(clean)) throw new Error("Imported DAG contains a cycle.");
      if (parsed.workflow_name) setWorkflowName(String(parsed.workflow_name).slice(0, 128));
      setErrMsg(null);
      commitNodes(clean);
      setStatusMsg(`Imported ${clean.length} nodes (run backend validate before saving).`);
    } catch (e) {
      setErrMsg(e instanceof Error ? e.message : "Invalid workflow JSON");
    }
  }

  const flowNodes: Node[] = nodes.map((n, i) => ({
    id: n.node_id,
    position: { x: (i % 3) * 230, y: Math.floor(i / 3) * 110 },
    data: { label: `${n.node_id}\n${n.tool_name}` },
    style: {
      background: "#0f172a",
      color: "#e2e8f0",
      border: "1px solid #334155",
      fontFamily: "IBM Plex Mono, monospace",
      fontSize: "11px",
      padding: "8px 10px",
    },
  }));
  const flowEdges: Edge[] = nodes.flatMap((n) =>
    n.dependencies.map((d) => ({ id: `${d}->${n.node_id}`, source: d, target: n.node_id }))
  );

  return (
    <div className="space-y-3 rounded border border-slate-800 bg-slate-900 p-4">
      <div className="flex flex-wrap items-end gap-2 text-xs">
        <label>
          Workflow Name
          <input
            value={workflowName}
            onChange={(e) => setWorkflowName(e.target.value)}
            className="mt-1 block rounded border border-slate-700 bg-slate-950 px-2 py-1 font-mono"
          />
        </label>
        <label>
          New Node ID
          <input
            value={newNodeId}
            onChange={(e) => setNewNodeId(e.target.value)}
            className="mt-1 block w-32 rounded border border-slate-700 bg-slate-950 px-2 py-1 font-mono"
          />
        </label>
        <label>
          Tool
          <select
            value={newTool}
            onChange={(e) => setNewTool(e.target.value)}
            className="mt-1 block rounded border border-slate-700 bg-slate-950 px-2 py-1 font-mono"
          >
            <option value="data.inspect_schema">data.inspect_schema</option>
            <option value="data.check_anomalies">data.check_anomalies</option>
            <option value="research.local_corpus">research.local_corpus</option>
            <option value="data.transform_dataset">data.transform_dataset</option>
          </select>
        </label>
        <label>
          Side Effect
          <select
            value={newSideEffect}
            onChange={(e) => setNewSideEffect(e.target.value as EditableDagNode["side_effect_class"])}
            className="mt-1 block rounded border border-slate-700 bg-slate-950 px-2 py-1 font-mono"
          >
            <option value="read_only">read_only</option>
            <option value="sandboxed_simulated">sandboxed_simulated</option>
            <option value="local_db_mutation">local_db_mutation</option>
            <option value="reversible_external">reversible_external</option>
            <option value="irreversible_external">irreversible_external</option>
          </select>
        </label>
        <button type="button" onClick={addNode} className="rounded bg-sky-700 px-2.5 py-1.5 text-white">
          Add Node
        </button>
        <button
          type="button"
          disabled={histIdx === 0}
          onClick={() => setHistIdx((i) => Math.max(0, i - 1))}
          className="rounded border border-slate-700 px-2 py-1.5 disabled:opacity-40"
        >
          Undo
        </button>
        <button
          type="button"
          disabled={histIdx >= history.length - 1}
          onClick={() => setHistIdx((i) => Math.min(history.length - 1, i + 1))}
          className="rounded border border-slate-700 px-2 py-1.5 disabled:opacity-40"
        >
          Redo
        </button>
        <button type="button" onClick={() => void validateBackend()} className="rounded border border-sky-700 px-2.5 py-1.5 text-sky-300">
          Validate
        </button>
        <button type="button" onClick={() => void saveWorkflow()} className="rounded bg-emerald-700 px-2.5 py-1.5 text-white">
          Save Version
        </button>
        <button type="button" onClick={exportJson} className="rounded border border-slate-700 px-2 py-1.5">
          Export JSON
        </button>
        <label className="cursor-pointer rounded border border-slate-700 px-2 py-1.5">
          Import JSON
          <input
            type="file"
            accept="application/json"
            className="sr-only"
            onChange={(e) => {
              const file = e.target.files?.[0];
              if (!file) return;
              if (typeof file.text === "function") {
                void file.text().then(importJson);
              } else {
                const reader = new FileReader();
                reader.onload = () => importJson(String(reader.result ?? ""));
                reader.readAsText(file);
              }
            }}
          />
        </label>
      </div>
      {errMsg && <div role="alert" className="rounded border border-rose-800 bg-rose-950/60 p-2 text-xs text-rose-200">{errMsg}</div>}
      {statusMsg && <div className="rounded border border-emerald-800 bg-emerald-950/60 p-2 text-xs text-emerald-200">{statusMsg}</div>}
      <div className="h-64 w-full rounded border border-slate-800 bg-slate-950" aria-label="Interactive workflow DAG editor">
        <ReactFlow
          nodes={flowNodes}
          edges={flowEdges}
          onConnect={(c) => onConnect(c)}
          fitView
        >
          <Background />
          <Controls />
          <MiniMap />
        </ReactFlow>
      </div>
      <div className="flex flex-wrap gap-1.5 font-mono text-[11px]">
        {nodes.map((n) => (
          <span key={n.node_id} className="inline-flex items-center gap-1 rounded border border-slate-700 px-2 py-0.5">
            {n.node_id}
            <button
              type="button"
              aria-label={`Delete node ${n.node_id}`}
              onClick={() => deleteNode(n.node_id)}
              className="text-rose-400 hover:text-rose-300"
            >
              ×
            </button>
          </span>
        ))}
      </div>
    </div>
  );
}
