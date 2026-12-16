import { defineConfig, devices } from "@playwright/test";

export default defineConfig({
  testDir: "./e2e",
  timeout: 45_000,
  fullyParallel: false,
  retries: 0,
  reporter: [["list"]],
  use: {
    baseURL: process.env.E2E_BASE_URL || "http://127.0.0.1:8091",
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  projects: [
    { name: "chromium-dark", use: { ...devices["Desktop Chrome"], colorScheme: "dark" } },
    { name: "chromium-light", use: { ...devices["Desktop Chrome"], colorScheme: "light" } },
  ],
});
