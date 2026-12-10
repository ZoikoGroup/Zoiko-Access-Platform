import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { LOGINS, signIn } from "../helpers";

// Robot 39: the screens for held lab data (DEV-592). The two lists are given by the robot, so no
// partner connection or result is needed and nothing is saved.
async function sound(page: Page, name: string) {
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await page.screenshot({ path: `test-results/${name}-wide.png` });
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
}

test("a clinic can record who issues a system's patient numbers", async ({ page }) => {
  test.setTimeout(200_000);
  const client = { public_id: "pc_robot", label: "City Lab system", key_id: "pc.robot.0001", allowed_types: ["partner."], state: "active",
    rate_per_minute: 60, created_at: "2026-12-08T09:00:00Z", scopes: ["events:send"], environment: "live",
    patient_id_authority: "", checks: { identity: true, legal: true, security: true, sandbox_test: true }, last_used_at: null };
  let sent: unknown = null;
  await page.route("**/api/v1/staff/integrations/partners", (r) => r.fulfill({ json: { clients: [client] } }));
  await page.route("**/api/v1/staff/integrations/partners/pc_robot/patient-authority", (r) => {
    sent = r.request().postDataJSON();
    return r.fulfill({ json: { client: { ...client, patient_id_authority: "CityLab" } } });
  });
  await signIn(page, "staff", LOGINS.admin);
  await page.locator(".nav-item", { hasText: "Integrations" }).first().click();
  const field = page.getByLabel("Patient numbers issued by");
  await expect(field).toBeVisible({ timeout: 60_000 });
  await field.fill("CityLab");
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(page.getByText("Saved.")).toBeVisible();
  expect(sent).toEqual({ authority: "CityLab" });
  await field.scrollIntoViewIfNeeded();
  await sound(page, "authority");
  await field.scrollIntoViewIfNeeded();
  await page.screenshot({ path: "test-results/authority-320.png" });
});

test("a doctor sees that a result was not rated", async ({ page }) => {
  test.setTimeout(200_000);
  await page.route(/\/api\/v1\/exchange\/requests(\?.*)?$/, (r) => r.fulfill({ json: { requests: [{
    id: "exr_robot", kind: "lab_order", label: "Potassium", state: "result_available", urgency: "routine", partner: "City Lab",
    patient: "psn_robot", patient_name: "Robot Patient", token: "ORD-9001", decision_note: "", result_ref: "REP-1",
    result_flag: "unrated", has_summary: false, version: 1 }], next_cursor: null } }));
  await signIn(page, "doctor", LOGINS.doctor);
  await page.locator(".nav-item", { hasText: "Orders & results" }).first().click();
  const pill = page.getByText("not rated by the lab").first();
  await expect(pill).toBeVisible({ timeout: 60_000 });
  await sound(page, "unrated");
  await pill.scrollIntoViewIfNeeded();
  await page.screenshot({ path: "test-results/unrated-320.png" });
});
