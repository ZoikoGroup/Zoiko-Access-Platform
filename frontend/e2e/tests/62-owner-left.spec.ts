import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { LOGINS, signIn } from "../helpers";

// Robot 62: a journey whose owner left is handed to an administrator, who is told why (GHE-12
// WF-T42). The robot gives the escalation; the rule is covered by test_journey_owner_left.py.
test("the clinic is told a journey has moved to another owner", async ({ page }) => {
  test.setTimeout(200_000);
  const escalation = {
    public_id: "robot-escalation", instance: "robot-instance", owner: "o", status: "open", attempts: 0,
    created_at: "2026-12-11T09:00:00Z", reason: "owner_left", subject: "subject-0001",
  };
  await page.route("**/api/v1/staff/workflows/escalations", (r) => r.fulfill({ json: { escalations: [escalation] } }));
  await signIn(page, "staff", LOGINS.admin);
  await page.locator(".nav-item", { hasText: "Workflow engine" }).click();
  const line = page.getByText("subject-0001 belonged to someone who can no longer act");
  await expect(line).toBeVisible({ timeout: 60_000 });
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await line.evaluate((e) => e.scrollIntoView({ block: "center" }));
  await page.screenshot({ path: "test-results/owner-left-wide.png" });
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await line.evaluate((e) => e.scrollIntoView({ block: "center" }));
  await page.screenshot({ path: "test-results/owner-left-320.png" });
});
