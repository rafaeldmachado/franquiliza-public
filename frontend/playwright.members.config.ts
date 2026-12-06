import { defineConfig } from "@playwright/test";

const baseURL = "http://127.0.0.1:53187";
export default defineConfig({
  testDir: "./tests/e2e",
  testMatch: "members.spec.ts",
  workers: 1,
  timeout: 60000,
  use: {
    baseURL,
    reducedMotion: "reduce",
    screenshot: "only-on-failure",
    trace: "off",
    launchOptions: {
      executablePath:
        process.env.FQ_MEMBERS_BROWSER_PATH ||
        (process.platform === "darwin"
          ? "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
          : undefined),
    },
  },
});
