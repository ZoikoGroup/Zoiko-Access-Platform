import { expect, test } from "@playwright/test";
import { LOGINS, signIn } from "../helpers";

// Robot 107: the doctor's "I'm running behind" (DEV-902). The doctor picks a delay on My schedule and
// tells today's patients; the patient's appointment and reception's Today board show it. The schedule
// and bookings are given by the robot; who may say it, which appointments it reaches and who is told
// are covered by tests/test_doctor_running_behind.py.

const iso = (d: Date) => d.toISOString().replace(/\.\d{3}Z$/, "+00:00");
const inMinutes = (m: number) => new Date(Date.now() + m * 60_000);

function appointment(id: string, extra: Record<string, unknown> = {}) {
  const start = inMinutes(5);
  return {
    id, status: "confirmed", created_at: iso(inMinutes(-600)), person: "person-1",
    service: { id: "svc", name: "General Physician", mode: "in_person" },
    organization: { id: "org", name: "E2E Clinic" },
    location: { id: "loc", name: "Main Block", address: "1 Demo Road" },
    starts_at: iso(start), ends_at: iso(inMinutes(35)), local_start: start.toISOString().slice(0, 19), local_zone: "UTC",
    provider: { id: "doc", name: "Dr Robot", verified: true }, rescheduled_from: null,
    attendance: null, pending_change: null, running_late: null, checked_in_at: null, clinic_delay: null,
    patient_name: "Robot Patient", ...extra,
  };
}

test("the doctor says they are 30 minutes behind and can say they are on time again", async ({ page }) => {
  const said: number[] = [];
  await page.route("**/api/v1/clinician/schedule", (r) => r.fulfill({ json: { appointments: [appointment("bk-1")] } }));
  await page.route("**/api/v1/clinician/running-behind", async (r) => {
    const { minutes } = r.request().postDataJSON() as { minutes: number };
    said.push(minutes);
    await r.fulfill({ json: { minutes, changed: 1 } });
  });
  await signIn(page, "doctor", LOGINS.doctor);
  await page.getByRole("button", { name: "My schedule" }).first().click();
  const card = page.locator(".card", { hasText: "Running behind today?" }).first();
  await expect(card).toBeVisible({ timeout: 30_000 });
  await card.getByLabel("About how far behind").selectOption("30");
  await card.getByRole("button", { name: "Tell my patients" }).click();
  await expect(card.getByText("You said you are about 30 minutes behind.")).toBeVisible();
  await expect(card.getByText("Done: 1 appointment(s) updated.")).toBeVisible();
  await card.getByRole("button", { name: "I'm on time again" }).click();
  await expect(card.getByText(/You said you are about/)).toHaveCount(0);
  expect(said).toEqual([30, 0]);
});

test("the patient and reception see that the doctor is behind", async ({ page, browser }) => {
  const delayed = appointment("bk-1", { clinic_delay: { minutes: 20, said_at: iso(new Date()) } });
  await page.route("**/api/v1/bookings", (r) => r.request().method() === "GET"
    ? r.fulfill({ json: { bookings: [delayed] } }) : r.fallback());
  await signIn(page, "patient", LOGINS.patient);
  await page.locator(".nav-item", { hasText: "Appointments" }).first().click();
  await expect(page.getByText(/Your doctor is running about 20 minutes behind today/)).toBeVisible({ timeout: 30_000 });

  const staff = await browser.newPage();
  await staff.route("**/api/v1/bookings", (r) => r.request().method() === "GET"
    ? r.fulfill({ json: { bookings: [delayed] } }) : r.fallback());
  await signIn(staff, "staff", LOGINS.admin);
  await staff.locator(".nav-item", { hasText: "Today" }).first().click();
  const row = staff.getByRole("region", { name: "Today" }).getByRole("row", { name: /Robot Patient/ });
  await expect(row.getByText("Doctor about 20 min behind")).toBeVisible({ timeout: 30_000 });
  await staff.close();
});
