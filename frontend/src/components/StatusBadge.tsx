import {
  AlertTriangle,
  Ban,
  CheckCircle2,
  CircleDashed,
  Clock,
  GitBranch,
  Play,
  RotateCcw,
  ShieldCheck,
  Undo2,
  XCircle,
} from "lucide-react";

const STATE_META: Record<string, { label: string; cls: string; Icon: typeof Clock }> = {
  pending: { label: "Pending", cls: "bg-slate-800 text-slate-300 border-slate-700", Icon: Clock },
  ready: { label: "Ready", cls: "bg-sky-950 text-sky-300 border-sky-800", Icon: CircleDashed },
  running: { label: "Running", cls: "bg-blue-950 text-blue-300 border-blue-700", Icon: Play },
  speculative: {
    label: "Speculative",
    cls: "bg-violet-950 text-violet-300 border-violet-700",
    Icon: GitBranch,
  },
  validated: {
    label: "Validated",
    cls: "bg-cyan-950 text-cyan-300 border-cyan-700",
    Icon: ShieldCheck,
  },
  committed: {
    label: "Committed",
    cls: "bg-emerald-950 text-emerald-300 border-emerald-700",
    Icon: CheckCircle2,
  },
  failed: { label: "Failed", cls: "bg-rose-950 text-rose-300 border-rose-700", Icon: XCircle },
  compensating: {
    label: "Compensating",
    cls: "bg-amber-950 text-amber-300 border-amber-700",
    Icon: RotateCcw,
  },
  compensated: {
    label: "Compensated",
    cls: "bg-teal-950 text-teal-300 border-teal-700",
    Icon: Undo2,
  },
  uncertain: {
    label: "Uncertain",
    cls: "bg-orange-950 text-orange-300 border-orange-600",
    Icon: AlertTriangle,
  },
  cancelled: {
    label: "Cancelled",
    cls: "bg-zinc-900 text-zinc-400 border-zinc-700",
    Icon: Ban,
  },
};

export function StatusBadge({ state }: { state: string }) {
  const meta = STATE_META[state.toLowerCase()] || {
    label: state,
    cls: "bg-slate-800 text-slate-300 border-slate-700",
    Icon: Clock,
  };
  const Icon = meta.Icon;
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded border px-2 py-0.5 font-mono text-[11px] font-medium ${meta.cls}`}
    >
      <Icon className="h-3 w-3" aria-hidden="true" />
      <span>{meta.label}</span>
    </span>
  );
}
