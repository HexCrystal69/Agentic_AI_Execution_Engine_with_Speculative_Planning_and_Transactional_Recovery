import {
  Background,
  Controls,
  MiniMap,
  ReactFlow,
  type Edge,
  type Node,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";

export interface DagNodeItem {
  node_id: string;
  tool_name?: string | null;
  side_effect_class?: string;
  dependencies?: string[];
  state?: string;
}

export function DagViewer({ nodes: rawNodes }: { nodes: DagNodeItem[] }) {
  const flowNodes: Node[] = rawNodes.map((n, idx) => ({
    id: n.node_id,
    position: { x: (idx % 4) * 210, y: Math.floor(idx / 4) * 110 },
    data: {
      label: `${n.node_id}${n.tool_name ? ` (${n.tool_name})` : ""}${n.state ? ` [${n.state}]` : ""}`,
    },
    style: {
      background: "#0f172a",
      color: "#e2e8f0",
      border: "1px solid #334155",
      fontFamily: "IBM Plex Mono, monospace",
      fontSize: "11px",
      padding: "8px 10px",
    },
  }));

  const flowEdges: Edge[] = [];
  for (const n of rawNodes) {
    for (const dep of n.dependencies || []) {
      flowEdges.push({
        id: `${dep}->${n.node_id}`,
        source: dep,
        target: n.node_id,
        animated: n.state === "running" || n.state === "speculative",
      });
    }
  }

  return (
    <div className="space-y-2">
      <div className="h-72 w-full rounded border border-slate-800 bg-slate-950" aria-label="Interactive DAG visualization">
        <ReactFlow nodes={flowNodes} edges={flowEdges} fitView>
          <Background />
          <Controls />
          <MiniMap />
        </ReactFlow>
      </div>
      {/* Accessible textual alternative for screen readers and keyboard-only users */}
      <details className="rounded border border-slate-800 bg-slate-900/50 px-3 py-2 text-xs text-slate-300">
        <summary className="cursor-pointer font-mono text-[11px] uppercase tracking-wider text-slate-400">
          Accessible DAG Node List ({rawNodes.length} nodes)
        </summary>
        <ul className="mt-2 space-y-1 font-mono text-[11px]">
          {rawNodes.map((n) => (
            <li key={n.node_id}>
              {n.node_id} — tool: {n.tool_name || "none"}, side-effect: {n.side_effect_class || "read_only"}, depends on:{" "}
              {(n.dependencies || []).join(", ") || "none"}
            </li>
          ))}
        </ul>
      </details>
    </div>
  );
}
