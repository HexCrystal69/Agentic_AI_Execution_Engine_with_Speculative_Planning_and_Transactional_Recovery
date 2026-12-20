import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { DagEditor, hasCycle } from "../components/DagEditor";
import { escapeCsvCell, setAccessToken } from "../lib/api";
import { mergeOrderedEvents, parseSseChunk } from "../lib/sse";
import { AuthProvider } from "../lib/auth";
import { LoginPage } from "../pages/Pages";

describe("DAG Editor & cycle detection", () => {
  it("detects acyclic graphs, self-loops, and multi-node cycles", () => {
    expect(
      hasCycle([
        { node_id: "a", tool_name: "t", side_effect_class: "read_only", dependencies: [] },
        { node_id: "b", tool_name: "t", side_effect_class: "read_only", dependencies: ["a"] },
      ])
    ).toBe(false);
    expect(
      hasCycle([
        { node_id: "a", tool_name: "t", side_effect_class: "read_only", dependencies: ["b"] },
        { node_id: "b", tool_name: "t", side_effect_class: "read_only", dependencies: ["a"] },
      ])
    ).toBe(true);
    expect(
      hasCycle([
        { node_id: "a", tool_name: "t", side_effect_class: "read_only", dependencies: ["a"] },
      ])
    ).toBe(true);
  });

  it("rejects duplicate and invalid node IDs and supports undo/redo", () => {
    const onSaved = vi.fn();
    render(<DagEditor onSaved={onSaved} />);
    const input = screen.getByLabelText(/New Node ID/i);
    fireEvent.change(input, { target: { value: "bad id!" } });
    fireEvent.click(screen.getByRole("button", { name: /Add Node/i }));
    expect(screen.getByRole("alert")).toHaveTextContent(/Node ID must match/i);

    fireEvent.change(input, { target: { value: "inspect_1" } });
    fireEvent.click(screen.getByRole("button", { name: /Add Node/i }));
    expect(screen.getByRole("alert")).toHaveTextContent(/Duplicate node ID/i);

    fireEvent.change(input, { target: { value: "step_2" } });
    fireEvent.click(screen.getByRole("button", { name: /Add Node/i }));
    expect(screen.getByLabelText(/Delete node step_2/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Undo/i }));
    expect(screen.queryByLabelText(/Delete node step_2/i)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Redo/i }));
    expect(screen.getByLabelText(/Delete node step_2/i)).toBeInTheDocument();
  });
});

describe("Authenticated SSE parser & bounded ordering buffer", () => {
  it("parses events, ignores heartbeats and malformed payloads, deduplicates & bounds", () => {
    const chunk = [
      ": heartbeat",
      'id: 5\nevent: execution_event\ndata: {"seq":5,"event_type":"b","payload":{},"created_at":"2026-01-01"}',
      "id: 2\nevent: execution_event\ndata: {bad-json",
      'id: 3\nevent: execution_event\ndata: {"seq":3,"event_type":"a","payload":{},"created_at":"2026-01-01"}',
    ].join("\n\n");
    const parsed = parseSseChunk(chunk);
    expect(parsed.events.length).toBe(2);
    expect(parsed.lastId).toBe(5);

    const merged = mergeOrderedEvents(
      [
        { seq: 1, event_type: "old", payload: {}, created_at: "t" },
        { seq: 3, event_type: "dup", payload: {}, created_at: "t" },
      ],
      parsed.events,
      2
    );
    expect(merged.map((e) => e.seq)).toEqual([3, 5]);
    expect(merged[0].event_type).toBe("a");
  });
});

describe("Auth & security invariants", () => {
  it("keeps tokens in memory only and never writes localStorage", () => {
    localStorage.clear();
    setAccessToken("mem-only-token");
    expect(localStorage.length).toBe(0);
    setAccessToken(null);
  });

  it("renders LoginPage error feedback cleanly", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response(JSON.stringify({ detail: "Invalid credentials." }), { status: 401, headers: { "Content-Type": "application/json" } }))
    );
    const qc = new QueryClient();
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <AuthProvider>
            <LoginPage />
          </AuthProvider>
        </MemoryRouter>
      </QueryClientProvider>
    );
    fireEvent.change(screen.getByLabelText(/Email/i), { target: { value: "a@b.test" } });
    fireEvent.change(screen.getByLabelText(/Password/i), { target: { value: "wrongpass" } });
    fireEvent.click(screen.getByRole("button", { name: /Sign in/i }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/Invalid credentials/i);
    vi.unstubAllGlobals();
  });

  it("neutralizes all spreadsheet formula prefixes", () => {
    for (const p of ["=", "+", "-", "@", "\t", "\r"]) {
      expect(escapeCsvCell(`${p}x`).startsWith(`"'${p}`)).toBe(true);
    }
  });
});
