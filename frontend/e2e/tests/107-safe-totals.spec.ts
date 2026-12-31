import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { PLATFORM, signIn } from "../helpers";

// Robot 107: the safe totals page shows a small group as hidden, never its number (GHE-18 E-09,
// DEV-763). The rule is covered by test_small_numbers.py.
test("a small group is hidden on the safe totals page", async ({ page }) => {
  test.setTimeout(150_000);
  const measure = (m: string, groups: [string, number | null][], total: number | null) =>
    ({ measure: m, total, groups: groups.map(([country, count]) => ({ country, count })) });
  await page.route("**/api/v1/platform/aggregates", (r) => r.fulfill({ json: { minimum_group: 5, measures: [
    measure("customers", [["GB", 12], ["IE", null], ["not set", null]], null),
    measure("patients", [["GB", 840], ["IE", 0], ["not set", 0]], 840),
  ] } }));
  await signIn(page, "platform", process.env.E2E_PLATFORM_LOGIN ?? PLATFORM.asker, PLATFORM.org, PLATFORM.password);
  await page.getByRole("button", { name: "Safe totals", exact: true }).first().click();
  await expect(page.getByText("A group of fewer than 5 is hidden")).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText("Hidden (small group)")).toHaveCount(2);
  await expect(page.getByText("Withheld")).toHaveCount(1);
  await expect(page.getByText("840").first()).toBeVisible();
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await page.screenshot({ path: "test-results/safe-totals-320.png" });
  await page.unrouteAll({ behavior: "ignoreErrors" });
});
