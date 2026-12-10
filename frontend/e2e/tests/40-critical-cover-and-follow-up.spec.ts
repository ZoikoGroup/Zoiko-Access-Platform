import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Locator, type Page } from "@playwright/test";
import { LOGINS, PLATFORM, signIn } from "../helpers";

// Robot 40: cover for critical results and the follow-up after an incident (DEV-593). The lists are
// given by the robot, so nothing is saved; the rules are covered by test_clinical_duty.py.
async function sound(page: Page, name: string, show: Locator) {
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await show.evaluate((e) => e.scrollIntoView({ block: "center" }));
  await page.screenshot({ path: `test-results/${name}-wide.png` });
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await show.evaluate((e) => e.scrollIntoView({ block: "center" }));
  await page.screenshot({ path: `test-results/${name}-320.png` });
}

test("a clinic administrator puts a doctor on duty for critical results", async ({ page }) => {
  test.setTimeout(200_000);
  let sent: Record<string, unknown> = {};
  await page.route("**/api/v1/staff/critical-cover", (r) => r.fulfill({ json: {
    covered_now: false, shifts: [], doctors: [{ id: "doc1", name: "Dr Robot" }], partners: [{ id: "lab1", name: "City Lab" }],
    protocols: [{ id: "p1", partner_name: "City Lab", agreement: "Lab phones the duty doctor; agreement LA-7.", review_on: "2027-03-01", in_force: true }] } }));
  await page.route("**/api/v1/staff/critical-cover/shifts", (r) => {
    sent = r.request().postDataJSON();
    return r.fulfill({ status: 201, json: { shift: "s1" } });
  });
  await signIn(page, "staff", LOGINS.admin);
  await page.locator(".nav-item", { hasText: "Settings" }).first().click();
  const title = page.getByText("Critical results: who is on duty");
  await expect(title).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText("Nobody is on duty now")).toBeVisible();
  await page.getByRole("combobox", { name: /^Doctor/ }).selectOption("doc1");
  await page.getByLabel("On duty until").fill("2027-01-01T18:00");
  await page.getByRole("button", { name: "Put on duty" }).click();
  await expect.poll(() => sent.doctor).toBe("doc1");
  await sound(page, "critical-cover", page.getByRole("button", { name: "Put on duty" }));
});

test("a safety officer records the follow-up on a closed incident", async ({ page }) => {
  test.setTimeout(200_000);
  const incident = {
    id: "robot-closed", title: "Robot: results feed stopped", severity: "sev1", happened_on: "2026-12-01",
    details: "", status: "resolved", resolution: "Feed restarted.", resolved_on: "2026-12-02", recorded_by: "Zoiko system",
    resolved_by: "Asha Support", assessed_by: "", assessment_note: "", safety_impact: false, handoff_note: "",
    handoff_by: "", handoff_by_ref: "", handoff_evidence: "", handoff_checked_by: "", handoff_checked_at: null,
    owner: "", deputy: "", owner_ref: "", deputy_ref: "", acknowledged_at: null, escalated_at: null,
    all_paged_at: null, restoration_notice: "All customers were told.",
    followup_due_on: "2027-01-01", followup_at: null, followup_note: "", followup_by: "",
  };
  await page.route("**/api/v1/auth/login", async (r) => {         // the robot's login may lack the role
    const res = await r.fetch();
    const body = await res.json();
    if (body.roles?.length) body.roles = [...body.roles, { ...body.roles[0], role: "R12" }];
    await r.fulfill({ response: res, json: body });
  });
  await page.route("**/api/v1/platform/incidents", (r) => r.fulfill({ json: { incidents: [incident] } }));
  let said: Record<string, unknown> = {};
  await page.route("**/api/v1/platform/incidents/robot-closed/follow-up", (r) => {
    said = r.request().postDataJSON();
    return r.fulfill({ json: { incident } });
  });
  await signIn(page, "platform", process.env.E2E_PLATFORM_LOGIN ?? PLATFORM.asker, PLATFORM.org, PLATFORM.password);
  await page.getByRole("button", { name: "Incidents", exact: true }).first().click();
  const field = page.getByLabel("Follow-up for Robot: results feed stopped");
  await expect(field).toBeVisible({ timeout: 60_000 });
  await field.fill("Checked the next 20 results.");
  await sound(page, "follow-up", field);
  await page.getByRole("button", { name: "Record the follow-up" }).click();
  await expect.poll(() => said).toEqual({ note: "Checked the next 20 results." });
});
