import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { LOGINS, signIn } from "../helpers";

// Robot 28: the ledger screen's held money (use it for a bill, record that it was given back) and
// what insurers owe. Held money only arises when a payment provider answers late, which the pretend
// provider never does, so the ledger's answers are given by the robot; the money rules themselves
// are covered by backend tests (test_ledger.py, test_claim_ledger.py).
const PERSON = "robot-held-patient";

test("staff use held money for a bill and record a refund", async ({ page }) => {
  test.setTimeout(180_000);   // slow on a busy CI machine
  let held = 9000;
  const sent: { apply?: unknown; refund?: unknown } = {};
  await page.route("**/api/v1/staff/billing/ledger", (r) => r.fulfill({ json: {
    checks: { ok: true, balanced: true, problems: [] },
    trial_balance: { balanced: true, currencies: [] },
    balances: held ? [{ person_ref: PERSON, patient_name: "Robot Held", currency: "GBP", owed_minor: 5000, unapplied_minor: held }] : [],
    insurers: [{ claim_no: "CLM-ROBOT001", payer: "Robot Insurer", person_ref: PERSON, patient_name: "Robot Held", currency: "GBP", owed_minor: 4500, approved_at: "2026-12-01T10:00:00+00:00" }],
    can_post_history: true,
  } }));
  await page.route("**/api/v1/staff/billing/invoices?*", (r) => r.fulfill({ json: {
    invoices: [{ public_id: "robot-bill", number: "INV-999001", person_ref: PERSON, currency: "GBP", status: "issued", balance_minor: 5000, total_minor: 5000, lines: [], credit_notes: [] }],
    can_admin: true, next_cursor: null,
  } }));
  await page.route("**/api/v1/staff/billing/ledger/apply", (r) => {
    sent.apply = r.request().postDataJSON(); held = 4000;
    return r.fulfill({ json: { invoice: { number: "INV-999001" } } });
  });
  await page.route("**/api/v1/staff/billing/ledger/refund", (r) => {
    sent.refund = r.request().postDataJSON(); held = 0;
    return r.fulfill({ json: { refunded: true, held_minor: 0 } });
  });

  await signIn(page, "staff", LOGINS.admin);
  await page.getByRole("button", { name: "Ledger", exact: true }).click();
  await expect(page.getByText("CLM-ROBOT001")).toBeVisible();
  await page.getByRole("button", { name: "Use it for this bill" }).click();
  await expect(page.getByRole("status").filter({ hasText: "INV-999001" })).toBeVisible();
  expect(sent.apply).toEqual({ invoice: "robot-bill" });

  const giveBack = page.getByRole("form", { name: "Record that it was given back" });
  await giveBack.getByLabel(/Amount/).fill("40.00");
  await giveBack.getByLabel(/reference/i).fill("robot-refund-0001");
  const result = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(result.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await page.screenshot({ path: "test-results/held-money-wide.png", fullPage: true });
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await giveBack.scrollIntoViewIfNeeded();
  await page.screenshot({ path: "test-results/held-money-320.png" });
  await giveBack.getByRole("button").click();
  await expect(giveBack).toHaveCount(0);
  expect(sent.refund).toEqual({ person: PERSON, currency: "GBP", amount_minor: 4000, reference: "robot-refund-0001" });
});
