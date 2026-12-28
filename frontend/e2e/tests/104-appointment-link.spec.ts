import { expect, test, type Page } from "@playwright/test";
import { APPS, LOGINS, ORG, PASSWORD } from "../helpers";

// Robot 104: the link in an appointment message (DEV-898). Opened signed out, it shows the sign-in
// with "Sign in to see your appointment"; after signing in, the app opens Appointments with that one
// appointment marked. An expired link says so. The server's answers for the appointment are given by
// the robot; the token, its 14 days and who may open it are covered by tests/test_appointment_links.py.

const TOKEN = "AbCdEfGhIjKlMnOpQrStUvWxYz0k1" + "0123456789abcdef01234567";
const iso = (d: Date) => d.toISOString().replace(/\.\d{3}Z$/, "+00:00");
const inDays = (n: number) => new Date(Date.now() + n * 86_400_000);

function booking(id: string, days: number) {
  const start = inDays(days);
  return {
    id, status: "confirmed", created_at: iso(inDays(-3)), person: "person-1",
    service: { id: "svc", name: days === 2 ? "Blood test" : "General Physician", mode: "in_person" },
    organization: { id: "org", name: "E2E Clinic" },
    location: { id: "loc", name: "Main Block", address: "1 Demo Road" },
    starts_at: iso(start), ends_at: iso(new Date(start.getTime() + 900_000)),
    local_start: start.toISOString().slice(0, 19), local_zone: "UTC",
    provider: { id: "doc", name: "Dr Robot", verified: true }, rescheduled_from: null,
    attendance: null, pending_change: null, running_late: null,
  };
}

async function signInWithPassword(page: Page) {
  await page.getByRole("button", { name: "Sign in with a password instead" }).click();
  await page.getByLabel("Organization").fill(ORG);
  await page.getByLabel("Email").fill(LOGINS.patient);
  await page.getByLabel("Password", { exact: true }).fill(PASSWORD);
  await page.getByRole("button", { name: "Log In", exact: true }).click();
}

test("a reminder link opens that appointment after signing in (DEV-898)", async ({ page }) => {
  const opened: string[] = [];
  await page.route("**/api/v1/bookings", (r) => r.request().method() === "GET"
    ? r.fulfill({ json: { bookings: [booking("bk-other", 9), booking("bk-from-link", 2)] } })
    : r.fallback());
  await page.route("**/api/v1/appointment-links/open", async (r) => {
    opened.push((r.request().postDataJSON() as { token: string }).token);
    await r.fulfill({ json: { booking: "bk-from-link", person: "" } });
  });

  await page.goto(`${APPS.patient}/a/${TOKEN}`);
  await expect(page.getByText("Sign in to see your appointment. We will open it for you.")).toBeVisible();
  expect(page.url()).not.toContain(TOKEN);                 // the token left the address bar at once
  await signInWithPassword(page);

  const marked = page.getByLabel("The appointment from your message");
  await expect(marked).toBeVisible({ timeout: 30_000 });
  await expect(marked).toContainText("Blood test");
  await expect(marked).not.toContainText("General Physician");
  expect(opened).toEqual([TOKEN]);
  expect(new URL(page.url()).pathname).toBe("/portal/patient/appointments/bk-from-link");
  await expect(page.getByText("That link does not lead to a page", { exact: false })).toHaveCount(0);
});

test("an expired link says so and shows the appointments", async ({ page }) => {
  await page.route("**/api/v1/appointment-links/open", (r) => r.fulfill({
    status: 404, json: { code: "NOT_FOUND", title: "Not found", fields: ["expired"] } }));
  await page.goto(`${APPS.patient}/a/${TOKEN}`);
  await signInWithPassword(page);
  await expect(page.getByText("That link has expired. Your appointments are below.")).toBeVisible({ timeout: 30_000 });
  await expect(page.getByRole("heading", { name: "Appointments", exact: false }).first()).toBeVisible();
});
