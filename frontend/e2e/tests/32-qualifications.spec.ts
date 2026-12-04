import { expect, test } from "@playwright/test";
import { API, LOGINS, apiToken, bearer, doctorSetsName, signIn } from "../helpers";

// Robot 32: a doctor writes down a qualification in the doctor app ("Not checked yet"); patients do
// not see it; the clinic administrator records a check in the staff app ("Checked"); patients then see
// it with the doctor, without its number; withdrawing it hides it from patients again.
const NAME = "Dr Robot Tester";

test("a doctor's qualification reaches patients only once the clinic has checked it", async ({ page, browser, request }) => {
  await doctorSetsName(request, NAME);
  const title = `Robot Diploma ${Date.now()}`;
  const number = `GMC-${Date.now()}`;
  const patient = bearer(await apiToken(request, LOGINS.patient));
  const patientSees = async () => {
    const r = await request.get(`${API}directory/doctors`, { headers: patient });
    const doctors = (await r.json()).doctors as { name: string; qualifications: { title: string; reference?: string }[] }[];
    return doctors.filter((d) => d.name === NAME).flatMap((d) => d.qualifications).filter((q) => q.title === title);
  };

  await signIn(page, "doctor", LOGINS.doctor);
  await page.locator(".nav-item", { hasText: "My qualifications" }).click();
  await page.getByLabel("Name of the qualification").fill(title);
  await page.getByLabel("Who issued it").fill("Robot Medical School");
  await page.getByLabel("Registration or certificate number (optional)").fill(number);
  await page.getByRole("button", { name: "Add qualification" }).click();
  const mine = page.locator(".appt", { hasText: title });
  await expect(mine.getByText("Not checked yet")).toBeVisible({ timeout: 30_000 });
  expect(await patientSees()).toEqual([]);                             // not checked: patients see nothing

  const admin = await (await browser.newContext()).newPage();
  await signIn(admin, "staff", LOGINS.admin);
  await admin.getByRole("button", { name: "Providers" }).click();
  await admin.getByRole("button", { name: `Qualifications of ${NAME}` }).click();
  const row = admin.locator(".appt", { hasText: title });
  await row.getByLabel(`What did you check for ${title}?`).fill("Robot: certificate seen");
  await row.getByRole("button", { name: "Record the check" }).click();
  await expect(row.getByText("Checked", { exact: true })).toBeVisible({ timeout: 30_000 });
  await expect(row).toContainText("Checked on");

  await expect.poll(async () => (await patientSees()).length).toBe(1);
  expect(JSON.stringify(await patientSees())).not.toContain(number);  // never the number

  await page.locator(".nav-item", { hasText: "My account" }).click();          // leave and come back: a fresh load
  await page.locator(".nav-item", { hasText: "My qualifications" }).click();   // the doctor sees it checked
  await expect(page.locator(".appt", { hasText: title }).getByText("Checked", { exact: true })).toBeVisible();

  await row.getByLabel(`Why withdraw ${title}?`).fill("Robot: tidy up");
  await row.getByRole("button", { name: "Withdraw" }).click();
  await expect(row.getByText("Withdrawn", { exact: true })).toBeVisible({ timeout: 30_000 });
  await expect.poll(async () => (await patientSees()).length).toBe(0);
});
