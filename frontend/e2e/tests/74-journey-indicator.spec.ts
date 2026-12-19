import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { PLATFORM, signIn } from "../helpers";

// Robot 74: the Service levels page shows the whole-journey indicator beside the two budgets
// (GHE-18 E-04, DEV-686). The numbers are given by the robot; how they are counted is covered by
// test_journey_indicator.py.
const BUDGET = { target: 0.99, requests: 288, failures: 4, allowed_failures: 2.9, used: 1.379, remaining: 0, state: "exhausted" };
const NONE = { availability: 0, latency: 0, requests: 0 };

test("the platform sees the whole-journey indicator and the step that failed", async ({ page }) => {
  test.setTimeout(150_000);
  await page.route("**/api/v1/platform/error-budget", (r) => r.fulfill({ json: {
    window_days: 30,
    budgets: { availability: { ...BUDGET, target: 0.999, failures: 0, state: "healthy", used: 0 }, latency: { ...BUDGET, target: 0.95, failures: 0, state: "healthy", used: 0 } },
    burn: { last_hour: NONE, last_6_hours: NONE }, alerts: [], exhausted: false, recording: true, runbooks: [],
    journey: { ...BUDGET, runs: 288, failed_by_step: { sign_in: 4 }, last_run: { at: "2026-12-17T09:05:00+00:00", ok: false, failed_step: "sign_in" } },
  } }));
  await signIn(page, "platform", PLATFORM.asker, PLATFORM.org, PLATFORM.password);
  await page.locator(".nav-item", { hasText: "Service levels" }).click();
  const card = page.getByTestId("journey-sli");
  await expect(card).toBeVisible({ timeout: 60_000 });
  await expect(card).toContainText("Whole journey");
  await expect(card).toContainText("Used up");
  await expect(card).not.toContainText("releases held");
  await expect(card).toContainText("4 of 288 pretend-user runs failed");
  await expect(card).toContainText("The last run, at 09:05 UTC, failed at sign_in.");
  await expect(card).toContainText("Releases are not held for this alone.");
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await card.evaluate((e) => e.scrollIntoView({ block: "center" }));
  await page.screenshot({ path: "test-results/journey-wide.png" });
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await card.evaluate((e) => e.scrollIntoView({ block: "center" }));
  await page.screenshot({ path: "test-results/journey-320.png" });
});
