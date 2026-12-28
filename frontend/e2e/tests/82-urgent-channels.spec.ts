import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { LOGINS, signIn } from "../helpers";

// Robot 82: the clinic chooses which channels count for an urgent alert about a critical result
// (GHE-13 T-59, DEV-730). The server is stubbed; the rule itself is test_urgent_channels.py.
test("the clinic administrator narrows the urgent alert channels", async ({ page }) => {
  test.setTimeout(150_000);
  let channels = ["email", "text", "push"];
  const sent: unknown[] = [];
  await page.route("**/api/v1/staff/business-hours", async (r) => {
    if (r.request().method() === "POST") {
      const body = JSON.parse(r.request().postData() ?? "{}");
      if ("urgent_channels" in body) { sent.push(body.urgent_channels); channels = body.urgent_channels; }
    }
    await r.fulfill({ json: {
      business_hours: null, zone: "Europe/London", zone_source: "places", can_set: true,
      quiet_hours: null, country_quiet_hours: null, urgent_channels: channels,
    } });
  });
  await signIn(page, "staff", LOGINS.admin);
  await page.locator(".nav-item", { hasText: "Settings" }).click();
  const card = page.locator(".card", { hasText: "Urgent alert channels" });
  await expect(card.getByLabel(/^Email/)).toBeChecked({ timeout: 60_000 });
  await expect(card.getByLabel(/^Push/)).toBeChecked();
  await card.getByLabel(/^Text/).uncheck();
  await card.getByLabel(/^Push/).uncheck();
  await card.getByRole("button", { name: "Save" }).click();
  await expect(card.getByText("Urgent alert channels saved.")).toBeVisible();
  expect(sent).toEqual([["email"]]);
  // email or text must stay on: with neither, the page says so and will not save
  await card.getByLabel(/^Email/).uncheck();
  await expect(card.getByText(/Keep email or text on/)).toBeVisible();
  await expect(card.getByRole("button", { name: "Save" })).toBeDisabled();
  await card.getByLabel(/^Text/).check();
  await expect(card.getByRole("button", { name: "Save" })).toBeEnabled();
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await card.evaluate((e) => e.scrollIntoView({ block: "center" }));
  await page.screenshot({ path: "test-results/urgent-channels-320.png" });
});
