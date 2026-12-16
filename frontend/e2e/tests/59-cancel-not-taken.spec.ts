import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { LOGINS, signIn } from "../helpers";

// Robot 59: when the booking system does not confirm a cancellation, the clinic is told to do it
// there (GHE-12 WF-T46). The list is given by the robot; the rule is covered by
// test_cancel_partner.py.
test("staff see that the booking system did not take a cancellation", async ({ page }) => {
  test.setTimeout(150_000);
  const item = { id: "robot-item", kind: "tell_cancelled", label: "Cancel it in the booking system", subject: "op1",
    created_at: "2026-12-11T09:00:00Z", due_at: "2027-01-01T09:00:00Z", overdue: false, assigned_to: "",
    assigned_to_name: "", status: "open", closed_at: null,
    appointment: { when: "2026-12-20T10:00:00", zone: "Europe/London", service: "General consult", partner_ref: "SIM-1234", asked: true } };
  await page.route("**/api/v1/staff/work", (r) => r.fulfill({ json: { me: "someone", items: [item] } }));
  await signIn(page, "staff", LOGINS.admin);
  await page.locator(".nav-item", { hasText: "Work queue" }).click();
  const line = page.getByText("The booking system did not confirm the cancellation.");
  await expect(line).toBeVisible({ timeout: 60_000 });
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await page.screenshot({ path: "test-results/cancel-not-taken-wide.png" });
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await line.scrollIntoViewIfNeeded();
  await page.screenshot({ path: "test-results/cancel-not-taken-320.png" });
});
