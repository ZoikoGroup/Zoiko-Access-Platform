import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { LOGINS, signIn } from "../helpers";

// Robot 61: a partner that cannot connect yet says what Zoiko still has to record (GHE-04
// AT-27). The list is given by the robot; the rule is covered by test_partner_checklist.py.
test("staff see which checks a waiting partner is missing", async ({ page }) => {
  test.setTimeout(150_000);
  const client = { public_id: "robotpartner", label: "Robot Lab", key_id: "robot.key", state: "pending",
    allowed_types: ["partner.lab."], rate_per_minute: 30, last_used_at: null, secret_expires_at: null,
    old_secret_valid_until: null, held: false, proposed_subprocessors: null, subprocessors: [], countries: [],
    contact: "", purpose: "", patient_id_authority: "", created_at: "2026-12-01T09:00:00Z", checks: { identity: true, legal: false, security: true, sandbox_test: false } };
  await page.route("**/api/v1/staff/integrations/partners", (r) => r.fulfill({ json: { clients: [client] } }));
  await signIn(page, "staff", LOGINS.admin);
  await page.locator(".nav-item", { hasText: "Integrations" }).first().click();
  const line = page.getByText("This partner cannot connect yet. Zoiko still has to record: a signed contract, a passed sandbox test run.");
  await expect(line).toBeVisible({ timeout: 60_000 });
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await line.scrollIntoViewIfNeeded();
  await page.screenshot({ path: "test-results/partner-missing-wide.png" });
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await line.scrollIntoViewIfNeeded();
  await page.screenshot({ path: "test-results/partner-missing-320.png" });
});
