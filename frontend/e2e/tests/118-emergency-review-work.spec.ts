import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { LOGINS, signIn } from "../helpers";

// Robot 118: an emergency access that needs reviewing shows in the clinic's work queue with a button
// to the Compliance page, and says nothing about the patient or why (DEV-797). The server's work
// list is stubbed so the test needs no doctor to break the glass; the rule is
// test_emergency_review_work.py.
const soon = new Date(Date.now() + 20 * 3600_000).toISOString();

test("the work queue shows an emergency access to review and leads to Compliance", async ({ page }) => {
  test.setTimeout(200_000);
  await signIn(page, "staff", LOGINS.admin);
  await page.route(/\/staff\/work(\?|$)/, async (route) => {
    await route.fulfill({
      status: 200, contentType: "application/json",
      body: JSON.stringify({ me: "act_me", items: [{
        id: "wrk_stub1", kind: "review_emergency", label: "Review an emergency access", subject: "ema_stub1",
        created_at: new Date().toISOString(), due_at: soon, overdue: false, assigned_to: "", assigned_to_name: "",
        status: "open", closed_at: null }] }),
    });
  });
  await page.getByRole("navigation", { name: "Main" }).getByRole("button", { name: "Work queue", exact: true }).click();
  await expect(page.getByText("Review an emergency access")).toBeVisible({ timeout: 60_000 });
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await page.setViewportSize({ width: 1280, height: 800 });
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await page.screenshot({ path: "test-results/work-emergency-review.png" });
  await page.getByRole("button", { name: "Open Compliance" }).click();
  await expect(page.getByRole("heading", { name: "Compliance" })).toBeVisible({ timeout: 30_000 });
  await page.unrouteAll({ behavior: "ignoreErrors" });
});
