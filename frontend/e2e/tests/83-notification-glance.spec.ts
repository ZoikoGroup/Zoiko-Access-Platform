import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { LOGINS, signIn } from "../helpers";

// Robot 83: the patient's Notifications page opens with a summary of how they are reached, and
// shows the message language beside the other controls. The answers are given by the robot; the
// controls themselves are covered by the backend tests of each setting.
test("a patient sees at a glance how they are reached", async ({ page }) => {
  test.setTimeout(200_000);
  await page.route("**/api/v1/my/email-notices", (r) => r.fulfill({ json: {
    enabled: true, can_email: true, market_open: true, quiet: { start: "22:00", end: "07:00", zone: "Europe/London" },
    texts: true, phone_verified: false } }));
  await page.route("**/api/v1/my/push", (r) => r.fulfill({ json: {
    available: true, public_key: "k", devices: [{ id: "d1", label: "My phone", since: "2026-12-01T00:00:00Z" }] } }));
  await page.route("**/api/v1/my/language", (r) => r.fulfill({ json: {
    language: "en", available: [{ code: "en", name: "English" }] } }));
  await signIn(page, "patient", LOGINS.patient);
  await page.locator(".nav-item", { hasText: "Notifications" }).click();
  const card = page.locator(".card", { hasText: "How we reach you" });
  await expect(card.getByText("Short emails about your care:")).toBeVisible({ timeout: 60_000 });
  await expect(card.getByText("Number not yet proved")).toBeVisible();
  await expect(card.getByText("1 device")).toBeVisible();
  await expect(card.getByText("22:00 to 07:00")).toBeVisible();
  await expect(card.getByText("English")).toBeVisible();
  await expect(page.locator(".card", { hasText: "Language of your messages" }).first()).toBeVisible();
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await card.evaluate((e) => e.scrollIntoView({ block: "center" }));
  await page.screenshot({ path: "test-results/notification-glance-320.png" });
});
