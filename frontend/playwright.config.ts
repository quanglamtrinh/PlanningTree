import path from "node:path";
import { fileURLToPath } from "node:url";

import { defineConfig } from "@playwright/test";

const frontendRoot = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(frontendRoot, "..");
const runId = `run-${Date.now()}-${process.pid}`;
const dataRoot = path.join(repoRoot, ".e2e-data", runId);

export default defineConfig({
  testDir: "./tests/e2e",
  timeout: 60_000,
  fullyParallel: false,
  workers: 1,
  retries: process.env.CI ? 1 : 0,
  use: {
    baseURL: "http://127.0.0.1:15173"
  },
  webServer: [
    {
      command: "python -m uvicorn backend.main:app --host 127.0.0.1 --port 18000",
      url: "http://127.0.0.1:18000/v1/projects",
      cwd: repoRoot,
      timeout: 120_000,
      reuseExistingServer: false,
      env: {
        ...process.env,
        PLANNINGTREE_WORKER_MODE: "deterministic_stub",
        PLANNINGTREE_INTERPRETER_MODE: "stub",
        PLANNINGTREE_DATA_ROOT: dataRoot
      }
    },
    {
      command: "npm run dev -- --host 127.0.0.1 --port 15173",
      url: "http://127.0.0.1:15173",
      cwd: frontendRoot,
      timeout: 120_000,
      reuseExistingServer: false,
      env: {
        ...process.env,
        VITE_API_BASE: "http://127.0.0.1:18000"
      }
    }
  ]
});
