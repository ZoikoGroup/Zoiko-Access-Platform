import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { LOGINS, signIn } from "../helpers";

// Robot 65: staff see that a serious problem has been fixed (GHE-18 G-10). The notice is mocked;
// sending it is covered by test_service_restored.py.
test("the dashboard shows that service is restored", async ({ page }) => {
  test.setTimeout(150_000);
  const notice = "Sign-in failed for some customers for two hours on Friday morning and is working again.";
  await page.route("**/api/v1/service-notices", (r) => r.fulfill({ json: { notices: [{ day: "2026-12-11", notice }] } }));
  await signIn(page, "staff", LOGINS.admin);
  const line = page.getByText(notice);
  await expect(line).toBeVisible({ timeout: 60_000 });
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await page.screenshot({ path: "test-results/service-restored-wide.png" });
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await line.evaluate((e) => e.scrollIntoView({ block: "center" }));
  await page.screenshot({ path: "test-results/service-restored-320.png" });
});
