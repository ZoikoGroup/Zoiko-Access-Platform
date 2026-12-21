import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { LOGINS, signIn } from "../helpers";

// Robot 70: while a country pack has booking switched off, work already in flight can still be
// seen and finished, and the clinic sees what is held (GHE-04 AT-20, AT-29). The switch is given
// by the robot; the rules are covered by test_pack_continuity.py.
async function switchBookingOff(page: Page) {
  await page.route("**/api/v1/me", async (r) => {
    const real = await r.fetch();
    const body = await real.json();
    await r.fulfill({ response: real, json: { ...body, switched_off: ["booking"] } });
  });
}

async function check(page: Page, name: string, anchor: ReturnType<Page["getByText"]>) {
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await anchor.evaluate((e) => e.scrollIntoView({ block: "center" }));
  await page.screenshot({ path: `test-results/${name}-wide.png` });
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await anchor.evaluate((e) => e.scrollIntoView({ block: "center" }));
  await page.screenshot({ path: `test-results/${name}-320.png` });
}

test("a patient can still see appointments while booking is off", async ({ page }) => {
  test.setTimeout(150_000);
  await switchBookingOff(page);
  await signIn(page, "patient", LOGINS.patient);
  await page.getByRole("button", { name: /Appointments/ }).first().click();
  const notice = page.getByText("Booking is not available in your country right now.");
  await expect(notice).toBeVisible({ timeout: 60_000 });
  await expect(page.getByRole("button", { name: /Change time|Book again/ })).toHaveCount(0);
  await check(page, "booking-off-patient", notice);
});

test("the clinic sees what is held and who carries it on", async ({ page }) => {
  test.setTimeout(150_000);
  await switchBookingOff(page);
  await page.route("**/api/v1/staff/dashboard", async (r) => {
    const real = await r.fetch();
    const body = await real.json();
    await r.fulfill({ response: real, json: { ...body, market_hold: {
      capability: "booking", requested: 2, confirmed: 5,
      contact: { contact: "Duty phone 020 7946 0111", confirmed_at: "2026-12-10T09:00:00Z", stale: false } } } });
  });
  await signIn(page, "staff", LOGINS.admin);
  const title = page.getByText("Booking is switched off: work still in your hands");
  await expect(title).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText("2 asked for and not confirmed, 5 confirmed and still to come.")).toBeVisible();
  await expect(page.getByText("Duty phone 020 7946 0111")).toBeVisible();
  await page.locator(".nav-item", { hasText: "Appointments" }).click();
  await expect(page.getByText("Your country's market has booking switched off.")).toBeVisible();
  await expect(page.getByRole("button", { name: /Confirm all|Move/ })).toHaveCount(0);
  await check(page, "booking-off-staff", page.getByText("Your country's market has booking switched off."));
});
