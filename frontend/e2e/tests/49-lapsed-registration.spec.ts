import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { LOGINS, signIn } from "../helpers";

// Robot 49: the Team page lists a referral owner whose registration has lapsed (GHE-08 AT27).
// The list is given by the robot; the rule is covered by test_lapsed_registration.py.
test("an administrator sees that a referral owner is no longer registered", async ({ page }) => {
  test.setTimeout(150_000);
  await page.route("**/api/v1/staff/departed-work", (r) => r.fulfill({ json: {
    appointments: [], results: [], care_tasks: [], handoffs: [], referrals: [{ who: "Dr Lapsed" }] } }));
  await signIn(page, "staff", LOGINS.admin);
  await page.getByRole("button", { name: "Team", exact: false }).first().click();
  const row = page.getByText("Named to answer referrals, but not registered");
  await expect(row).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText("Name another doctor for referrals")).toBeVisible();
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await row.evaluate((e) => e.scrollIntoView({ block: "center" }));
  await page.screenshot({ path: "test-results/lapsed-wide.png" });
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await row.evaluate((e) => e.scrollIntoView({ block: "center" }));
  await page.screenshot({ path: "test-results/lapsed-320.png" });
});
