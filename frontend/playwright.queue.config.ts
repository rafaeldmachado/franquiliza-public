import { defineConfig } from "@playwright/test";

const baseURL = process.env.QUEUE_TEST_URL || "http://localhost:3931";
if (!["127.0.0.1", "localhost"].includes(new URL(baseURL).hostname)) {
  throw new Error("Queue tests require an isolated local app");
}

export default defineConfig({
  testDir: "./tests/queue",
  outputDir: "./test-results/queue",
  workers: 1,
  timeout: 90000,
  use: {
    baseURL,
    reducedMotion: "reduce",
    launchOptions: {
      executablePath:
        process.env.QUEUE_BROWSER_PATH ||
        (process.platform === "darwin"
          ? "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
          : undefined),
      slowMo: 125,
    },
  },
});
