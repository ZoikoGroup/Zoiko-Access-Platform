import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { LOGINS, signIn } from "../helpers";

// Robot 87: an accepted referral offers "Book now", which opens that service's free times in Find
// Healthcare; one still waiting offers nothing (DEV-735). The server is stubbed; the referral
// rules themselves are in the referral backend tests.
test("an accepted referral offers Book now and opens the service's times", async ({ page }) => {
  test.setTimeout(200_000);
  const ref = (id: string, state: string, service: string) => ({
    id, state, urgency: "routine", reason: "Skin check", decision_reason: "", created_at: "2026-12-10T09:00:00Z",
    referrer: { id: "d1", name: "Dr Wilson" }, service: { id: `svc-${id}`, name: service },
    organization: { id: "o1", name: "Demo Clinic" },
  });
  await page.route("**/api/v1/referrals", (r) => r.fulfill({ json: { referrals: [
    ref("r1", "accepted", "Dermatology"), ref("r2", "issued", "Cardiology")] } }));
  await page.route(/\/api\/v1\/services(\?.*)?$/, (r) => r.fulfill({ json: { categories: [], services: [{
    id: "svc-r1", name: "Dermatology", category: "dermatology", description: "Skin care", duration_minutes: 20, mode: "in_person",
    organization: { id: "o1", name: "Demo Clinic" }, next_slot: "2026-12-22T09:00:00Z", next_slot_local: "2026-12-22T09:00",
    next_slot_zone: "Asia/Kolkata" }] } }));
  await page.route(/\/api\/v1\/services\/svc-r1\/slots/, (r) => r.fulfill({ json: { slots: [{
    id: "s1", starts_at: "2026-12-22T03:30:00Z", ends_at: "2026-12-22T03:50:00Z", local_start: "2026-12-22T09:00",
    local_zone: "Asia/Kolkata", location: "Demo Clinic Main", provider: { id: "d1", name: "Dr Wilson" } }] } }));
  await signIn(page, "patient", LOGINS.patient);
  await page.locator(".nav-item", { hasText: "My Referrals" }).click();
  const accepted = page.locator(".appt", { hasText: "Dermatology" });
  await expect(accepted.getByRole("button", { name: /Book now/ })).toBeVisible({ timeout: 60_000 });
  await expect(page.locator(".appt", { hasText: "Cardiology" }).getByRole("button", { name: /Book now/ })).toHaveCount(0);
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await accepted.evaluate((e) => e.scrollIntoView({ block: "center" }));
  await page.screenshot({ path: "test-results/referral-book-now-320.png" });
  await accepted.getByRole("button", { name: /Book now/ }).click();
  await expect(page.getByRole("heading", { name: "Find Care" })).toBeVisible();
  await expect(page.getByText("Demo Clinic Main").first()).toBeVisible({ timeout: 30_000 });   // its free times are open
});
