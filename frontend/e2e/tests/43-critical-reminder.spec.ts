import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { LOGINS, signIn } from "../helpers";

// Robot 43: a critical result still unreviewed after two hours shows that a reminder went out
// (GHE-13 T-59). The list is given by the robot; the rule is covered by test_critical_reminder.py.
test("the doctor sees that a reminder went out for an unreviewed critical result", async ({ page }) => {
  test.setTimeout(200_000);
  const request = {
    id: "robot-critical", label: "Robot: potassium panel", kind: "lab", state: "result_available",
    urgency: "routine", result_flag: "critical", result_version: 1, partner: "Robot Lab",
    patient: "robot-patient", patient_name: "Robot Patient", token: "ZK-ROBOT", result_ref: "res-robot",
    critical_reminded_at: "2026-12-09T11:00:00Z",
  };
  await page.route("**/api/v1/exchange/requests*", (r) => r.fulfill({ json: { requests: [request], next_cursor: null } }));
  await signIn(page, "doctor", LOGINS.doctor);
  await page.getByRole("button", { name: /Orders & results/ }).first().click();
  const line = page.getByRole("status").filter({ hasText: "A reminder went out at" });
  await expect(line).toBeVisible({ timeout: 60_000 });

  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await line.evaluate((e) => e.scrollIntoView({ block: "center" }));
  await page.screenshot({ path: "test-results/critical-reminder-wide.png" });
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await line.evaluate((e) => e.scrollIntoView({ block: "center" }));
  await page.screenshot({ path: "test-results/critical-reminder-320.png" });
});
