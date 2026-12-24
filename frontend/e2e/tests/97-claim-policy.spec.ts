import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { LOGINS, signIn } from "../helpers";

// Robot 97: a claim is made against the patient's policy on file (DEV-749). The lists are given by
// the robot; the rules are covered by test_claim_policy.py.
test("staff choose the patient's policy and the member id comes from it", async ({ page }) => {
  test.setTimeout(150_000);
  let sent: Record<string, unknown> | null = null;
  await page.route("**/api/v1/claims/payers", (r) => r.fulfill({ json: { payers: [{ id: "payer0001", name: "Star Health" }] } }));
  await page.route("**/api/v1/staff/patients", (r) => r.fulfill({ json: { patients: [
    { id: "person0001", patient_name: "Asha Rao", status: "active", identity_status: "verified" }] } }));
  await page.route("**/api/v1/people/person0001/coverage", (r) => r.fulfill({ json: { shared: true, coverage: [
    { id: "cov00001", person: "person0001", insurer: "Star Health", plan: "Family Floater", member_last4: "6789",
      valid_from: "2026-01-01", valid_until: "2027-12-31", status: "active", in_force: true }] } }));
  await page.route("**/api/v1/claims/sent**", async (r) => {
    if (r.request().method() === "POST") {
      sent = JSON.parse(r.request().postData() ?? "{}");
      return r.fulfill({ status: 422, contentType: "application/json", body: JSON.stringify({
        code: "VALIDATION_FAILED", title: "Validation failed", fields: ["coverage_not_shared"] }) });
    }
    return r.fulfill({ json: { claims: [{ id: "c1", claim_no: "CLM-AAAA1111", payer: "Star Health", payer_ref: "payer0001",
      patient: "person0001", patient_name: "Asha Rao", member_tail: "6789", category: "general_physician", label: "Consultation",
      amount_minor: 4500, currency: "GBP", service_date: "2026-12-20", state: "submitted", decision_reason: null, payment_ref: null,
      created_at: "2026-12-20T09:00:00Z", coverage_ref: "cov00001", policy_checked: true, consent: "agreed", attachments: [] }], next_cursor: null } });
  });
  await signIn(page, "staff", LOGINS.admin);
  await page.locator(".nav-item", { hasText: "Claims" }).click();
  const policy = page.getByLabel("The patient's policy on file");
  await expect(policy.locator("option", { hasText: "Star Health · Family Floater · ····6789" })).toHaveCount(1, { timeout: 60_000 });
  await expect(page.getByText("Made against the patient's policy on file.")).toBeVisible();
  await policy.selectOption("cov00001");
  await expect(page.getByText("The member id is taken from the policy.")).toBeVisible();
  await expect(policy.locator("xpath=ancestor::form").getByLabel(/^Member id/)).toHaveCount(0);
  await page.getByLabel(/What was done/).fill("Consultation");
  await page.getByLabel("Amount").fill("45.00");
  await page.getByRole("button", { name: "Send claim", exact: true }).click();
  await expect(page.getByText("The patient has not shared their insurance details with the clinic.")).toBeVisible();
  expect(sent).toMatchObject({ coverage: "cov00001", member_id: "" });
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await policy.scrollIntoViewIfNeeded();
  await page.screenshot({ path: "test-results/claim-policy-320.png" });
});
