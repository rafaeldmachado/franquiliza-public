import { defineConfig } from "@playwright/test";

const baseURL = process.env.CRM_TEST_URL || "http://localhost:3954";
if (!["127.0.0.1", "localhost"].includes(new URL(baseURL).hostname)) {
  throw new Error(
    "CRM browser verification requires a loopback test workspace",
  );
}

export default defineConfig({
  testDir: "./tests/crm",
  outputDir: "./test-results/crm",
  workers: 1,
  timeout: 90000,
  use: {
    baseURL,
    reducedMotion: "reduce",
    launchOptions: {
      executablePath:
        process.env.CRM_BROWSER_PATH ||
        (process.platform === "darwin"
          ? "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
          : undefined),
    },
  },
});
