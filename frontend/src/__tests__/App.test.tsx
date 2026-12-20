import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { StatusBadge } from "../components/StatusBadge";
import { escapeCsvCell } from "../lib/api";

describe("Frontend security & accessible UI primitives", () => {
  it("neutralizes spreadsheet formula injection in CSV exports", () => {
    expect(escapeCsvCell("=CMD|' /C calc'!A0")).toBe(`"'=CMD|' /C calc'!A0"`);
    expect(escapeCsvCell("+1+1")).toBe(`"'+1+1"`);
    expect(escapeCsvCell("@SUM(A1)")).toBe(`"'@SUM(A1)"`);
    expect(escapeCsvCell('safe "val"')).toBe(`"safe ""val"""`);
  });

  it("renders accessible label text for all canonical execution states", () => {
    const states = [
      "pending",
      "ready",
      "running",
      "speculative",
      "validated",
      "committed",
      "failed",
      "compensating",
      "compensated",
      "uncertain",
      "cancelled",
    ];
    for (const s of states) {
      const { unmount } = render(<StatusBadge state={s} />);
      expect(screen.getByText(new RegExp(`^${s}$`, "i"))).toBeInTheDocument();
      unmount();
    }
  });
});
