import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AuthProvider } from "../lib/auth";
import { downloadCsv } from "../lib/api";
import { StatusBadge } from "../components/StatusBadge";
import { ExecutionsPage, PlannerPage } from "../pages/Pages";

function wrap(ui: React.ReactElement, route = "/") {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[route]}>
        <AuthProvider>{ui}</AuthProvider>
      </MemoryRouter>
    </QueryClientProvider>
  );
}

describe("Prompt 11 — PlannerPage fixture -> save -> start & ExecutionsPage output", () => {
  beforeEach(() => {
    vi.stubGlobal("fetch", vi.fn());
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("selects fixture, generates plan, saves workflow version, and starts saved version", async () => {
    const fetchMock = vi.mocked(fetch);
    fetchMock.mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/api/v1/workflows/plan")) {
        return new Response(
          JSON.stringify({
            accepted: true,
            provider: "ollama",
            model: "qwen3:8b",
            total_tokens: 300,
            dag_hash: "abcdef1234567890",
            revisions: [{ revision: 1 }],
            dag: {
              workflow_name: "inspect_fx",
              nodes: [
                {
                  node_id: "step_1",
                  tool_name: "data.inspect_schema",
                  side_effect_class: "read_only",
                  dependencies: [],
                },
              ],
            },
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      if (url.endsWith("/api/v1/workflows")) {
        return new Response(
          JSON.stringify({
            id: "wf-111",
            version_id: "wv-222",
            latest_version: 1,
            dag_hash: "abcdef1234567890",
          }),
          { status: 201, headers: { "Content-Type": "application/json" } }
        );
      }
      if (url.endsWith("/api/v1/executions")) {
        return new Response(
          JSON.stringify({
            id: "ex-333",
            workflow_version_id: "wv-222",
            status: "pending",
          }),
          { status: 201, headers: { "Content-Type": "application/json" } }
        );
      }
      return new Response(JSON.stringify({ items: [] }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    });

    wrap(<PlannerPage />, "/planner");
    fireEvent.change(screen.getByLabelText("Dataset Fixture"), {
      target: { value: "missing_d" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Generate Validated Plan/i }));
    expect(await screen.findByTestId("plan-meta")).toHaveTextContent("qwen3:8b");

    fireEvent.click(screen.getByRole("button", { name: /Save Plan as Workflow/i }));
    expect(await screen.findByTestId("saved-version-meta")).toHaveTextContent("wv-222");

    fireEvent.change(screen.getByLabelText("Run policy"), {
      target: { value: "parallel" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Start Saved Version/i }));
    await waitFor(() => {
      const execCall = fetchMock.mock.calls.find(([u]) => String(u).endsWith("/api/v1/executions"));
      expect(execCall).toBeDefined();
      const body = JSON.parse(String(execCall?.[1]?.body || "{}"));
      expect(body.workflow_version_id).toBe("wv-222");
      expect(body.mode).toBe("parallel");
      expect(body.root_input.rows).toHaveLength(4);
    });
  });

  it("surfaces planning failure cleanly via alert role", async () => {
    vi.mocked(fetch).mockResolvedValueOnce(
      new Response(JSON.stringify({ detail: "LLM provider unavailable" }), {
        status: 503,
        headers: { "Content-Type": "application/json" },
      })
    );
    wrap(<PlannerPage />, "/planner");
    fireEvent.click(screen.getByRole("button", { name: /Generate Validated Plan/i }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/unavailable/i);
  });

  it("loads execution from ?selected= query param and renders committed task output", async () => {
    vi.mocked(fetch).mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/stream")) {
        return new Response(
          'id: 1\nevent: execution_event\ndata: {"seq":1,"event_type":"execution.committed","to_state":"committed","payload":{},"created_at":"2026-12-22T00:00:00Z"}\n\n',
          { status: 200, headers: { "Content-Type": "text/event-stream" } }
        );
      }
      if (url.endsWith("/api/v1/executions/ex-99")) {
        return new Response(
          JSON.stringify({
            id: "ex-99",
            workflow_version_id: "wv-99",
            mode: "sequential",
            status: "committed",
            tasks: [
              {
                node_id: "step_1",
                state: "committed",
                output: {
                  gateway_decision: "allow",
                  result: { row_count: 4, missing_by_column: { amount: ["B"] } },
                },
              },
            ],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      return new Response(
        JSON.stringify({ items: [{ id: "ex-99", mode: "sequential", status: "committed" }] }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      );
    });

    wrap(<ExecutionsPage />, "/executions?selected=ex-99");
    expect(await screen.findByTestId("execution-version")).toHaveTextContent("wv-99");
    expect(await screen.findByTestId("task-output-step_1")).toHaveTextContent('"B"');
    expect(await screen.findByTestId("event-stream-list")).toHaveTextContent(
      "execution.committed"
    );
  });

  it("handles downloadCsv empty/populated and StatusBadge fallback safely", () => {
    const createObj = vi.fn(() => "blob:mock");
    const revokeObj = vi.fn();
    vi.stubGlobal("URL", { createObjectURL: createObj, revokeObjectURL: revokeObj });
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});

    downloadCsv("empty.csv", []);
    expect(createObj).not.toHaveBeenCalled();

    downloadCsv("bad/name?.csv", [{ col: "=1+1", num: 42 }]);
    expect(createObj).toHaveBeenCalledOnce();
    expect(clickSpy).toHaveBeenCalledOnce();
    expect(revokeObj).toHaveBeenCalledWith("blob:mock");

    render(<StatusBadge state={"custom_unknown_state" as never} />);
    expect(screen.getByText(/custom_unknown_state/i)).toBeInTheDocument();
  });
});
