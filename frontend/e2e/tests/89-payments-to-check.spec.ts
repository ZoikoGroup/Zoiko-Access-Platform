import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { LOGINS, signIn } from "../helpers";

// Robot 89: Finance sees online payments with no final answer for a while, asks the provider again,
// and the payment leaves the list (DEV-737, G-03). The server is stubbed; "never charged twice" is
// proved in backend/tests/test_payments.py.
test("Finance asks the provider again about a payment with no answer", async ({ page }) => {
  test.setTimeout(200_000);
  type P = { public_id: string; invoice_number: string; provider: string; provider_ref: string; amount_minor: number;
    currency: string; status: string; attempts: number; created_at: string; waiting_minutes: number };
  let rows: P[] = [{ public_id: "p1", invoice_number: "INV-0007", provider: "stripe", provider_ref: "", amount_minor: 5000,
    currency: "GBP", status: "unknown", attempts: 1, created_at: "2026-12-21T08:00:00Z", waiting_minutes: 52 }];
  await page.route("**/api/v1/staff/billing/payments/to-check", (r) => r.fulfill({ json: { payments: rows, after_minutes: 15 } }));
  await page.route("**/api/v1/staff/billing/payments/p1/check", (r) => { const was = rows[0]; rows = []; return r.fulfill({ json: { payment: { ...was, status: "succeeded" } } }); });
  await signIn(page, "staff", LOGINS.admin);
  await page.locator(".nav-item", { hasText: "Billing" }).first().click();
  const card = page.locator(".card", { hasText: "Payments to check" });
  await expect(card).toBeVisible({ timeout: 60_000 });
  await expect(card.getByText("INV-0007")).toBeVisible();
  await expect(card.getByText("waiting 52 min")).toBeVisible();
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await card.evaluate((e) => e.scrollIntoView({ block: "start" }));
  await page.screenshot({ path: "test-results/payments-to-check-320.png" });
  await card.getByRole("button", { name: /Ask the provider again about bill INV-0007/ }).click();
  await expect(page.getByText("Bill INV-0007: the provider says it was paid")).toBeVisible();
});
