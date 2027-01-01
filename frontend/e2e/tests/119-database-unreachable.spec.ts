import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { LOGINS, signIn } from "../helpers";

// Robot 119: when the server cannot reach its records it answers 503 `database`, and the screen says
// so in plain words instead of "Request failed (500)" (DEV-798). The answer is stubbed so the test
// needs no database outage; the server rule is test_database_unreachable.py.
test("a records outage is explained in plain words on the work queue", async ({ page }) => {
  test.setTimeout(200_000);
  await signIn(page, "staff", LOGINS.admin);
  await page.route(/\/staff\/work(\?|$)/, async (route) => {
    await route.fulfill({
      status: 503, contentType: "application/problem+json", headers: { "Retry-After": "30" },
      body: JSON.stringify({ type: "about:blank", title: "Service unavailable", status: 503,
        code: "SERVICE_UNAVAILABLE", fields: ["database"], detail: "The service is temporarily unavailable." }),
    });
  });
  await page.getByRole("navigation", { name: "Main" }).getByRole("button", { name: "Work queue", exact: true }).click();
  await expect(page.getByText("We cannot reach your records right now")).toBeVisible({ timeout: 60_000 });
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await page.setViewportSize({ width: 1280, height: 800 });
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await page.screenshot({ path: "test-results/database-unreachable.png" });
  await page.unrouteAll({ behavior: "ignoreErrors" });
});
