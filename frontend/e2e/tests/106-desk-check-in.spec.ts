import { expect, test, type Page } from "@playwright/test";
import { APPS, LOGINS, ORG, PASSWORD, signIn } from "../helpers";

// Robot 106: front-desk check-in (DEV-901). Reception shows today's QR on the Today page (a real code
// from the server); a patient who opens the scanned address signs in and is checked in, and the Today
// board shows "Checked in: confirm arrival" with Arrived to press. The patient's appointment and the
// check-in answer are given by the robot; the code, the time window and who may check in are covered
// by tests/test_check_in.py.

const CODE = "AbCdEfGhIjKlMnOpQrStUvWxk1" + "0123456789abcdef01234567";
const iso = (d: Date) => d.toISOString().replace(/\.\d{3}Z$/, "+00:00");
const inMinutes = (m: number) => new Date(Date.now() + m * 60_000);

function booking(id: string, extra: Record<string, unknown> = {}) {
  const start = inMinutes(20);
  return {
    id, status: "confirmed", created_at: iso(inMinutes(-600)), person: "person-1",
    service: { id: "svc", name: "General Physician", mode: "in_person" },
    organization: { id: "org", name: "E2E Clinic" },
    location: { id: "loc", name: "Main Block", address: "1 Demo Road" },
    starts_at: iso(start), ends_at: iso(inMinutes(35)), local_start: start.toISOString().slice(0, 19), local_zone: "UTC",
    provider: { id: "doc", name: "Dr Robot", verified: true }, rescheduled_from: null,
    attendance: null, pending_change: null, running_late: null, checked_in_at: null, patient_name: "Robot Patient", ...extra,
  };
}

async function signInWithPassword(page: Page) {
  await page.getByRole("button", { name: "Sign in with a password instead" }).click();
  await page.getByLabel("Organization").fill(ORG);
  await page.getByLabel("Email").fill(LOGINS.patient);
  await page.getByLabel("Password", { exact: true }).fill(PASSWORD);
  await page.getByRole("button", { name: "Log In", exact: true }).click();
}

test("reception shows today's check-in QR on the Today page", async ({ page }) => {
  await signIn(page, "staff", LOGINS.admin);
  await page.locator(".nav-item", { hasText: "Today" }).first().click();
  const card = page.getByRole("region", { name: "Front-desk check-in" }).or(page.locator(".card", { hasText: "Front-desk check-in" })).first();
  await expect(card).toBeVisible({ timeout: 30_000 });
  await card.getByRole("button", { name: "Show check-in code" }).click();
  const qr = card.getByRole("img", { name: /Check-in code for/ });
  await expect(qr).toBeVisible();
  expect(await qr.getAttribute("src")).toContain("data:image/svg+xml");
  await expect(card.getByText("Scan to check in")).toBeVisible();
  await expect(card.getByText(/works today only/)).toBeVisible();
});

test("a patient scans, signs in and is checked in; reception sees it", async ({ page, browser }) => {
  let checked: string | null = null;
  await page.route("**/api/v1/bookings", (r) => r.request().method() === "GET"
    ? r.fulfill({ json: { bookings: [booking("bk-now", { checked_in_at: checked })] } }) : r.fallback());
  await page.route("**/api/v1/check-in", async (r) => {
    expect((r.request().postDataJSON() as { code: string }).code).toBe(CODE);
    checked = iso(new Date());
    await r.fulfill({ json: { booking: booking("bk-now", { checked_in_at: checked }) } });
  });
  await page.goto(`${APPS.patient}/c/${CODE}`);
  await expect(page.getByText("Sign in to check in for your appointment.")).toBeVisible();
  expect(page.url()).not.toContain(CODE);
  await signInWithPassword(page);
  await expect(page.getByText(/You are checked in for General Physician/)).toBeVisible({ timeout: 30_000 });
  await expect(page.getByLabel("The appointment from your message")).toContainText("You checked in at");

  const staff = await browser.newPage();
  await staff.route("**/api/v1/bookings", (r) => r.request().method() === "GET"
    ? r.fulfill({ json: { bookings: [booking("bk-now", { checked_in_at: checked })] } }) : r.fallback());
  await signIn(staff, "staff", LOGINS.admin);
  await staff.locator(".nav-item", { hasText: "Today" }).first().click();
  const row = staff.getByRole("region", { name: "Today" }).getByRole("row", { name: /Robot Patient/ });
  await expect(row.getByText("Checked in: confirm arrival")).toBeVisible({ timeout: 30_000 });
  await expect(row.getByRole("button", { name: "Arrived" })).toBeVisible();     // before the start time too
  await staff.close();
});

test("no appointment to check in says so plainly", async ({ page }) => {
  await page.route("**/api/v1/check-in", (r) => r.fulfill({
    status: 409, json: { code: "CONFLICT_VERSION", title: "Conflict", fields: ["appointment"] } }));
  await page.goto(`${APPS.patient}/c/${CODE}`);
  await signInWithPassword(page);
  await expect(page.getByText(/could not find an appointment to check in here/)).toBeVisible({ timeout: 30_000 });
});
