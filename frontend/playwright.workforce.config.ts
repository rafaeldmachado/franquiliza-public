import { defineConfig } from "@playwright/test";

const baseURL = process.env.WORKFORCE_TEST_URL;
if (
  !baseURL ||
  !["127.0.0.1", "localhost"].includes(new URL(baseURL).hostname)
) {
  throw new Error("Start the disposable stack with npm run test:workforce");
}

export default defineConfig({
  testDir: "./tests",
  testMatch: ["**/workforce/*.spec.ts", "**/storefront/*.spec.ts", "**/receiving/*.spec.ts"],
  fullyParallel: true,
  workers: 2,
  timeout: 60_000,
  use: {
    baseURL,
    timezoneId: "America/Sao_Paulo",
    reducedMotion: "reduce",
  },
});
