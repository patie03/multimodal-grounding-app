import { defineConfig, devices } from "@playwright/test";

export default defineConfig({
  testDir: "./tests",
  timeout: 60_000,
  reporter: [["list"]],
  use: { baseURL: "http://localhost:3000" },
  projects: [
    // Pure math, no browser needed: `npx playwright test --project=unit`
    { name: "unit", testMatch: /projection\.spec\.ts/ },
    // Browser smoke test with the backend mocked: `npx playwright test --project=e2e`
    { name: "e2e", testMatch: /e2e_smoke\.spec\.ts/, use: { ...devices["Desktop Chrome"] } },
  ],
  // The unit project is pure math, so only start Next.js when browser tests run.
  webServer: process.argv.includes("--project=unit") ? undefined : {
    command: "npm run dev",
    url: "http://localhost:3000",
    reuseExistingServer: true,
    timeout: 120_000,
  },
});
