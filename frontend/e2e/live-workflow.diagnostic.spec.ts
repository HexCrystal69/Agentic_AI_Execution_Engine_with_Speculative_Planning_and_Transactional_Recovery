import { expect, test } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";

import { fileURLToPath } from "node:url";

const SPEC_DIR = path.dirname(fileURLToPath(import.meta.url));
const REPORT_PATH = path.resolve(SPEC_DIR, "../../reports/prompt11_diagnostic_before_fix.json");
const TEST_EMAIL = process.env.E2E_EMAIL || "";
const TEST_PASSWORD = process.env.E2E_PASSWORD || "";

test("diagnostic: live browser request from sign-in through plan -> workflow -> execution -> worker -> SSE", async ({
  page,
}) => {
  test.skip(!TEST_EMAIL || !TEST_PASSWORD, "E2E_EMAIL / E2E_PASSWORD not provided");
  const record: Record<string, unknown> = {
    timestamp: new Date().toISOString(),
    stage_reached: "init",
    first_broken_link: null,
    http_events: [] as unknown[],
  };
  const events: unknown[] = [];
  page.on("response", async (res) => {
    const url = res.url();
    if (url.includes("/api/") || url.includes("/health/")) {
      let snippet = "";
      try {
        snippet = (await res.text()).slice(0, 400);
      } catch {
        snippet = "<unreadable>";
      }
      events.push({ method: res.request().method(), url, status: res.status(), body_snippet: snippet });
    }
  });

  try {
    await page.setViewportSize({ width: 1280, height: 800 });
    await page.goto("/");
    await page.getByLabel(/Email/i).fill(TEST_EMAIL);
    await page.getByLabel(/Password/i).fill(TEST_PASSWORD);
    await page.getByRole("button", { name: /Sign in/i }).click();
    await expect(page.getByRole("heading", { name: "Overview" })).toBeVisible({ timeout: 10_000 });
    record.stage_reached = "signed_in";

    await page.getByRole("link", { name: "AI Planner" }).click();
    await expect(page.getByRole("heading", { name: "AI Planner" })).toBeVisible();
    await page.getByRole("textbox").fill(
      "Inspect dataset fixture_diag with rows A=10, B=null, C=0, D=25 using data.inspect_schema to identify missing amounts."
    );
    const planRespPromise = page.waitForResponse((r) => r.url().includes("/api/v1/workflows/plan"), {
      timeout: 15_000,
    });
    await page.getByRole("button", { name: /Generate Validated Plan/i }).click();
    const planResp = await planRespPromise;
    record.plan_status = planResp.status();
    if (planResp.status() !== 200) {
      record.first_broken_link = `POST /api/v1/workflows/plan returned HTTP ${planResp.status()}: ${await planResp.text()}`;
      throw new Error(String(record.first_broken_link));
    }
    record.stage_reached = "plan_generated";
  } finally {
    record.http_events = events;
    fs.writeFileSync(REPORT_PATH, JSON.stringify(record, null, 2));
  }
});
