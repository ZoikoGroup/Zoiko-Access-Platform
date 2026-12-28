import { expect, test } from "@playwright/test";
import { LOGINS, signIn } from "../helpers";

// Robot 102: "running late" (DEV-895). The patient tells the clinic from Appointments; reception sees
// it on the new Today board and can record a late call taken by phone. The server's answers are given
// by the robot (an appointment an hour from now is not something the test clinic has); the route,
// its window and who may use it are covered by tests/test_running_late.py.

const inMinutes = (m: number) => new Date(Date.now() + m * 60_000);
const iso = (d: Date) => d.toISOString().replace(/\.\d{3}Z$/, "+00:00");
const local = (d: Date) => d.toISOString().slice(0, 19);

function booking(id: string, startsIn: number, extra: Record<string, unknown> = {}) {
  const start = inMinutes(startsIn);
  return {
    id, status: "confirmed", created_at: iso(inMinutes(-600)), person: "person-1",
    service: { id: "svc", name: "General Physician", mode: "in_person" },
    organization: { id: "org", name: "E2E Clinic" },
    location: { id: "loc", name: "Main Block", address: "1 Demo Road" },
    starts_at: iso(start), ends_at: iso(inMinutes(startsIn + 15)), local_start: local(start), local_zone: "UTC",
    provider: { id: "doc", name: "Dr Robot", verified: true }, rescheduled_from: null,
    attendance: null, pending_change: null, running_late: null, ...extra,
  };
}

test("the patient says they are running late and the clinic's Today board shows it (DEV-895)", async ({ page, browser }) => {
  test.setTimeout(150_000);
  // --- the patient ---------------------------------------------------------------------------------
  let late: { minutes: number; said_at: string } | null = null;
  const sent: number[] = [];
  await page.route("**/api/v1/bookings/bk-soon/running-late", async (r) => {
    const { minutes } = r.request().postDataJSON() as { minutes: number };
    sent.push(minutes);
    late = minutes ? { minutes, said_at: iso(new Date()) } : null;
    await r.fulfill({ json: { booking: booking("bk-soon", 60, { running_late: late }) } });
  });
  await page.route("**/api/v1/bookings", (r) => r.request().method() === "GET"
    ? r.fulfill({ json: { bookings: [booking("bk-soon", 60, { running_late: late }), booking("bk-later", 60 * 24 * 3)] } })
    : r.fallback());
  await signIn(page, "patient", LOGINS.patient);
  await page.locator(".nav-item", { hasText: "Appointments" }).first().click();

  // Only the appointment within the next three hours offers it.
  const ask = page.getByRole("button", { name: "Running late?" });
  await expect(ask).toHaveCount(1, { timeout: 30_000 });
  await ask.click();
  await page.getByLabel("About how late?").selectOption("20");
  await expect(page.getByText("Your appointment time stays the same.", { exact: false })).toBeVisible();
  await page.getByRole("button", { name: "Tell the clinic" }).click();
  await expect(page.getByText("You told the clinic you will be about 20 minutes late.")).toBeVisible();
  expect(sent).toEqual([20]);
  // Taking it back sends 0.
  await page.getByRole("button", { name: "I will be on time now" }).click();
  await expect(page.getByRole("button", { name: "Running late?" })).toBeVisible();
  expect(sent).toEqual([20, 0]);

  // --- reception -----------------------------------------------------------------------------------
  const staff = await browser.newPage();
  const phoned: number[] = [];
  const board = [
    booking("bk-late", 30, { patient_name: "Asha Late", running_late: { minutes: 20, said_at: iso(inMinutes(-5)) } }),
    booking("bk-due", -10, { patient_name: "Ravi Due" }),
    booking("bk-came", -40, { patient_name: "Meera Came", attendance: "attended" }),
    booking("bk-next", 90, { patient_name: "Kiran Next" }),
  ];
  await staff.route("**/api/v1/bookings/bk-next/running-late", async (r) => {
    phoned.push((r.request().postDataJSON() as { minutes: number }).minutes);
    await r.fulfill({ json: { booking: board[3] } });
  });
  await staff.route("**/api/v1/bookings", (r) => r.request().method() === "GET"
    ? r.fulfill({ json: { bookings: board } }) : r.fallback());
  await signIn(staff, "staff", LOGINS.admin);
  await staff.locator(".nav-item", { hasText: /^Today$/ }).first().click();
  await expect(staff).toHaveURL(/\/portal\/hospital\/today$/);
  await expect(staff.getByText("does not lead to a page", { exact: false })).toHaveCount(0);

  const table = staff.getByRole("region", { name: "Today" });
  await expect(table).toBeVisible({ timeout: 30_000 });
  const row = (name: string) => table.getByRole("row").filter({ hasText: name });
  await expect(row("Asha Late")).toContainText("About 20 min late");
  await expect(row("Ravi Due")).toContainText("Due now");
  await expect(row("Meera Came")).toContainText("Arrived");
  await expect(row("Kiran Next")).toContainText("Later today");
  // Arrived / Did not come only once the time has started.
  await expect(row("Ravi Due").getByRole("button", { name: "Did not come" })).toBeVisible();
  await expect(row("Kiran Next").getByRole("button", { name: "Did not come" })).toHaveCount(0);
  // A late call taken by phone.
  await row("Kiran Next").getByLabel("Minutes late for Kiran Next").selectOption("30");
  await row("Kiran Next").getByRole("button", { name: "Phoned: running late" }).click();
  await expect.poll(() => phoned).toEqual([30]);
  await staff.close();
});
