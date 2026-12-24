import { defineConfig } from "@playwright/test";

// Browser tests: robots that open the real apps and click like a person. Development only.
// They need the whole stack running (docker compose up -d, and the four apps on ports 5173 to 5176)
// and the test clinic (python scripts/seed_e2e.py). See e2e/README.md.
export default defineConfig({
  testDir: "./tests",
  // A busy CI machine sometimes answers in more than 10 seconds: robots 19, 24 and 25 failed on
  // that alone while passing on a quiet machine. More room costs nothing when a page is quick.
  timeout: 90_000,
  expect: { timeout: 20_000 },
  workers: 1,                    // one robot at a time: they share one clinic
  fullyParallel: false,
  // In CI a failed robot is tried once more and, if it then passes, is reported as "flaky", not as
  // passed (DEV-362): a long run on a busy machine has failed robots 05, 13 and 15 on timing alone.
  // On a developer's machine a failure stays a failure.
  retries: process.env.CI ? 1 : 0,
  // In CI the JUnit report is kept: the deploy step records the accessibility scans from it (H-06, DEV-871).
  reporter: process.env.CI ? [["list"], ["github"], ["junit", { outputFile: "test-results/junit.xml" }]] : [["list"]],
  outputDir: "./test-results",
  use: {
    headless: true,
    viewport: { width: 1280, height: 800 },
    screenshot: "only-on-failure",
    trace: "retain-on-failure",
  },
});
