import { afterEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { App } from "../App";
import { DagEditor } from "../components/DagEditor";
import { DagViewer } from "../components/DagViewer";
import { downloadCsv, setAccessToken } from "../lib/api";
import { AuthProvider } from "../lib/auth";
import {
  AuditPage,
  ObservabilityPage,
  OverviewPage,
  PlannerPage,
  RecoveryPage,
  SpeculationPage,
  ToolsPage,
} from "../pages/Pages";

function renderApp(node: React.ReactNode, initialPath = "/") {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[initialPath]}>
        <AuthProvider>{node}</AuthProvider>
      </MemoryRouter>
    </QueryClientProvider>
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
  setAccessToken(null);
});

describe("App shell, Layout RBAC & theme toggle", () => {
  it("renders LoginPage unauthenticated, signs in as admin, toggles theme & navigates", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string) => {
        if (url === "/api/v1/auth/login") {
          return new Response(JSON.stringify({ access_token: "a", refresh_token: "r" }), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          });
        }
        if (url === "/api/v1/auth/me") {
          return new Response(
            JSON.stringify({
              user_id: "u1",
              tenant_id: "t1",
              role: "admin",
              email: "adm@t.local",
            }),
            { status: 200, headers: { "Content-Type": "application/json" } }
          );
        }
        if (url === "/api/v1/overview") {
          return new Response(
            JSON.stringify({
              executions: { active: 1, completed: 2 },
              pending_approvals: 0,
              workers_online: 1,
              speculation: { active_branches: 0, committed_branches: 3, cancelled_branches: 1, conflicts: 0 },
              tasks: { uncertain: 0 },
              ollama_default_model: "qwen3:8b",
              recent_executions: [{ id: "abc123def456", mode: "speculative", status: "committed" }],
            }),
            { status: 200, headers: { "Content-Type": "application/json" } }
          );
        }
        if (url === "/health/ready") {
          return new Response(
            JSON.stringify({ dependencies: { postgres: "ok", redis: "ok", ollama: "disabled" } }),
            { status: 200, headers: { "Content-Type": "application/json" } }
          );
        }
        return new Response(JSON.stringify({ items: [] }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      })
    );

    renderApp(<App />);
    fireEvent.change(screen.getByLabelText(/Email/i), { target: { value: "adm@t.local" } });
    fireEvent.change(screen.getByLabelText(/Password/i), { target: { value: "Strong!1" } });
    fireEvent.click(screen.getByRole("button", { name: /Sign in/i }));

    expect(await screen.findByText("Skip to main content")).toBeInTheDocument();
    expect(screen.getByText("Audit Logs")).toBeInTheDocument();
    expect(screen.getByText("Settings")).toBeInTheDocument();
    expect(await screen.findByText(/abc123def456/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Toggle color theme/i }));
    fireEvent.click(screen.getByRole("button", { name: /Sign out/i }));
    expect(await screen.findByText(/Sign in to Control Plane/i)).toBeInTheDocument();
  });
});

describe("DagViewer, DagEditor actions & remaining operational pages", () => {
  it("renders accessible DagViewer text equivalent and DagEditor validate/save/delete", async () => {
    render(
      <DagViewer
        nodes={[
          { node_id: "n1", tool_name: "data.inspect_schema", state: "running" },
          { node_id: "n2", dependencies: ["n1"], state: "pending" },
        ]}
      />
    );
    expect(screen.getByText(/Accessible DAG Node List \(2 nodes\)/i)).toBeInTheDocument();
    expect(screen.getByText(/depends on: n1/i)).toBeInTheDocument();

    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string) => {
        if (url === "/api/v1/workflows/validate") {
          return new Response(
            JSON.stringify({ valid: true, topological_order: ["inspect_1"] }),
            { status: 200, headers: { "Content-Type": "application/json" } }
          );
        }
        return new Response(JSON.stringify({ id: "wf-12345678", latest_version: 1 }), {
          status: 201,
          headers: { "Content-Type": "application/json" },
        });
      })
    );
    const onSaved = vi.fn();
    render(<DagEditor onSaved={onSaved} />);
    fireEvent.click(screen.getByRole("button", { name: /^Validate$/i }));
    expect(await screen.findByText(/Backend validated/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Save Version/i }));
    await waitFor(() => expect(onSaved).toHaveBeenCalled());
    fireEvent.click(screen.getByLabelText(/Delete node inspect_1/i));
    expect(screen.queryByLabelText(/Delete node inspect_1/i)).not.toBeInTheDocument();
  });

  it("renders Overview, Planner, Speculation, Recovery, Tools, Observability & Audit", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string) => {
        if (url === "/api/v1/workflows/plan") {
          return new Response(
            JSON.stringify({
              accepted: true,
              total_tokens: 120,
              revisions: [{}],
              dag: { nodes: [{ node_id: "p1", tool_name: "data.inspect_schema", dependencies: [] }] },
            }),
            { status: 200, headers: { "Content-Type": "application/json" } }
          );
        }
        if (url === "/metrics") {
          return new Response("agent_engine_requests_total 5\n", {
            status: 200,
            headers: { "Content-Type": "text/plain" },
          });
        }
        if (url === "/api/v1/recovery/summary") {
          return new Response(
            JSON.stringify({
              attention_tasks: [{ execution_id: "e1", node_id: "fail_n", state: "uncertain" }],
              compensations: [{ id: "c1", commit_seq: 1, compensation_action: "undo", status: "pending" }],
            }),
            { status: 200, headers: { "Content-Type": "application/json" } }
          );
        }
        if (url === "/api/v1/tools") {
          return new Response(
            JSON.stringify({
              items: [
                {
                  name: "data.inspect_schema",
                  version: "1.0.0",
                  description: "Inspect schema",
                  side_effect_class: "read_only",
                  requires_approval: false,
                  fingerprint: "1234567890abcdef",
                },
              ],
            }),
            { status: 200, headers: { "Content-Type": "application/json" } }
          );
        }
        if (url === "/api/v1/models") {
          return new Response(
            JSON.stringify({
              items: [
                { model: "qwen3:8b", estimated_vram_gb: 10.68, tool_calling: true, structured_output: true },
              ],
            }),
            { status: 200, headers: { "Content-Type": "application/json" } }
          );
        }
        if (url === "/api/v1/audit") {
          return new Response(
            JSON.stringify({
              items: [{ id: "a1", action: "workflow.create", actor_role: "admin", decision: "allow", created_at: "t" }],
            }),
            { status: 200, headers: { "Content-Type": "application/json" } }
          );
        }
        return new Response(JSON.stringify({ items: [], speculation: { active_branches: 1 } }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      })
    );

    renderApp(<OverviewPage />);
    renderApp(<SpeculationPage />);
    renderApp(<RecoveryPage />);
    renderApp(<ToolsPage />);
    renderApp(<ObservabilityPage />);
    renderApp(<AuditPage />);
    renderApp(<PlannerPage />);

    expect(await screen.findByText(/fail_n/i)).toBeInTheDocument();
    expect(await screen.findByText(/data\.inspect_schema v1\.0\.0/i)).toBeInTheDocument();
    expect(await screen.findByText(/qwen3:8b/i)).toBeInTheDocument();
    expect(await screen.findByText(/agent_engine_requests_total 5/i)).toBeInTheDocument();
    expect(await screen.findByText(/workflow\.create/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Generate Validated Plan/i }));
    expect(await screen.findByText(/accepted=true/i)).toBeInTheDocument();

    // CSV download safe branch check (empty array no-op)
    downloadCsv("empty.csv", []);
  });
});
