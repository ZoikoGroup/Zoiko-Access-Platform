import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { LOGINS, PLATFORM, signIn } from "../helpers";

// Robot 115: a statement can name conditions a capability is not approved for; a doctor flags a
// patient with a coded condition; the patient sees the label (GHE-08 AT07, DEV-786). The server is
// stubbed; the rules are in backend/tests/test_condition_flags.py.
const CODES = { pregnancy: "Pregnancy", cardiac: "Heart condition", diabetes: "Diabetes" };

async function clean(page: Page, name: string) {
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await page.screenshot({ path: `test-results/${name}-320.png` });
}

test("a safety officer names the conditions a capability is not approved for", async ({ page }) => {
  test.setTimeout(150_000);
  const row = {
    public_id: "robot-purpose", capability: "booking", version: 1, statement: "Lets patients book an appointment with a clinic.",
    classification: "administrative", intended_users: "Patients and clinic staff", legal_manufacturer: "",
    allowed_roles: [], allowed_specialties: [], min_age: null, max_age: null, excluded_conditions: ["pregnancy", "cardiac"],
    status: "approved", note: "", created_at: "2026-12-01T00:00:00+00:00", reclassifies: false, reviews: 0, reviews_needed: 1, rto_minutes: null,
  };
  let sent: Record<string, unknown> = {};
  await page.route("**/api/v1/platform/purposes", async (r) => {
    if (r.request().method() === "POST") { sent = r.request().postDataJSON(); return r.fulfill({ status: 201, json: { purpose: row } }); }
    return r.fulfill({ json: { purposes: [row], capabilities: ["booking", "messaging"], conditions: CODES } });
  });
  await signIn(page, "platform", process.env.E2E_PLATFORM_LOGIN ?? PLATFORM.asker, PLATFORM.org, PLATFORM.password);
  await page.getByRole("button", { name: "Intended purposes", exact: true }).first().click();
  await expect(page.getByText("Not for patients flagged: Pregnancy, Heart condition.")).toBeVisible({ timeout: 60_000 });
  const group = page.getByRole("group", { name: /Not approved for patients flagged with/ });
  await group.getByLabel("Diabetes").check();
  await group.getByLabel("Pregnancy").check();
  await page.getByLabel("Capability").selectOption({ index: 1 });
  await page.getByLabel(/^Class/).selectOption("administrative");
  await page.getByLabel("What it is for").fill("Lets patients book an appointment with a clinic.");
  await page.getByLabel("Who uses it").fill("Patients and clinic staff");
  await page.getByRole("button", { name: /propose/i }).first().click();
  await expect.poll(() => sent.excluded_conditions).toEqual(["diabetes", "pregnancy"]);
  await group.evaluate((e) => e.scrollIntoView({ block: "center" }));
  await clean(page, "condition-statement");
  await page.unrouteAll({ behavior: "ignoreErrors" });
});

test("a doctor flags and clears a condition from the patient list", async ({ page }) => {
  test.setTimeout(150_000);
  let flags: { id: string; code: string; label: string; status: string; set_at: string }[] = [];
  let posted: Record<string, unknown> | null = null;
  await page.route("**/api/v1/clinician/patients", (r) => r.fulfill({ json: { patients: [
    { id: "p1", patient_name: "Asha Rao", basis: "appointment", since: "2026-11-02T09:00:00Z", appointments: 2 }] } }));
  await page.route("**/api/v1/clinician/patients/p1/conditions", async (r) => {
    if (r.request().method() === "POST") {
      posted = r.request().postDataJSON();
      flags = [{ id: "c1", code: "pregnancy", label: "Pregnancy", status: "active", set_at: "2026-12-31T08:00:00Z" }];
      return r.fulfill({ status: 201, json: { condition: flags[0] } });
    }
    return r.fulfill({ json: { conditions: flags, codes: CODES } });
  });
  await page.route("**/api/v1/clinician/conditions/c1/clear", (r) => {
    flags = flags.map((f) => ({ ...f, status: "cleared" }));
    return r.fulfill({ json: { condition: flags[0] } });
  });
  await signIn(page, "doctor", LOGINS.doctor);
  await page.locator(".nav-item", { hasText: "Patients" }).first().click();
  await page.getByRole("button", { name: /Flags/ }).click();
  await expect(page.getByRole("heading", { name: "Condition flags for Asha Rao" })).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText("No flags.")).toBeVisible();
  await page.getByLabel("Add a flag").selectOption({ label: "Pregnancy" });
  await page.getByRole("button", { name: "Set the flag" }).click();
  await expect.poll(() => posted).toEqual({ code: "pregnancy" });
  await expect(page.getByText("Flagged", { exact: true })).toBeVisible();
  await expect(page.getByLabel("Add a flag").locator("option", { hasText: "Pregnancy" })).toHaveCount(0);   // already set
  await clean(page, "condition-doctor");
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.getByRole("button", { name: /Clear/ }).click();
  await expect(page.getByText("Cleared", { exact: true })).toBeVisible();
  await page.unrouteAll({ behavior: "ignoreErrors" });
});

test("a patient sees the conditions their doctor recorded", async ({ page }) => {
  test.setTimeout(150_000);
  await page.route("**/api/v1/my/conditions", (r) => r.fulfill({ json: { conditions: [
    { id: "c1", code: "diabetes", label: "Diabetes", set_at: "2026-12-30T08:00:00Z" }] } }));
  await signIn(page, "patient", LOGINS.patient);
  await page.locator(".nav-item", { hasText: "My Health Records" }).first().click();
  await expect(page.getByText("Conditions your doctor has recorded")).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText("Diabetes", { exact: true })).toBeVisible();
  await expect(page.getByText("Recorded on 2026-12-30")).toBeVisible();
  await clean(page, "condition-patient");
  await page.unrouteAll({ behavior: "ignoreErrors" });
});
