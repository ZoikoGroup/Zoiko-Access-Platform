import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { PLATFORM, signIn } from "../helpers";

// Robot 111: on a 320 px screen the "Open" button of an attention row on the platform overview is
// fully visible, not clipped by its card. The overview is given an item that needs attention.
test("an attention row on the overview keeps its Open button inside the card at 320 px", async ({ page }) => {
  test.setTimeout(150_000);
  await page.route("**/api/v1/platform/overview", async (route) => {
    const response = await route.fetch();
    const body = await response.json();
    body.key_service = { down: true, down_seconds: 600, grace_seconds: 120, incident_open: true };
    await route.fulfill({ response: response, json: body });
  });
  await page.setViewportSize({ width: 320, height: 640 });
  await signIn(page, "platform", process.env.E2E_PLATFORM_LOGIN ?? PLATFORM.asker, PLATFORM.org, PLATFORM.password);
  const open = page.getByRole("button", { name: "Open", exact: true }).first();
  await expect(open).toBeVisible({ timeout: 60_000 });
  await open.scrollIntoViewIfNeeded();
  const box = await open.boundingBox();
  const card = await open.locator("xpath=ancestor::*[contains(@class,'card')][1]").boundingBox();
  expect(box && card && box.x >= card.x - 1 && box.x + box.width <= card.x + card.width + 1).toBe(true);
  expect(box && box.x + box.width <= 320).toBe(true);                       // and on the screen itself
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await page.screenshot({ path: "test-results/overview-open-320.png" });
  await page.unrouteAll({ behavior: "ignoreErrors" });
});
