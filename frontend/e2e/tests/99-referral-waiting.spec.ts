import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { LOGINS, signIn } from "../helpers";

// Robot 99: an accepted referral puts the patient on the waiting list, and both screens say so
// (DEV-750). The lists are given by the robot; the rule is covered by test_referral_booking.py.
test("an accepted referral shows it is on the waiting list, and the entry says where it came from", async ({ page }) => {
  test.setTimeout(150_000);
  const side = { id: "x", name: "Dr Mehta" };
  await page.route("**/api/v1/referrals/incoming", (r) => r.fulfill({ json: { referrals: [{
    id: "ref00001", patient: "person0001", patient_name: "Asha Rao", state: "accepted", on_waiting_list: true,
    urgency: "urgent", reason: "Needs a cardiology review", decision_reason: "", decided_at: "2026-12-23T09:00:00Z",
    created_at: "2026-12-22T09:00:00Z", referrer: side, from_organization: { id: "o1", name: "North Clinic" },
    service: { id: "s1", name: "Cardiology" }, organization: { id: "o2", name: "Demo Clinic" },
    acknowledged_at: "2026-12-23T08:00:00Z", escalated: false, owner: side, responsible: side, journey: "accepted" }] } }));
  await page.route((u) => u.pathname === "/api/v1/staff/waitlist", (r) => r.fulfill({ json: { entries: [{
    id: "w1", patient: "person0001", patient_name: "Asha Rao", state: "waiting", place: 1, joined_at: "2026-12-23T09:00:00Z",
    offered_at: null, service: { id: "s1", name: "Cardiology" }, organization: { id: "o2", name: "Demo Clinic" },
    priority: 2, priority_reason: "clinical_urgency", from_referral: true }], next_cursor: null } }));
  await signIn(page, "staff", LOGINS.admin);
  await page.locator(".nav-item", { hasText: "Referrals" }).click();
  await expect(page.getByText("Accepted: the patient is on this clinic's waiting list")).toBeVisible({ timeout: 60_000 });
  await page.screenshot({ path: "test-results/referral-waiting-ref-320.png" });
  await page.locator(".nav-item", { hasText: "Waiting list" }).click();
  await expect(page.getByText("From an accepted referral")).toBeVisible({ timeout: 60_000 });
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await page.getByText("From an accepted referral").scrollIntoViewIfNeeded();
  await page.screenshot({ path: "test-results/referral-waiting-320.png" });
});
