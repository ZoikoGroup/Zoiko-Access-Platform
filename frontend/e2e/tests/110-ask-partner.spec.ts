import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { LOGINS, signIn } from "../helpers";

// Robot 110: staff ask a partner that worked on a workflow for an update (GHE-16 TC57, DEV-769).
// The server is stubbed; the rules are covered by test_partner_update_request.py.
test("staff can ask a partner for an update and are told who was asked", async ({ page }) => {
  test.setTimeout(150_000);
  const instance = { public_id: "wf-robot-1", definition: "Lab order", definition_version: 1, journey: "lab_order",
    subject_ref: "ord-1", state: "in_progress", overlay: "clear", owner: "someone", owner_name: "Dr Robot",
    version: 3, open_escalations: 0, timers: [], path: ["requested", "accepted", "in_progress", "output_available", "closed"],
    output: null };
  const answers = [{ asked: 1, already_asked: 0 }, { asked: 0, already_asked: 1 }, { asked: 0, already_asked: 0 }];
  let calls = 0;
  await page.route(/\/api\/v1\/staff\/workflows(\?.*)?$/, (r) => r.fulfill({ json: { instances: [instance] } }));
  await page.route("**/api/v1/staff/workflows/wf-robot-1/ask-partner", (r) => r.fulfill({ json: answers[Math.min(calls++, 2)] }));
  await signIn(page, "staff", LOGINS.admin);
  await page.locator(".nav-item", { hasText: "Workflow engine" }).click();
  const ask = page.getByRole("button", { name: "Ask partner for an update" }).first();
  await expect(ask).toBeVisible({ timeout: 60_000 });
  await ask.click();
  await expect(page.getByRole("status").filter({ hasText: "Asked 1 partner(s) for an update" }).first()).toBeVisible();
  await expect(page.getByText("nothing about the patient").first()).toBeVisible();
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await ask.click();
  await expect(page.getByText("The partner was already asked in the last hour.").first()).toBeVisible();
  await ask.click();
  await expect(page.getByText("No partner has worked on this yet, so there is nobody to ask.").first()).toBeVisible();
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await ask.scrollIntoViewIfNeeded();
  await page.screenshot({ path: "test-results/ask-partner-320.png" });
  await page.unrouteAll({ behavior: "ignoreErrors" });
});
