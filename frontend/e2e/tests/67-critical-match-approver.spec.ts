import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { LOGINS, signIn } from "../helpers";

// Robot 67: the second confirmation of a critical match is for the clinic administrator only
// (GHE-06 AT-14). The board is mocked; the rule itself is covered by test_identity.py.
const person = (id: string) => ({ id, initials: "A. R.", birth_year: "1990", phone_end: "21", at_this_clinic: true });
const pendingCase = {
  public_id: "case-0002", ref_no: "MC-0002", state: "matched_pending_auth",
  factors: { name: "match", birth_date: "match", phone: "match" }, flags: [], confidence: "high",
  critical: true, recheck_requested: false, first_reviewer: "A colleague", you_agreed_first: false,
  created_at: "2026-12-11T09:00:00Z", updated_at: "2026-12-12T09:00:00Z",
  people: [person("person-a"), person("person-b")], history: [], chain_ok: true, merge: null, repair: null,
};

for (const approver of [false, true]) {
  test(`second confirmation, administrator=${approver}`, async ({ page }) => {
    test.setTimeout(150_000);
    await page.route("**/api/v1/staff/matches", (r) =>
      r.fulfill({ json: { cases: [pendingCase], can_decide: true, can_approve: approver } }));
    await signIn(page, "staff", LOGINS.admin);
    await page.locator(".nav-item", { hasText: "Duplicates" }).click();
    const note = page.getByText("Only the clinic administrator can give this second confirmation.");
    const confirm = page.getByRole("button", { name: /are the same person/i });
    await expect(page.getByText("MC-0002").first()).toBeVisible({ timeout: 60_000 });
    if (approver) { await expect(note).toHaveCount(0); await expect(confirm.first()).toBeVisible(); }
    else { await expect(note).toBeVisible(); await expect(confirm).toHaveCount(0); }
    const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
    expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
    const tag = approver ? "approver" : "not-approver";
    await page.screenshot({ path: `test-results/critical-match-${tag}-wide.png` });
    await page.setViewportSize({ width: 320, height: 640 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
    await page.screenshot({ path: `test-results/critical-match-${tag}-320.png` });
  });
}
