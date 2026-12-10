import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { PLATFORM, signIn } from "../helpers";

// Robot 37: the on-call rota and the checked hand-off (DEV-590). An incident cannot be deleted, so
// the lists are given by the robot; the rules are covered by backend tests (test_incident_cover.py).
test("support sees the rota, who has been paged, and checks a hand-off", async ({ page }) => {
  test.setTimeout(150_000);
  const incident = {
    id: "robot-incident", title: "Robot: results feed stopped", severity: "sev1", happened_on: "2026-12-08",
    details: "", status: "open", resolution: "", resolved_on: null, recorded_by: "Zoiko system", resolved_by: "",
    assessed_by: "", assessment_note: "", safety_impact: true, handoff_note: "The lab rings critical results",
    handoff_by: "Dr Safety", handoff_by_ref: "someone-else", handoff_evidence: "Support ticket 1182",
    handoff_checked_by: "", handoff_checked_at: null, owner: "Asha Support", deputy: "Dr Safety",
    owner_ref: "a", deputy_ref: "b", acknowledged_at: null, escalated_at: "2026-12-08T09:15:00+00:00",
    all_paged_at: "2026-12-08T09:30:00+00:00", restoration_notice: "",
  };
  await page.route("**/api/v1/platform/incidents", (r) => r.fulfill({ json: { incidents: [incident] } }));
  await page.route("**/api/v1/platform/incidents/on-call-staff", (r) => r.fulfill({ json: { staff: [
    { id: "a", name: "Asha Support" }, { id: "b", name: "Dr Safety" }] } }));
  await page.route("**/api/v1/platform/on-call", (r) => r.fulfill({ json: { covered_now: false, me: "me", shifts: [
    { id: "s1", owner: "Asha Support", deputy: "Dr Safety", starts_at: "2026-12-09T09:00:00+00:00", ends_at: "2026-12-10T09:00:00+00:00" }] } }));
  let said: Record<string, unknown> = {};
  await page.route("**/api/v1/platform/incidents/robot-incident/handoff-check", (r) => {
    said = r.request().postDataJSON();
    return r.fulfill({ json: { incident } });
  });

  await signIn(page, "platform", process.env.E2E_PLATFORM_LOGIN ?? PLATFORM.asker, PLATFORM.org, PLATFORM.password);
  await page.getByRole("button", { name: "Incidents", exact: true }).first().click();
  await expect(page.getByText("Nobody is on call right now.", { exact: false })).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText("raised to everyone")).toBeVisible();
  await expect(page.getByText("Shown by: Support ticket 1182")).toBeVisible();
  await expect(page.getByRole("button", { name: "Close this incident" })).toHaveCount(0);   // not checked yet
  await page.getByRole("button", { name: "Check the hand-off" }).click();

  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await page.getByText("Open ones first, in the order to work them", { exact: false }).scrollIntoViewIfNeeded();
  await page.getByRole("button", { name: "It is in place" }).scrollIntoViewIfNeeded();
  await page.screenshot({ path: "test-results/on-call-wide.png" });
  await page.getByText("On-call rota").scrollIntoViewIfNeeded();
  await page.screenshot({ path: "test-results/on-call-rota.png" });
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await page.getByRole("button", { name: "It is in place" }).scrollIntoViewIfNeeded();
  await page.screenshot({ path: "test-results/on-call-320.png" });

  await page.getByLabel("Hand-off check for Robot: results feed stopped").fill("Rang the lab");
  await page.getByRole("button", { name: "It is in place" }).click();
  await expect.poll(() => said).toEqual({ in_place: true, note: "Rang the lab" });
});
