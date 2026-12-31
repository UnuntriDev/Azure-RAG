import { defineConfig } from "@playwright/test";

import { APP } from "./e2e/site";

export default defineConfig({
  testDir: "./e2e",
  globalSetup: "./e2e/build.ts",
  fullyParallel: true,
  timeout: 15_000,
  forbidOnly: !!process.env.CI,
  reporter: "list",
  use: { baseURL: APP, locale: "pl-PL", trace: "retain-on-failure" },
});
