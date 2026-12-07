import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { LOGINS, signIn } from "../helpers";

// Robot 34: the Integrations page says why a held lab message closed on its own. Making one takes a
// lab system's signed messages, so the list is given by the robot; the rules are covered by backend
// tests (test_fhir_out_of_date.py).
test("staff see why an out-of-date lab message was not applied", async ({ page }) => {
  test.setTimeout(120_000);
  await page.route("**/api/v1/staff/fhir/quarantine*", (r) => r.fulfill({ json: { next_cursor: null, items: [
    { public_id: "robot-old", delivery_id: "robot-0001", partner_label: "E2E Lab system", partner_client_id: "robot-client",
      resource_type: "DiagnosticReport", partner_ref: "rep-901", body_digest: "0123456789abcdef", issues: [], state: "superseded",
      created_at: "2026-12-07T09:00:00+00:00", decided_at: "2026-12-07T10:00:00+00:00", decided_by: "system", decision_note: "newer_result" },
  ] } }));
  await signIn(page, "staff", LOGINS.admin);
  await page.locator(".nav-item", { hasText: "Integrations" }).first().click();
  const why = page.getByText("A newer result was filed for this order, so this message was not applied.");
  await expect(why).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText("Closed, out of date")).toBeVisible();
  await expect(page.getByRole("button", { name: "Try again" })).toHaveCount(0);
  const result = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(result.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await why.scrollIntoViewIfNeeded();
  await page.screenshot({ path: "test-results/out-of-date-wide.png" });
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await why.scrollIntoViewIfNeeded();
  await page.screenshot({ path: "test-results/out-of-date-320.png" });
});
