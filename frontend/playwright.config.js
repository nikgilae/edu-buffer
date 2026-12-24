import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "./tests",
  timeout: 45_000,
  expect: { timeout: 7_000 },
  fullyParallel: false,
  workers: 1,
  reporter: "list",
  use: {
    baseURL: process.env.EDU_BUFFER_URL || "http://127.0.0.1:5173",
    headless: true,
    locale: "ru-RU",
    timezoneId: "Europe/Moscow",
    launchOptions: process.env.EDU_BROWSER_EXECUTABLE
      ? { executablePath: process.env.EDU_BROWSER_EXECUTABLE }
      : {},
    trace: "off",
    screenshot: "off",
    video: "off",
    viewport: { width: 1440, height: 960 },
  },
});
