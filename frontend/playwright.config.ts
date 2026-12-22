import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "./e2e",
  timeout: 30_000,
  retries: 0,
  reporter: [["list"], ["json", { outputFile: "../reports/playwright_results.json" }]],
  use: {
    baseURL: "http://127.0.0.1:8080",
    headless: true,
    screenshot: "off",
    trace: "off",
  },
  projects: [{ name: "chromium", use: { browserName: "chromium" } }],
});
