import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { LOGINS, signIn } from "../helpers";

// Robot 35: work left behind by somebody who was switched off (DEV-588). Switching a real account
// off would disturb the other robots, so the lists are given by the robot; the rules are covered by
// backend tests (test_departures.py).
async function checkLayout(page: Page, name: string, shown: ReturnType<Page["getByText"]>) {
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await shown.scrollIntoViewIfNeeded();
  await page.screenshot({ path: `test-results/${name}-wide.png` });
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await shown.scrollIntoViewIfNeeded();
  await page.screenshot({ path: `test-results/${name}-320.png` });
}

test("an administrator sees what still needs a person", async ({ page }) => {
  test.setTimeout(120_000);
  await page.route("**/api/v1/staff/departed-work", (r) => r.fulfill({ json: {
    appointments: [{ who: "dr.gone@example.org", when: "2026-12-20T09:00:00+05:30", zone: "Asia/Kolkata" }],
    results: [{ who: "dr.gone@example.org" }],
    care_tasks: [{ who: "", when: "2026-12-15" }],
    handoffs: [],
  } }));
  await signIn(page, "staff", LOGINS.admin);
  await page.locator(".nav-item", { hasText: "Team" }).first().click();
  const title = page.getByText("Work that still needs a person (3)");
  await expect(title).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText("Appointment still booked with them")).toBeVisible();
  await expect(page.getByText("2026-12-20 09:00 (Asia/Kolkata)")).toBeVisible();
  await checkLayout(page, "work-left-team", title);
});

test("a doctor sees why a handoff came back and gives a task a new owner", async ({ page }) => {
  test.setTimeout(150_000);
  await page.route("**/api/v1/clinician/handoffs", (r) => r.fulfill({ json: { incoming: [], colleagues: [], sent: [
    { id: "robot-handoff", person: "p1", patient_name: "Robot Patient", kind: "care", from: "d1", to: "d2", to_name: "Dr Gone", holder: "d1", holder_name: "", state: "timed_out", note: "Please take over", decline_reason: "recipient_left", offered_at: "2026-12-07T09:00:00+00:00", due_at: "2026-12-08T09:00:00+00:00" },
  ] } }));
  await page.route("**/api/v1/clinician/patients/*/care-plans", (r) => r.fulfill({ json: {
    staff: [{ id: "d3", name: "Dr Stays" }],
    plans: [{ id: "robot-plan", person: "p1", title: "Recovery", version: 1, status: "active", goals: ["Walk daily"], created_by: "d1", changed_by: "d1", updated_at: "2026-12-07T09:00:00+00:00", earlier: [],
      tasks: [{ id: "robot-task", title: "Call the patient", owner_kind: "staff", owner: "", owner_name: "", due_on: "2026-12-15", status: "open", overdue: false, done_at: null }] }],
  } }));
  let given: Record<string, unknown> = {};
  await page.route("**/api/v1/care-tasks/robot-task/owner", (r) => { given = r.request().postDataJSON(); return r.fulfill({ json: { task: {} } }); });
  await signIn(page, "doctor", LOGINS.doctor);
  await page.locator(".nav-item", { hasText: "Handoffs" }).first().click();
  const why = page.getByText("The person it was offered to no longer works here.", { exact: false });
  await expect(why).toBeVisible({ timeout: 60_000 });
  await checkLayout(page, "work-left-handoff", why);
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.locator(".nav-item", { hasText: "Care plans" }).first().click();
  const patient = page.locator("label", { hasText: /^Patient/ }).locator("select");
  await expect.poll(() => patient.locator("option").count(), { timeout: 60_000 }).toBeGreaterThan(1);
  await patient.selectOption({ index: 1 });
  const needs = page.getByText("needs an owner");
  await expect(needs).toBeVisible({ timeout: 60_000 });
  await checkLayout(page, "work-left-task", needs);
  await page.getByRole("combobox", { name: "Give to…" }).selectOption("d3");
  await expect.poll(() => given).toEqual({ owner: "d3" });
});
