import { useState, type ReactNode } from "react";
import { NavLink } from "react-router-dom";
import {
  Activity,
  BarChart3,
  CheckSquare,
  GitBranch,
  LayoutDashboard,
  LogOut,
  Moon,
  PlayCircle,
  RotateCcw,
  ScrollText,
  Settings,
  Sparkles,
  Sun,
  Workflow,
  Wrench,
} from "lucide-react";
import { useAuth } from "../lib/auth";

const NAV_ITEMS = [
  { to: "/", label: "Overview", Icon: LayoutDashboard },
  { to: "/workflows", label: "Workflows", Icon: Workflow },
  { to: "/planner", label: "AI Planner", Icon: Sparkles },
  { to: "/executions", label: "Executions", Icon: PlayCircle },
  { to: "/speculation", label: "Speculation", Icon: GitBranch },
  { to: "/approvals", label: "Approvals", Icon: CheckSquare },
  { to: "/recovery", label: "Recovery", Icon: RotateCcw },
  { to: "/tools", label: "Tool Registry", Icon: Wrench },
  { to: "/benchmarks", label: "Benchmarks", Icon: BarChart3 },
  { to: "/observability", label: "Observability", Icon: Activity },
  { to: "/audit", label: "Audit Logs", Icon: ScrollText, req: "audit" as const },
  { to: "/settings", label: "Settings", Icon: Settings, req: "admin" as const },
];

export function Layout({ children }: { children: ReactNode }) {
  const { session, logout, can } = useAuth();
  const [dark, setDark] = useState(true);

  function toggleTheme() {
    const next = !dark;
    setDark(next);
    document.documentElement.classList.toggle("dark", next);
  }

  return (
    <div className="flex min-h-screen bg-slate-50 text-slate-900 dark:bg-slate-950 dark:text-slate-100">
      <a href="#main-content" className="sr-only focus:not-sr-only focus:absolute focus:p-2">
        Skip to main content
      </a>
      <aside className="flex w-60 shrink-0 flex-col border-r border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900">
        <div className="border-b border-slate-200 px-4 py-3 dark:border-slate-800">
          <div className="font-mono text-xs font-semibold tracking-wider text-sky-600 dark:text-sky-400">
            AGENT ENGINE
          </div>
          <div className="text-[11px] text-slate-600 dark:text-slate-300">Speculative Control Plane</div>
        </div>
        <nav className="flex-1 space-y-0.5 overflow-y-auto p-2" aria-label="Primary navigation">
          {NAV_ITEMS.filter((i) => !i.req || can(i.req)).map(({ to, label, Icon }) => (
            <NavLink
              key={to}
              to={to}
              end={to === "/"}
              className={({ isActive }) =>
                `flex items-center gap-2.5 rounded px-2.5 py-1.5 text-sm transition ${
                  isActive
                    ? "bg-sky-100 font-medium text-sky-900 dark:bg-sky-950 dark:text-sky-200"
                    : "text-slate-700 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800"
                }`
              }
            >
              <Icon className="h-4 w-4" aria-hidden="true" />
              <span>{label}</span>
            </NavLink>
          ))}
        </nav>
        <div className="border-t border-slate-200 p-3 text-xs dark:border-slate-800">
          <div className="truncate font-mono text-[11px] text-slate-700 dark:text-slate-200">
            {session?.email}
          </div>
          <div className="mb-2 font-mono text-[10px] uppercase text-slate-600 dark:text-slate-300">
            role: {session?.role}
          </div>
          <div className="flex items-center justify-between gap-2">
            <button
              type="button"
              onClick={toggleTheme}
              aria-label={dark ? "Light theme" : "Dark theme"}
              className="inline-flex items-center gap-1 rounded border border-slate-300 px-2 py-1 text-[11px] text-slate-700 dark:border-slate-600 dark:text-slate-200"
            >
              {dark ? <Sun className="h-3 w-3" aria-hidden="true" /> : <Moon className="h-3 w-3" aria-hidden="true" />}
              {dark ? "Light" : "Dark"}
            </button>
            <button
              type="button"
              onClick={() => void logout()}
              className="inline-flex items-center gap-1 rounded border border-slate-300 px-2 py-1 text-[11px] text-slate-700 dark:border-slate-600 dark:text-slate-200"
            >
              <LogOut className="h-3 w-3" aria-hidden="true" />
              Sign out
            </button>
          </div>
        </div>
      </aside>
      <main id="main-content" className="min-w-0 flex-1 overflow-y-auto p-6">
        {children}
      </main>
    </div>
  );
}
