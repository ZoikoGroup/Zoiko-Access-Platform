import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { LOGINS, signIn } from "../helpers";

// Robot 68: the clinic's quiet hours for reminders, and the country's rule beside them (GHE-16 TC30).
// The answer is given by the robot; the rules are covered by test_quiet_hours_levels.py.
test("the clinic sees and sets its quiet hours and the country's rule", async ({ page }) => {
  test.setTimeout(150_000);
  let quiet: { start: string; end: string } | null = { start: "21:00", end: "08:00" };
  await page.route("**/api/v1/staff/business-hours", async (r) => {
    if (r.request().method() === "POST") {
      const body = JSON.parse(r.request().postData() ?? "{}");
      if ("quiet_hours" in body) quiet = body.quiet_hours;
    }
    await r.fulfill({ json: {
      business_hours: null, zone: "Europe/London", zone_source: "places", can_set: true,
      quiet_hours: quiet, country_quiet_hours: { start: "23:00", end: "06:00", zone: "Europe/London" },
    } });
  });
  await signIn(page, "staff", LOGINS.admin);
  await page.locator(".nav-item", { hasText: "Settings" }).click();
  const card = page.locator(".card", { hasText: "Quiet hours for reminders" });
  await expect(card.getByText("Quiet from 21:00 to 08:00.")).toBeVisible({ timeout: 60_000 });
  await expect(card.getByText("The country's signed pack asks for quiet from 23:00 to 06:00")).toBeVisible();
  await card.getByLabel("Quiet hours end").fill("07:30");
  await card.getByRole("button", { name: "Save" }).click();
  await expect(card.getByText("Quiet hours saved.")).toBeVisible();
  await expect(card.getByText("Quiet from 21:00 to 07:30.")).toBeVisible();
  await card.getByRole("button", { name: "Remove quiet hours" }).click();
  await expect(card.getByText("Your clinic sets no quiet hours.")).toBeVisible();
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await card.evaluate((e) => e.scrollIntoView({ block: "center" }));
  await page.screenshot({ path: "test-results/quiet-hours-wide.png" });
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await card.evaluate((e) => e.scrollIntoView({ block: "center" }));
  await page.screenshot({ path: "test-results/quiet-hours-320.png" });
});
