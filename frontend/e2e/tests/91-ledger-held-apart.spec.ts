import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { LOGINS, signIn } from "../helpers";

// Robot 91: the ledger screen's checks name an entry that was held apart because its currency is
// unknown or differs from its bill's (DEV-739, H-04). The ledger's answer is given by the robot;
// the rule itself is in backend/tests/test_ledger_quarantine.py.
test("the ledger checks name an entry held apart for its currency", async ({ page }) => {
  test.setTimeout(180_000);
  await page.route("**/api/v1/staff/billing/ledger", (r) => r.fulfill({ json: {
    checks: { ok: false, balanced: true, problems: [
      { kind: "quarantined", number: "LE-900001", currency: "gbp", bill_currency: "", reason: "unknown" },
      { kind: "quarantined", number: "LE-900002", currency: "USD", bill_currency: "GBP", reason: "differs" },
    ] },
    trial_balance: { balanced: true, currencies: [] }, balances: [], insurers: [], can_post_history: false,
  } }));
  await signIn(page, "staff", LOGINS.admin);
  await page.getByRole("button", { name: "Ledger", exact: true }).click();
  const unknown = page.getByText(/Ledger entry LE-900001 is held apart.*"gbp" is not a currency code/);
  const differs = page.getByText(/Ledger entry LE-900002 is held apart.*it is in USD but its bill is in GBP/);
  await expect(unknown).toBeVisible({ timeout: 60_000 });
  await expect(differs).toBeVisible();
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await unknown.evaluate((e) => e.scrollIntoView({ block: "center" }));
  await page.screenshot({ path: "test-results/ledger-held-apart-320.png" });
});
