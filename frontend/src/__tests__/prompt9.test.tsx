import { afterEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ApiError, apiFetch, getAccessToken, setAccessToken } from "../lib/api";
import { AuthProvider, useAuth } from "../lib/auth";
import { DagEditor } from "../components/DagEditor";
import {
  ApprovalsPage,
  BenchmarksPage,
  ExecutionsPage,
  SettingsPage,
  WorkflowsPage,
} from "../pages/Pages";

function wrap(node: React.ReactNode) {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <AuthProvider>{node}</AuthProvider>
      </MemoryRouter>
    </QueryClientProvider>
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
  setAccessToken(null);
});

describe("AuthProvider RBAC & apiFetch zero-trust client", () => {
  it("enforces Bearer header injection, error parsing, and memory cleanup on logout", async () => {
    const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
      if (url === "/api/v1/auth/login") {
        return new Response(
          JSON.stringify({ access_token: "tok-mem", refresh_token: "ref-mem" }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      if (url === "/api/v1/auth/me") {
        const h = new Headers(init?.headers);
        expect(h.get("Authorization")).toBe("Bearer tok-mem");
        return new Response(
          JSON.stringify({
            user_id: "u1",
            tenant_id: "t1",
            role: "operator",
            email: "op@t.local",
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      if (url === "/api/v1/auth/logout") {
        return new Response("{}", { status: 200, headers: { "Content-Type": "application/json" } });
      }
      return new Response(JSON.stringify({ detail: "Forbidden." }), {
        status: 403,
        headers: { "Content-Type": "application/json" },
      });
    });
    vi.stubGlobal("fetch", fetchMock);

    function Probe() {
      const { session, login, logout, can } = useAuth();
      return (
        <div>
          <button onClick={() => void login("op@t.local", "pw")}>do-login</button>
          <button onClick={() => void logout()}>do-logout</button>
          <span data-testid="role">{session?.role ?? "anon"}</span>
          <span data-testid="write">{String(can("write"))}</span>
          <span data-testid="admin">{String(can("admin"))}</span>
          <span data-testid="approve">{String(can("approve"))}</span>
          <span data-testid="audit">{String(can("audit"))}</span>
        </div>
      );
    }

    wrap(<Probe />);
    fireEvent.click(screen.getByText("do-login"));
    await waitFor(() => expect(screen.getByTestId("role")).toHaveTextContent("operator"));
    expect(screen.getByTestId("write")).toHaveTextContent("true");
    expect(screen.getByTestId("admin")).toHaveTextContent("false");
    expect(screen.getByTestId("approve")).toHaveTextContent("false");
    expect(screen.getByTestId("audit")).toHaveTextContent("false");

    await expect(apiFetch("/api/v1/settings/runtime")).rejects.toThrow(ApiError);

    fireEvent.click(screen.getByText("do-logout"));
    await waitFor(() => expect(screen.getByTestId("role")).toHaveTextContent("anon"));
    expect(getAccessToken()).toBeNull();
  });
});

describe("Operational pages & 5-policy selection", () => {
  it("exposes all 5 execution policies in WorkflowsPage and triggers execution", async () => {
    const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
      if (url === "/api/v1/workflows") {
        return new Response(
          JSON.stringify({
            items: [{ id: "wf-1", name: "alpha", latest_version: 2, created_at: "2026-12-21" }],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      if (url === "/api/v1/executions" && init?.method === "POST") {
        const body = JSON.parse(String(init.body));
        expect(body.mode).toBe("speculative_adaptive");
        return new Response(JSON.stringify({ id: "ex-1" }), {
          status: 201,
          headers: { "Content-Type": "application/json" },
        });
      }
      return new Response("{}", { status: 200, headers: { "Content-Type": "application/json" } });
    });
    vi.stubGlobal("fetch", fetchMock);

    wrap(<WorkflowsPage />);
    const sel = await screen.findByLabelText(/Execution Policy/i);
    for (const p of [
      "sequential",
      "parallel",
      "speculative_fixed",
      "speculative_confidence",
      "speculative_adaptive",
    ]) {
      expect(screen.getByRole("option", { name: p })).toBeInTheDocument();
    }
    fireEvent.change(sel, { target: { value: "speculative_adaptive" } });
    fireEvent.click(await screen.findByRole("button", { name: "Run" }));
    await waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/v1/executions",
        expect.objectContaining({ method: "POST" })
      )
    );
  });

  it("renders ExecutionsPage SSE events via header-only fetch and triggers Cancel", async () => {
    setAccessToken("sse-tok");
    const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
      if (url === "/api/v1/executions") {
        return new Response(
          JSON.stringify({ items: [{ id: "exec-1234567890", mode: "speculative", status: "running" }] }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      if (url === "/api/v1/executions/exec-1234567890") {
        return new Response(
          JSON.stringify({
            id: "exec-1234567890",
            status: "running",
            tasks: [{ node_id: "n1", state: "speculative" }],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      if (url.endsWith("/stream")) {
        const h = new Headers(init?.headers);
        expect(h.get("Authorization")).toBe("Bearer sse-tok");
        expect(url).not.toContain("sse-tok");
        return new Response(
          'id: 1\nevent: execution_event\ndata: {"seq":1,"event_type":"commit.succeeded","node_id":"n1","to_state":"committed","payload":{},"created_at":"2026-12-21"}\n\n',
          { status: 200, headers: { "Content-Type": "text/event-stream" } }
        );
      }
      if (url.endsWith("/cancel")) {
        return new Response(JSON.stringify({ status: "cancelled" }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      return new Response("{}", { status: 200, headers: { "Content-Type": "application/json" } });
    });
    vi.stubGlobal("fetch", fetchMock);

    wrap(<ExecutionsPage />);
    fireEvent.click(await screen.findByText(/exec-123456789/i));
    expect(await screen.findByText(/commit\.succeeded/i)).toBeInTheDocument();
    fireEvent.click(await screen.findByRole("button", { name: "Cancel" }));
    await waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/v1/executions/exec-1234567890/cancel",
        expect.objectContaining({ method: "POST" })
      )
    );
  });

  it("renders ApprovalsPage, BenchmarksPage modeled label, and SettingsPage", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string) => {
        if (url === "/api/v1/approvals") {
          return new Response(
            JSON.stringify({
              items: [
                {
                  id: "ap-1",
                  tool_name: "data.transform_dataset",
                  node_id: "n1",
                  status: "pending",
                  args_sha256: "abcdef0123456789abcdef",
                },
              ],
            }),
            { status: 200, headers: { "Content-Type": "application/json" } }
          );
        }
        if (url === "/api/v1/benchmarks") {
          return new Response(JSON.stringify({ suites: [] }), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          });
        }
        if (url === "/api/v1/settings/runtime") {
          return new Response(JSON.stringify({ llm_provider: "disabled" }), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          });
        }
        return new Response("{}", { status: 200, headers: { "Content-Type": "application/json" } });
      })
    );
    wrap(<ApprovalsPage />);
    expect(await screen.findByText(/data\.transform_dataset/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Approve" })).toBeInTheDocument();

    wrap(<BenchmarksPage />);
    expect(screen.getByText(/Modeled E2E rows are explicitly labeled/i)).toBeInTheDocument();

    wrap(<SettingsPage />);
    expect(await screen.findByText("llm_provider")).toBeInTheDocument();
  });

  it("rejects malformed/cyclic JSON imports in DagEditor", async () => {
    const onSaved = vi.fn();
    render(<DagEditor onSaved={onSaved} />);
    const fileInput = screen.getByLabelText(/Import JSON/i) as HTMLInputElement;
    const cyclic = new File(
      [
        JSON.stringify({
          workflow_name: "bad",
          nodes: [
            { node_id: "a", tool_name: "data.inspect_schema", dependencies: ["b"] },
            { node_id: "b", tool_name: "data.inspect_schema", dependencies: ["a"] },
          ],
        }),
      ],
      "bad.json",
      { type: "application/json" }
    );
    fireEvent.change(fileInput, { target: { files: [cyclic] } });
    expect(await screen.findByRole("alert")).toHaveTextContent(/cycle/i);
  });
});
