import { defineConfig } from "@playwright/test";
const baseURL = process.env.BI_TEST_URL || "http://localhost:3002";
if (!["127.0.0.1", "localhost"].includes(new URL(baseURL).hostname))
  throw new Error("BI fixture tests require an isolated local app");
export default defineConfig({
  testDir: "./tests/browser",
  outputDir: "./test-results",
  workers: 1,
  timeout: 60000,
  use: {
    baseURL,
    reducedMotion: "reduce",
    screenshot: "only-on-failure",
    trace: "retain-on-failure",
    launchOptions: {
      executablePath:
        process.env.BI_BROWSER_PATH ||
        (process.platform === "darwin"
          ? "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
          : undefined),
    },
  },
});
