import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { LOGINS, signIn } from "../helpers";

// Robot 36: a cancelled appointment the clinic's booking system may still hold (DEV-589). Choosing a
// booking system for the shared test clinic would disturb the other robots, so the work list is
// given by the robot; the rules are covered by backend tests (test_cancel_partner.py).
test("staff are told to cancel it in the booking system and say when they have", async ({ page }) => {
  test.setTimeout(120_000);
  const item = { id: "robot-tell", kind: "tell_cancelled", label: "Cancel it in the booking system", subject: "robot-op",
    created_at: "2026-12-08T09:00:00+00:00", due_at: "2027-01-01T09:00:00+00:00", overdue: false, assigned_to: "", assigned_to_name: "",
    status: "open", closed_at: null, appointment: { when: "2026-12-20T09:00:00+05:30", zone: "Asia/Kolkata", service: "E2E General Consult", partner_ref: "SIM-ROBOT001" } };
  let told = false;
  await page.route(/\/api\/v1\/staff\/work(\?.*)?$/, (r) => r.fulfill({ json: { me: "robot", items: told ? [] : [item] } }));
  await page.route("**/api/v1/staff/work/robot-tell/partner-told", (r) => { told = true; return r.fulfill({ json: { item } }); });
  await signIn(page, "staff", LOGINS.admin);
  await page.locator(".nav-item", { hasText: "Work queue" }).first().click();
  const detail = page.getByText("Cancelled here: E2E General Consult, 2026-12-20 09:00 (Asia/Kolkata)");
  await expect(detail).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText("Their reference: SIM-ROBOT001")).toBeVisible();
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await page.screenshot({ path: "test-results/cancel-there-wide.png" });
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await detail.scrollIntoViewIfNeeded();
  await page.screenshot({ path: "test-results/cancel-there-320.png" });
  await page.getByRole("button", { name: "I have cancelled it there" }).click();
  await expect(detail).toBeHidden({ timeout: 60_000 });
});
