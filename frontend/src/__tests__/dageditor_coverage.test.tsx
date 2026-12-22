import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { DagEditor } from "../components/DagEditor";

describe("DagEditor uncovered branches (export, import guards, errors, controls)", () => {
  beforeEach(() => {
    vi.stubGlobal("fetch", vi.fn());
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("exports JSON, changes selects, and surfaces validate/save backend errors", async () => {
    const createObj = vi.fn(() => "blob:dag");
    const revokeObj = vi.fn();
    vi.stubGlobal("URL", { createObjectURL: createObj, revokeObjectURL: revokeObj });
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});

    vi.mocked(fetch).mockImplementation(
      async () =>
        new Response(JSON.stringify({ detail: "server rejected dag" }), {
          status: 422,
          headers: { "Content-Type": "application/json" },
        })
    );

    render(<DagEditor onSaved={vi.fn()} />);

    fireEvent.change(screen.getByLabelText("Workflow Name"), { target: { value: "my_dag" } });
    fireEvent.change(screen.getByLabelText("Tool"), { target: { value: "research.local_corpus" } });
    fireEvent.change(screen.getByLabelText("Side Effect"), {
      target: { value: "sandboxed_simulated" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Add Node" }));

    fireEvent.click(screen.getByRole("button", { name: "Export JSON" }));
    expect(createObj).toHaveBeenCalledOnce();
    expect(clickSpy).toHaveBeenCalledOnce();
    expect(revokeObj).toHaveBeenCalledWith("blob:dag");

    fireEvent.click(screen.getByRole("button", { name: "Validate" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/server rejected dag/i);

    fireEvent.click(screen.getByRole("button", { name: "Save Version" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/server rejected dag/i);
  });

  it("rejects oversized imports, missing nodes, invalid node IDs, and accepts valid import", async () => {
    render(<DagEditor onSaved={vi.fn()} />);
    const input = screen.getByLabelText(/Import JSON/i) as HTMLInputElement;

    const huge = new File(["x".repeat(262_145)], "huge.json", { type: "application/json" });
    fireEvent.change(input, { target: { files: [huge] } });
    expect(await screen.findByRole("alert")).toHaveTextContent(/exceeds 256 KB/i);

    const missing = new File([JSON.stringify({ workflow_name: "bad" })], "missing.json", {
      type: "application/json",
    });
    fireEvent.change(input, { target: { files: [missing] } });
    expect(await screen.findByRole("alert")).toHaveTextContent(/Missing non-empty nodes/i);

    const badId = new File(
      [JSON.stringify({ nodes: [{ node_id: "bad id!" }] })],
      "badid.json",
      { type: "application/json" }
    );
    fireEvent.change(input, { target: { files: [badId] } });
    expect(await screen.findByRole("alert")).toHaveTextContent(/Invalid node_id/i);

    const valid = new File(
      [
        JSON.stringify({
          workflow_name: "imported_ok",
          nodes: [
            { node_id: "n1", tool_name: "data.inspect_schema", dependencies: [] },
            { node_id: "n2", tool_name: "data.check_anomalies", dependencies: ["n1"] },
          ],
        }),
      ],
      "ok.json",
      { type: "application/json" }
    );
    fireEvent.change(input, { target: { files: [valid] } });
    await waitFor(() => {
      expect(screen.getByText(/Imported 2 nodes/i)).toBeInTheDocument();
    });
  });

  it("supports FileReader fallback when File.text is unavailable and ignores empty file", async () => {
    render(<DagEditor onSaved={vi.fn()} />);
    const input = screen.getByLabelText(/Import JSON/i) as HTMLInputElement;
    fireEvent.change(input, { target: { files: [] } });

    const blobLike = {
      name: "fallback.json",
      type: "application/json",
      text: undefined,
      __content: JSON.stringify({
        workflow_name: "fr_ok",
        nodes: [{ node_id: "fr_1" }],
      }),
    };
    const origFR = globalThis.FileReader;
    class MockFR {
      onload: (() => void) | null = null;
      result: string | null = null;
      readAsText(f: { __content: string }) {
        this.result = f.__content;
        this.onload?.();
      }
    }
    vi.stubGlobal("FileReader", MockFR);
    try {
      fireEvent.change(input, { target: { files: [blobLike] } });
      expect(await screen.findByText(/Imported 1 nodes/i)).toBeInTheDocument();
    } finally {
      vi.stubGlobal("FileReader", origFR);
    }
  });
});
