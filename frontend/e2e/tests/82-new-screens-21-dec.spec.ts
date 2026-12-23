import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import {
  addFreeTimes, API, apiToken, bearer, cancelPatientsBookings, LOGINS, patientBooksViaApi, PLATFORM, signIn,
} from "../helpers";

// Robot 82: the screens added on 21 December 2026. The rules behind them are covered by their own
// backend tests; here a person can see and use each one, it passes the accessibility scan, and it
// fits a 320-pixel screen. Where a step needs setup the robot cannot make (a second sign-in step,
// an older unlinked sender), the server's answer is given by the robot.

async function looksRight(page: Page, name: string, target: ReturnType<Page["locator"]>) {
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await target.scrollIntoViewIfNeeded();
  await page.screenshot({ path: `test-results/${name}-wide.png` });
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await target.scrollIntoViewIfNeeded();
  await page.screenshot({ path: `test-results/${name}-320.png` });
}

const SENDER = {
  public_id: "robotsender", label: "Robot Lab results", key_id: "robot.key", state: "active",
  allowed_types: ["partner.lab.", "partner.workflow."], rate_per_minute: 30, last_used_at: null,
  secret_expires_at: null, held: false, proposed_subprocessors: null, subprocessors: [], countries: [],
  contact: "", purpose: "", patient_id_authority: "", created_at: "2026-12-01T09:00:00Z", speaks_for: "",
  needs_partner_link: true, checks: { identity: true, legal: true, security: true, sandbox_test: true, licence: true },
};

test("an administrator takes a conversation out as evidence only with a reason (TC53, DEV-822)", async ({ page, request }) => {
  test.setTimeout(150_000);
  const subject = `Robot evidence ${Date.now()}`;
  const patient = bearer(await apiToken(request, LOGINS.patient));
  const made = await request.post(`${API}messages/threads`, { headers: patient, data: { subject, body: "Please keep a record of this." } });
  expect(made.status()).toBe(201);
  let asked = "";
  await page.route("**/api/v1/messages/threads/*/evidence*", (r) => {
    asked = new URL(r.request().url()).searchParams.get("reason") ?? "";
    return r.fulfill({ json: { thread: { subject }, messages: [], digest: "robot" } });
  });
  await signIn(page, "staff", LOGINS.admin);
  await page.locator(".nav-item", { hasText: "Messages" }).first().click();
  await page.locator("div", { hasText: subject }).filter({ has: page.getByRole("button", { name: "Open" }) }).last().getByRole("button", { name: "Open" }).click();
  const box = page.locator("details", { hasText: "Take out as evidence" });
  await box.locator("summary").click();
  const download = page.getByRole("button", { name: "Download as evidence" });
  await expect(download).toBeDisabled();                         // no reason, no download
  await box.getByLabel("Why it is needed").selectOption({ label: "A complaint" });
  const file = page.waitForEvent("download");
  await download.click();
  expect((await file).suggestedFilename()).toMatch(/^messages-.+\.json$/);
  expect(asked).toBe("complaint");
  await expect(page.getByRole("status").filter({ hasText: "recorded in the audit trail with its reason" })).toBeVisible();
  await looksRight(page, "evidence", box);
});

test("an older results sender with no partner named is flagged and can be linked (DEV-826)", async ({ page }) => {
  test.setTimeout(150_000);
  let linked = "";
  await page.route("**/api/v1/staff/integrations/partners", (r) => r.fulfill({ json: { clients: [SENDER] } }));
  await page.route("**/api/v1/exchange/partners", (r) => r.fulfill({ json: { partners: [{ id: "robotlaborg", name: "Robot Lab Ltd" }] } }));
  await page.route("**/api/v1/staff/integrations/partners/robotsender/speaks-for", (r) => {
    linked = (r.request().postDataJSON() as { speaks_for: string }).speaks_for;
    return r.fulfill({ json: { client: { ...SENDER, speaks_for: linked, needs_partner_link: false } } });
  });
  await signIn(page, "staff", LOGINS.admin);
  await page.locator(".nav-item", { hasText: "Integrations" }).first().click();
  const warning = page.getByText("This system sends results but no partner is named.");
  await expect(warning).toBeVisible({ timeout: 60_000 });
  const form = page.locator("form", { has: warning });
  await form.getByLabel("Results come from").selectOption({ label: "Robot Lab Ltd" });
  await form.getByRole("button", { name: "Save" }).click();
  await expect(page.getByText("Results are now accepted only for orders sent to this partner.")).toBeVisible();
  expect(linked).toBe("robotlaborg");
  await looksRight(page, "sender-link", form);
});

test("a webhook address can belong to one partner, for cancelled workflows (WF-T27, DEV-827)", async ({ page }) => {
  test.setTimeout(150_000);
  await page.route("**/api/v1/staff/integrations/partners", (r) => r.fulfill({ json: { clients: [{ ...SENDER, needs_partner_link: false }] } }));
  await signIn(page, "staff", LOGINS.admin);
  await page.locator(".nav-item", { hasText: "Integrations" }).first().click();
  const kind = page.getByLabel("Who receives it");
  await kind.selectOption({ label: "A partner's own system (workflow news)" });
  const which = page.getByLabel("Which partner");
  await expect(which).toBeVisible();
  await expect(which.locator("option", { hasText: "Robot Lab results" })).toHaveCount(1);
  await expect(page.getByText("when a workflow this partner acted on is cancelled", { exact: false })).toBeVisible();
  await looksRight(page, "partner-webhook", which);
});

test("the platform sees each journey's share and a release hold below 99% (DEV-823, DEV-825)", async ({ page }) => {
  test.setTimeout(150_000);
  const BUDGET = { target: 0.999, requests: 288, failures: 0, allowed_failures: 0.3, used: 0, remaining: 1, state: "healthy" };
  const NONE = { availability: 0, latency: 0, requests: 0 };
  await page.route("**/api/v1/platform/error-budget", (r) => r.fulfill({ json: {
    window_days: 30, budgets: { availability: BUDGET, latency: { ...BUDGET, target: 0.95 } },
    burn: { last_hour: NONE, last_6_hours: NONE }, alerts: [], exhausted: false, recording: true, runbooks: [],
    journey: { ...BUDGET, target: 0.99, runs: 300, failed_by_step: {}, last_run: { at: "2026-12-21T09:05:00+00:00", ok: true, failed_step: "" } },
    journeys: {
      find_care: { runs: 300, good: 290, share: 0.9667, last_failed_step: "clinics", target: 0.99, state: "below_target" },
      sign_in: { runs: 300, good: 300, share: 1, last_failed_step: "", target: 0.99, state: "healthy" },
    },
  } }));
  await signIn(page, "platform", PLATFORM.asker, PLATFORM.org, PLATFORM.password);
  await page.locator(".nav-item", { hasText: "Service levels" }).click();
  const list = page.locator("div", { hasText: "Journeys (the scheduled pretend user" }).last();
  await expect(list).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText("Find care")).toBeVisible();
  await expect(page.getByText("290 of 300 runs got through", { exact: false })).toBeVisible();
  await expect(page.getByText("Below target: releases are held", { exact: false })).toBeVisible();
  await expect(page.getByText("Last failure at step clinics", { exact: false })).toBeVisible();
  await looksRight(page, "journeys", list);
});

test("reception chooses the doctor of a booking that has not started (DEV-803)", async ({ page, request }) => {
  test.setTimeout(180_000);
  await cancelPatientsBookings(request);
  const { serviceId } = await addFreeTimes(request, 1);
  const booking = await patientBooksViaApi(request, serviceId);
  const doctor = (await (await request.post(`${API}auth/login`, { data: { organization: "E2E Clinic", login: LOGINS.doctor, password: "E2e-Pass-2026!" } })).json()).actor.id as string;
  try {
    await signIn(page, "staff", LOGINS.admin);
    await page.getByRole("button", { name: "Appointments", exact: true }).first().click();
    const choose = page.getByLabel(/^Doctor for the appointment on/).first();
    await expect(choose).toBeVisible({ timeout: 60_000 });
    await choose.selectOption(doctor);
    await expect.poll(async () => {
      const staff = bearer(await apiToken(request, LOGINS.admin));
      const rows = (await (await request.get(`${API}bookings`, { headers: staff })).json()).bookings as { id: string; provider?: { id: string } | null }[];
      return rows.find((b) => b.id === booking)?.provider?.id ?? "";
    }, { timeout: 30_000 }).toBe(doctor);
    await looksRight(page, "choose-doctor", choose);
  } finally {
    await cancelPatientsBookings(request);
  }
});
