import { defineConfig, devices } from "@playwright/test";

// UI tests against the synthetic demo ledger (tools/demo.py): a real backend on 127.0.0.1:8765 and the Vite dev server.
// The ledger is rebuilt for every run, so tests may change it. DEMO_PYTHON picks the interpreter (default: python).
export default defineConfig({
  testDir: "tests/e2e",
  fullyParallel: false,
  workers: 1,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : "list",
  timeout: 30_000,
  use: {
    baseURL: "http://localhost:5173",
    viewport: { width: 1440, height: 900 },
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"], viewport: { width: 1440, height: 900 } } }],
  webServer: {
    command: `${process.env.DEMO_PYTHON ?? "python"} tools/demo.py --fresh`,
    url: "http://localhost:5173",
    timeout: 120_000,
    reuseExistingServer: false,
    stdout: "ignore",
    stderr: "pipe",
  },
});
