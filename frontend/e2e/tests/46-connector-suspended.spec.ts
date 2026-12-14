import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Locator, type Page } from "@playwright/test";
import { LOGINS, PLATFORM, signIn } from "../helpers";

// Robot 46: what a suspended connector had in flight is a person's to settle, and whoever suspends
// is told that first (GHE-13 T-55). The robot gives the lists; the rule is covered by
// test_connector_suspension.py.
async function check(page: Page, line: Locator, name: string) {
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await line.evaluate((e) => e.scrollIntoView({ block: "center" }));
  await page.screenshot({ path: `test-results/${name}-wide.png` });
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await line.evaluate((e) => e.scrollIntoView({ block: "center" }));
  await page.screenshot({ path: `test-results/${name}-320.png` });
}

test("a clinic sees why and can settle it, but not send it again", async ({ page }) => {
  test.setTimeout(200_000);
  const op = {
    public_id: "robot-op", connector_key: "acme-booking", operation_type: "booking.confirm", subject_ref: "BK1",
    state: "dead", attempts: 1, polls: 0, partner_ref: "", last_code: "connector_suspended", last_error: "",
    created_at: "2026-12-10T09:00:00Z",
  };
  await page.route("**/api/v1/staff/connector", (r) => r.fulfill({ json: { attention: [op], waiting: [], recent: [], can_act: true } }));
  await signIn(page, "staff", LOGINS.admin);
  await page.locator(".nav-item", { hasText: "Partner systems" }).click();
  const line = page.getByText("Zoiko has suspended this partner system.");
  await expect(line).toBeVisible({ timeout: 60_000 });
  await page.getByRole("button", { name: "Settle by hand" }).click();
  await expect(page.getByRole("button", { name: "Record as confirmed" })).toBeDisabled();
  await page.getByLabel("How did you check?").selectOption("phone");
  await page.getByLabel("Their reference or ticket number").fill("CASE 4411");
  await expect(page.getByRole("button", { name: "Record as confirmed" })).toBeEnabled();
  await expect(page.getByRole("button", { name: "Try again" })).toHaveCount(0);
  await check(page, line, "suspended-staff");
  const record = page.getByRole("button", { name: "Record as refused" });
  await record.scrollIntoViewIfNeeded();
  await page.screenshot({ path: "test-results/settle-form-320.png" });
});

test("whoever suspends is told what it does", async ({ page }) => {
  test.setTimeout(200_000);
  const certification = {
    public_id: "robot-cert", connector_key: "acme-booking", profile_version: "1", stage: "live",
    enrolled_by: "a", certified_by: "b", live_by: "c", note: "", created_at: "2026-12-01T09:00:00Z",
  };
  await page.route("**/api/v1/platform/connectors", (r) => r.fulfill({ json: {
    connectors: [{ connector_key: "acme-booking", profile_version: "1", simulated: false, source: "built_in", certification }],
    can_write: true, can_attest: true, not_loaded: [], applications: [],
  } }));
  await signIn(page, "platform", process.env.E2E_PLATFORM_LOGIN ?? PLATFORM.asker, PLATFORM.org, PLATFORM.password);
  await page.getByRole("button", { name: "Partner systems", exact: true }).first().click();
  const line = page.getByText("Suspending stops all calls to this system.");
  await expect(line).toBeVisible({ timeout: 60_000 });
  await check(page, line, "suspended-platform");
});
