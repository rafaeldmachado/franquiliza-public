import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "./tests/design-system",
  outputDir: "./test-results/design-system",
  workers: 1,
  timeout: 30000,
  use: {
    baseURL: "http://127.0.0.1:3004",
    reducedMotion: "reduce",
    screenshot: "only-on-failure",
    trace: "retain-on-failure",
    launchOptions: {
      executablePath: process.env.DESIGN_BROWSER_PATH || (process.platform === "darwin" ? "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" : undefined),
    },
  },
  webServer: {
    command: "npm run design:dev",
    url: "http://127.0.0.1:3004/design-system",
    reuseExistingServer: !process.env.CI,
    timeout: 60000,
  },
});
