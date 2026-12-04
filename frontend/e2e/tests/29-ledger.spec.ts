import { expect, test } from "@playwright/test";
import { LOGINS, signIn } from "../helpers";

// Robot 29: the clinic's Ledger page opens with its checks, and every currency's accounts balance
// (in double entry the debits and credits are always equal).
test("the ledger opens and balances", async ({ page }) => {
  await signIn(page, "staff", LOGINS.admin);
  await page.locator(".nav-item", { hasText: "Ledger" }).click();
  await expect(page.getByRole("heading", { name: "Ledger", level: 1 })).toBeVisible();
  await expect(page.locator(".card", { hasText: "The ledger compared with the bills and the payments." })).toBeVisible();
  await expect(page.locator(".card", { hasText: "The newest entries first, with each line." })).toBeVisible();
  await expect(page.getByText("Not balanced", { exact: true })).toHaveCount(0);
  await expect(page.getByText("Debits and credits do not agree", { exact: false })).toHaveCount(0);
});
