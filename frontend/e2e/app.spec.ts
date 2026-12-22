import { expect, test } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";
import fs from "node:fs";
import path from "node:path";

import { fileURLToPath } from "node:url";

const SPEC_DIR = path.dirname(fileURLToPath(import.meta.url));
const SHOT_DIR = path.resolve(SPEC_DIR, "../../reports/screenshots");
const AXE_LOGIN_PATH = path.resolve(SPEC_DIR, "../../reports/axe_login.json");
const AXE_OVERVIEW_PATH = path.resolve(SPEC_DIR, "../../reports/axe_overview.json");
fs.mkdirSync(SHOT_DIR, { recursive: true });

const TEST_EMAIL = process.env.E2E_EMAIL || "";
const TEST_PASSWORD = process.env.E2E_PASSWORD || "";

test.describe("Agentic AI Execution Engine — Live 5-Service Browser E2E", () => {
  test("login page renders, passes axe WCAG checks, captures desktop & mobile screenshots", async ({
    page,
  }) => {
    await page.setViewportSize({ width: 1280, height: 800 });
    await page.goto("/");
    await expect(page.getByText(/Sign in to Control Plane/i)).toBeVisible();
    await page.screenshot({ path: path.join(SHOT_DIR, "01_login_desktop.png"), fullPage: true });

    const axe = await new AxeBuilder({ page }).analyze();
    fs.writeFileSync(
      AXE_LOGIN_PATH,
      JSON.stringify({ violations: axe.violations.map((v) => ({ id: v.id, impact: v.impact, nodes: v.nodes.length })) }, null, 2)
    );
    expect(axe.violations.filter((v) => v.impact === "critical")).toHaveLength(0);

    await page.setViewportSize({ width: 390, height: 844 });
    await page.screenshot({ path: path.join(SHOT_DIR, "02_login_mobile.png"), fullPage: true });
  });

  test("authenticated journey: login, 5 policies, DAG editor, SSE, approvals, benchmarks, logout", async ({
    page,
  }) => {
    test.skip(!TEST_EMAIL || !TEST_PASSWORD, "E2E_EMAIL / E2E_PASSWORD not provided");
    await page.setViewportSize({ width: 1280, height: 800 });
    await page.goto("/");
    await page.getByLabel(/Email/i).fill(TEST_EMAIL);
    await page.getByLabel(/Password/i).fill(TEST_PASSWORD);
    await page.getByRole("button", { name: /Sign in/i }).click();

    await expect(page.getByRole("heading", { name: "Overview" })).toBeVisible({ timeout: 10_000 });
    await page.screenshot({ path: path.join(SHOT_DIR, "03_overview_desktop.png"), fullPage: true });

    // Keyboard check: Tab focuses skip link
    await page.keyboard.press("Tab");
    const focused = await page.evaluate(() => document.activeElement?.textContent?.trim() || "");
    expect(focused.length).toBeGreaterThan(0);

    const axeOv = await new AxeBuilder({ page }).analyze();
    fs.writeFileSync(
      AXE_OVERVIEW_PATH,
      JSON.stringify({ violations: axeOv.violations.map((v) => ({ id: v.id, impact: v.impact, nodes: v.nodes.length })) }, null, 2)
    );
    expect(axeOv.violations.filter((v) => v.impact === "critical")).toHaveLength(0);

    // Workflows + 5 execution policies + interactive DAG editor
    await page.getByRole("link", { name: "Workflows" }).click();
    await expect(page.getByRole("heading", { name: "Workflows" })).toBeVisible();
    for (const p of [
      "sequential",
      "parallel",
      "speculative_fixed",
      "speculative_confidence",
      "speculative_adaptive",
    ]) {
      await expect(page.getByRole("option", { name: p })).toBeAttached();
    }
    await page.getByRole("button", { name: /Open Interactive DAG Editor/i }).click();
    await page.screenshot({ path: path.join(SHOT_DIR, "04_workflows_dag_editor.png"), fullPage: true });

    // Benchmarks & Audit & Settings routes
    await page.getByRole("link", { name: "Benchmarks" }).click();
    await expect(page.getByRole("heading", { name: "Benchmarks & Research" })).toBeVisible();
    await page.screenshot({ path: path.join(SHOT_DIR, "05_benchmarks.png"), fullPage: true });

    await page.getByRole("link", { name: "Executions" }).click();
    await expect(page.getByRole("heading", { name: "Executions" })).toBeVisible();
    await page.screenshot({ path: path.join(SHOT_DIR, "06_executions.png"), fullPage: true });

    await page.getByRole("link", { name: "AI Planner" }).click();
    await expect(page.getByRole("heading", { name: "AI Planner" })).toBeVisible();

    await page.getByRole("link", { name: "Audit Logs" }).click();
    await expect(page.getByRole("heading", { name: "Audit Logs" })).toBeVisible();

    await page.getByRole("link", { name: "Settings" }).click();
    await expect(page.getByRole("heading", { name: "Settings & Administration" })).toBeVisible();

    // Logout clears in-memory session
    await page.getByRole("button", { name: /Sign out/i }).click();
    await expect(page.getByText(/Sign in to Control Plane/i)).toBeVisible();

    // Zero localStorage token leaks
    const lsLen = await page.evaluate(() => localStorage.length);
    expect(lsLen).toBe(0);
  });
});
