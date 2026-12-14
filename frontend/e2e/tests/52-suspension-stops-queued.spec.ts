import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Locator, type Page } from "@playwright/test";
import { LOGINS, signIn } from "../helpers";

// Robot 52: what a suspension stopped is shown to the people it affects (GHE-08 AT34). The robot
// gives the lists; the rules are covered by test_suspend_queued.py.
async function check(page: Page, line: Locator, name: string) {
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await line.evaluate((e) => e.scrollIntoView({ block: "center" }));
  await page.screenshot({ path: `test-results/${name}-wide.png` });
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await line.evaluate((e) => e.scrollIntoView({ block: "center" }));
  await page.screenshot({ path: `test-results/${name}-320.png` });
}

test("a patient cannot agree to share while the order is on hold", async ({ page }) => {
  test.setTimeout(200_000);
  const request = {
    id: "robot-request", kind: "lab_order", partner: "Example Lab", label: "Full blood count",
    urgency: "routine", state: "requested", reviewed_final: false, consent: "pending",
    consent_expires_at: null, created_at: "2026-12-01T09:00:00Z", result_at: null, reviewed_at: null,
    values_ready: false, held: null, dispute: null, fulfilment: null, person: "p", on_hold: true,
  };
  await page.route("**/api/v1/exchange/mine?*", (r) => r.fulfill({ json: { requests: [request], next_cursor: null } }));
  await signIn(page, "patient", LOGINS.patient);
  await page.locator(".nav-item", { hasText: "My Tests & Requests" }).first().click();
  const line = page.getByText("Nothing can be shared with Example Lab while this is on hold.");
  await expect(line).toBeVisible({ timeout: 60_000 });
  await expect(page.getByRole("button", { name: "I agree to share my name and date of birth" })).toHaveCount(0);
  await check(page, line, "held-order-patient");
});

test("the clinic is told a queued booking was not sent", async ({ page }) => {
  test.setTimeout(200_000);
  const op = {
    public_id: "robot-op", connector_key: "acme-booking", operation_type: "booking.confirm", subject_ref: "BK1",
    state: "dead", attempts: 0, polls: 0, partner_ref: "", last_code: "market_off", last_error: "",
    created_at: "2026-12-10T09:00:00Z",
  };
  await page.route("**/api/v1/staff/connector", (r) => r.fulfill({ json: { attention: [op], waiting: [], recent: [], can_act: true } }));
  await signIn(page, "staff", LOGINS.admin);
  await page.locator(".nav-item", { hasText: "Partner systems" }).click();
  const line = page.getByText("Not sent: partner bookings are no longer allowed in your country.");
  await expect(line).toBeVisible({ timeout: 60_000 });
  await expect(page.getByRole("button", { name: "Try again" })).toHaveCount(0);
  await check(page, line, "market-off-staff");
});
