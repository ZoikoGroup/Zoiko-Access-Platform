import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Locator, type Page } from "@playwright/test";
import { LOGINS, signIn } from "../helpers";

// Robot 54: after a review, a doctor takes on the next step and the patient is told someone has
// (GHE-13 T-57). The robot gives the lists; the rule is covered by test_exchange.py.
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

const base = {
  id: "robot-request", kind: "lab_order", partner: "Example Lab", label: "Full blood count",
  urgency: "routine", state: "reviewed", created_at: "2026-12-01T09:00:00Z",
  result_at: "2026-12-02T09:00:00Z", reviewed_at: "2026-12-03T09:00:00Z",
};

test("a doctor can take on the next step of a reviewed result", async ({ page }) => {
  test.setTimeout(200_000);
  const row = { ...base, ref_no: "XCH-ROBOT", token: "T-1", patient: "p", patient_name: "Example Patient",
    decision_note: "", result_ref: "R-1", followup_accepted: false, needs_rereview: false };
  await page.route("**/api/v1/exchange/requests?*", (r) => r.fulfill({ json: { requests: [row], next_cursor: null } }));
  await signIn(page, "doctor", LOGINS.doctor);
  await page.locator(".nav-item", { hasText: "Orders & results" }).click();
  const button = page.getByRole("button", { name: "I will take the next step" });
  await expect(button).toBeVisible({ timeout: 60_000 });
  await check(page, button, "followup-doctor");
});

test("the patient is told someone has taken on the next step", async ({ page }) => {
  test.setTimeout(200_000);
  const request = { ...base, reviewed_final: true, consent: "granted", consent_expires_at: null,
    values_ready: false, held: null, dispute: null, fulfilment: null, person: "p", followup_accepted: true };
  await page.route("**/api/v1/exchange/mine?*", (r) => r.fulfill({ json: { requests: [request], next_cursor: null } }));
  await signIn(page, "patient", LOGINS.patient);
  await page.locator(".nav-item", { hasText: "My Tests & Requests" }).first().click();
  const line = page.getByText("a clinician at your clinic has taken on the next step");
  await expect(line).toBeVisible({ timeout: 60_000 });
  await check(page, line, "followup-patient");
});
