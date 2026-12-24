import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { LOGINS, signIn } from "../helpers";

// Robot 96: a late, older partner update is held and says why (GHE-13 T-37, DEV-746). The list is
// given by the robot; the rule is covered by test_source_versions.py.
test("staff see why an older partner update was held", async ({ page }) => {
  test.setTimeout(150_000);
  const row = (id: string, state: string, reason: string) => ({ public_id: id, client_label: "Imaging partner",
    event_type: "partner.workflow.progress.v1", state, reason, created_at: "2026-12-23T09:30:00Z" });
  await page.route("**/api/v1/staff/integrations/inbound**", (r) => r.fulfill({ json: { events: [
    row("evt1", "quarantined", "workflow_source_old"), row("evt2", "quarantined", "workflow_source_missing"),
    row("evt3", "received", ""),
  ], next_cursor: null } }));
  await signIn(page, "staff", LOGINS.admin);
  await page.locator(".nav-item", { hasText: "Integrations" }).first().click();
  const old = page.getByText("An older version than one already used: held so it cannot undo a newer update.");
  await expect(old).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText("This partner named versions before, and this message names none.")).toBeVisible();
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await old.scrollIntoViewIfNeeded();
  await page.screenshot({ path: "test-results/source-versions-320.png" });
});
