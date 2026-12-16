import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { LOGINS, signIn } from "../helpers";

// Robot 64: after a merge is undone, staff see what was added while the two records were one
// (GHE-06 AT-12). The case is mocked; the rules are covered by test_identity_merge.py.
test("an undone merge lists the records to check", async ({ page }) => {
  test.setTimeout(150_000);
  const person = (id: string, initials: string) => ({ id, initials, birth_year: "1990", phone_end: "21", at_this_clinic: true });
  const one = {
    public_id: "case-0001", ref_no: "MC-0001", state: "split_review",
    factors: { name: "match", birth_date: "match", phone: "differs" }, flags: [], confidence: "high",
    critical: false, recheck_requested: false, first_reviewer: "", you_agreed_first: false,
    created_at: "2026-12-11T09:00:00Z", updated_at: "2026-12-12T09:00:00Z",
    people: [person("person-a", "A. R."), person("person-b", "A. R.")], history: [], chain_ok: true, merge: null,
    repair: { kept: "person-a", added: { "scheduling.Booking": 2, "messaging.Thread": 1 }, checked_by: "", checked_at: null },
  };
  await page.route("**/api/v1/staff/matches", (r) => r.fulfill({ json: { cases: [one], can_decide: true } }));
  await signIn(page, "staff", LOGINS.admin);
  await page.locator(".nav-item", { hasText: "Duplicates" }).click();
  const button = page.getByRole("button", { name: /I have checked these/ });
  await expect(button).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText("Appointments: 2")).toBeVisible();
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await button.evaluate((e) => e.scrollIntoView({ block: "center" }));
  await page.screenshot({ path: "test-results/merge-repair-wide.png" });
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await button.evaluate((e) => e.scrollIntoView({ block: "center" }));
  await page.screenshot({ path: "test-results/merge-repair-320.png" });
});
