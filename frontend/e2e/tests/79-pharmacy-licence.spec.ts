import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { PLATFORM, signIn } from "../helpers";

// Robot 79: a live pharmacy partner waits for its local licence to be seen, as a fifth check, and a
// laboratory has no such row (GHE-13 T-31, DEV-719). The server is stubbed; the rule itself is
// test_partner_checklist.py.
test("a support person records a pharmacy's licence and a laboratory has no licence row", async ({ page }) => {
  test.setTimeout(150_000);
  const row = (id: string, label: string, kind: string, checks: Record<string, boolean>) => ({
    public_id: id, label, key_id: `pc.${id}.0001`, allowed_types: [kind], state: "pending", customer_ref: "cust1",
    customer_name: "Robot Clinic", created_at: "2026-12-18T09:00:00Z", checks });
  const four = { identity: true, legal: true, security: true, sandbox_test: true };
  let pharmacy = row("ph1", "City Pharmacy", "partner.pharmacy.", { ...four, licence: false });
  const lab = row("lab1", "City Lab", "partner.lab.", four);
  const sent: Record<string, unknown>[] = [];
  await page.route("**/api/v1/platform/partner-checks", (r) => r.fulfill({ json: { partners: [pharmacy, lab] } }));
  await page.route("**/api/v1/platform/partner-checks/cust1/ph1/licence", (r) => {
    sent.push(r.request().postDataJSON());
    pharmacy = { ...pharmacy, checks: { ...four, licence: true } };
    return r.fulfill({ json: { client: {} } });
  });
  await signIn(page, "platform", "vikram@zoiko.example", PLATFORM.org, PLATFORM.password);   // support (R11)
  await page.locator(".nav-item", { hasText: "Partner checks" }).click();
  const licenceBox = page.getByLabel(/Local licence check note for City Pharmacy/i);
  await expect(licenceBox).toBeVisible({ timeout: 60_000 });
  await expect(page.getByLabel(/Local licence check note for City Lab/i)).toHaveCount(0);   // no such check for a laboratory
  await licenceBox.fill("Saw the licence from the regulator, valid to 2028");
  await page.getByRole("button", { name: /Record local licence check/i }).click();
  await expect(page.getByText("Recorded").first()).toBeVisible();
  expect(sent).toEqual([{ note: "Saw the licence from the regulator, valid to 2028" }]);
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await page.screenshot({ path: "test-results/pharmacy-licence-wide.png" });
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await page.screenshot({ path: "test-results/pharmacy-licence-320.png" });
});
