import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { LOGINS, signIn } from "../helpers";

// Robot 45: where the country has not switched messaging on, the patient is told emails will not
// come (GHE-16 TC01). The answer is given by the robot; the rule is covered by test_email_market.py.
test("a patient is told emails are not switched on in their country yet", async ({ page }) => {
  test.setTimeout(200_000);
  const prefs = { enabled: true, can_email: true, market_open: false, quiet: null, texts: false, phone_verified: false };
  await page.route("**/api/v1/my/email-notices", (r) => r.fulfill({ json: prefs }));
  await signIn(page, "patient", LOGINS.patient);
  await page.locator(".nav-item", { hasText: "Notifications" }).click();
  const line = page.getByRole("status").filter({ hasText: "not switched on in your country yet" });
  await expect(line).toBeVisible({ timeout: 60_000 });

  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await line.evaluate((e) => e.scrollIntoView({ block: "center" }));
  await page.screenshot({ path: "test-results/email-market-wide.png" });
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await line.evaluate((e) => e.scrollIntoView({ block: "center" }));
  await page.screenshot({ path: "test-results/email-market-320.png" });
});
