import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { LOGINS, signIn } from "../helpers";

// Robot 60: an audit entry says where it came from, what permission was asked and what it rests on
// (GHE-13 T-49). The entry is given by the robot; recording is covered by test_audit_viewer.py.
test("an administrator sees where an audit entry came from", async ({ page }) => {
  test.setTimeout(150_000);
  const entry = { seq: 7, at: "2026-12-11T09:00:00Z", actor: "a", actor_label: "Robot Admin", actor_kind: "facility_user",
    action: "connector.resolve", object_type: "external_operation", object_ref: "op1", outcome: "allowed", reason: "", purpose: "" };
  await page.route("**/api/v1/staff/audit?**", (r) => r.fulfill({ json: { events: [entry], next: null, families: [] } }));
  await page.route("**/api/v1/staff/audit", (r) => r.fulfill({ json: { events: [entry], next: null, families: [] } }));
  await page.route("**/api/v1/staff/audit/7", (r) => r.fulfill({ json: { event: { ...entry, request_id: "r", session: "s",
    source_service: "backend", origin: "person", policy_digest: "abc", hash: "h".repeat(64), prev: "p".repeat(64),
    sealed_ok: true, linked_ok: true, details: { scope: "write:workflow", source_ref: "CASE 4411" } } } }));
  await signIn(page, "staff", LOGINS.admin);
  await page.locator(".nav-item", { hasText: "Audit trail" }).click();
  await page.getByRole("button", { name: /^(View|Open|Details)/ }).first().click();
  await expect(page.getByText("A signed-in person (backend)")).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText("CASE 4411", { exact: true })).toBeVisible();
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await page.getByText("CASE 4411", { exact: true }).scrollIntoViewIfNeeded();
  await page.screenshot({ path: "test-results/audit-origin-320.png" });
});
