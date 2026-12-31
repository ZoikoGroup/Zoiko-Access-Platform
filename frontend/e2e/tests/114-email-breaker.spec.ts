import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { PLATFORM, signIn } from "../helpers";

// Robot 114: the Service levels page shows when the mail server is paused after repeated failures
// and how many emails are waiting (GHE-08 AT26, DEV-779). The server is stubbed; the rules are in
// test_mail_breaker.py.
test("service levels shows the mail server paused and how many emails wait", async ({ page }) => {
  test.setTimeout(150_000);
  const indicator = { value: 0.999, target: 0.99, burn_rate: 0.1, meeting: true };
  await page.route("**/api/v1/platform/slo", (r) => r.fulfill({ json: {
    windows: [{ window_minutes: 5, requests: 100, availability: indicator, latency: indicator }],
    routes: [], targets: { availability: 0.99, latency_seconds: 1, latency_share: 0.95 }, limits: ["One web process only."],
    email: { breaker: "open", failures_in_a_row: 5, open_until: "2026-12-30T10:05:00+00:00", times_opened: 2, waiting: 14 },
    breaker_history: [
      { service: "email", kind: "opened", at: "2026-12-30T10:00:00+00:00", failures: 5, seconds_open: null },
      { service: "push", kind: "closed", at: "2026-12-29T08:12:00+00:00", failures: 0, seconds_open: 420 },
    ],
    push: { breaker: "closed", failures_in_a_row: 0, open_until: null, times_opened: 0, waiting: 3 },
    texts: { provider: "console", breaker: "closed", failures_in_a_row: 0, open_until: null, times_opened: 0,
      queue: { queued: 0, sent: 0, failed: 0 }, receipts: {} },
  } }));
  await signIn(page, "platform", PLATFORM.asker, PLATFORM.org, PLATFORM.password);
  await page.locator(".nav-item", { hasText: "Service levels" }).click();
  await expect(page.getByText("Mail server:")).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText("paused after repeated failures").first()).toBeVisible();
  await expect(page.getByText("14 waiting to be sent")).toBeVisible();
  await expect(page.getByText(/emails wait, including sign-in and reset links/)).toBeVisible();
  await expect(page.getByRole("heading", { name: "Circuit history" })).toBeVisible();
  await expect(page.getByText("2026-12-30 10:00 UTC after 5 failures in a row")).toBeVisible();
  await expect(page.getByText(/Down for about 7 min/)).toBeVisible();
  await expect(page.getByText("Push service:")).toBeVisible();
  await expect(page.getByText("3 waiting to be sent")).toBeVisible();
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await page.getByText("Mail server:").scrollIntoViewIfNeeded();
  await page.screenshot({ path: "test-results/email-breaker-320.png" });
  await page.unrouteAll({ behavior: "ignoreErrors" });
});
