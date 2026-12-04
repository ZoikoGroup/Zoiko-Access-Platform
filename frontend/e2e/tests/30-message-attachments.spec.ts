import { expect, test } from "@playwright/test";
import { LOGINS, signIn } from "../helpers";

// Robot 30: a patient sends the clinic a message with a file; the picker refuses more than three
// files at once; clinic staff open the conversation, download the same file and answer with a file
// of their own; the patient sees the clinic's file in the conversation.
const file = (name: string, text: string) => ({ name, mimeType: "text/plain", buffer: Buffer.from(text) });

test("a patient and the clinic send each other files with their messages", async ({ page, browser }) => {
  const subject = `Robot attachment ${Date.now()}`;
  const note = `Robot note ${Date.now()}: my blood pressure readings.`;

  await signIn(page, "patient", LOGINS.patient);
  await page.locator(".nav-item", { hasText: "Messages" }).click();
  await page.getByLabel("Subject").fill(subject);
  await page.getByLabel("Your message").fill("My readings from this week are attached.");
  const picker = page.getByLabel("Attach files");
  await picker.setInputFiles([1, 2, 3, 4].map((n) => file(`extra-${n}.txt`, `file ${n}`)));
  await expect(page.getByRole("alert")).toHaveText("At most 3 files can go with one message.");
  await picker.setInputFiles(file("robot-readings.txt", note));
  await expect(page.getByRole("button", { name: "Remove robot-readings.txt" })).toBeVisible();
  await page.getByRole("button", { name: "Send to the clinic" }).click();
  await expect(page.getByLabel("Subject")).toHaveValue("", { timeout: 30_000 });     // the send has finished

  const staff = await (await browser.newContext({ acceptDownloads: true })).newPage();
  await signIn(staff, "staff", LOGINS.admin);
  await staff.locator(".nav-item", { hasText: "Messages" }).click();
  await staff.locator(".appt", { hasText: subject }).getByRole("button", { name: "Open" }).click();
  const fromPatient = staff.getByRole("button", { name: /Download robot-readings\.txt/ });
  await expect(fromPatient).toBeVisible({ timeout: 30_000 });
  const [download] = await Promise.all([staff.waitForEvent("download"), fromPatient.click()]);
  expect(download.suggestedFilename()).toBe("robot-readings.txt");
  const got = await download.createReadStream();
  const chunks: Buffer[] = [];
  for await (const c of got) chunks.push(c as Buffer);
  expect(Buffer.concat(chunks).toString()).toBe(note);                // exactly what the patient sent

  await staff.getByLabel("Your reply").fill("Thank you, the doctor's advice is attached.");
  await staff.getByLabel("Attach files").setInputFiles(file("clinic-advice.txt", "Keep a daily record."));
  await staff.getByRole("button", { name: "Send reply" }).click();
  await expect(staff.getByRole("button", { name: /Download clinic-advice\.txt/ })).toBeVisible({ timeout: 30_000 });

  await page.getByRole("button", { name: "Home", exact: true }).click();   // leave and come back: a fresh load
  await page.locator(".nav-item", { hasText: "Messages" }).click();
  await page.locator(".appt", { hasText: subject }).getByRole("button", { name: "Open" }).click();
  await expect(page.getByRole("button", { name: /Download clinic-advice\.txt/ })).toBeVisible({ timeout: 30_000 });
});
