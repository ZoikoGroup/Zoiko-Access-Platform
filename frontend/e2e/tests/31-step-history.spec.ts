import { expect, test } from "@playwright/test";
import { API, LOGINS, apiToken, bearer, signIn } from "../helpers";

// Robot 31: every step of a record can be read back. The clinic sends a claim and withdraws it (set
// up through the API); on the Claims page its History lists both steps, oldest first, each by a
// side ("the clinic"), never a person's name; Hide history folds it away again.
test("a claim's History lists each step and who took it", async ({ page, request }) => {
  const headers = bearer(await apiToken(request, LOGINS.admin));
  const payer = ((await (await request.get(`${API}claims/payers`, { headers })).json()).payers as
    { id: string; name: string }[]).find((p) => p.name === "E2E Payer");
  expect(payer, "the E2E Payer (run scripts/seed_partners.py)").toBeTruthy();
  const patients = (await (await request.get(`${API}staff/patients`, { headers })).json()).patients as
    { id: string }[];
  expect(patients.length, "a patient in the test clinic").toBeGreaterThan(0);
  const label = `Robot history ${Date.now()}`;
  const sent = await request.post(`${API}claims/sent`, {
    headers, data: {
      payer: payer!.id, patient: patients[0].id, member_id: `RH-${Date.now()}`, category: `rh_${Date.now()}`,
      label, amount: 1500, currency: "GBP", service_date: new Date().toISOString().slice(0, 10),
    },
  });
  expect(sent.status(), await sent.text()).toBeLessThan(300);
  const claim = (await sent.json()).claim as { id: string; claim_no: string };
  const withdrawn = await request.post(`${API}claims/sent/${claim.id}/withdraw`, { headers, data: {} });
  expect(withdrawn.status(), await withdrawn.text()).toBe(200);

  await signIn(page, "staff", LOGINS.admin);
  await page.locator(".nav-item", { hasText: "Claims" }).click();
  const card = page.locator(".appt", { hasText: label });
  await expect(card).toBeVisible({ timeout: 60_000 });
  await card.getByRole("button", { name: `History of ${claim.claim_no}` }).click();
  const steps = card.locator(".step-history li");
  await expect(steps).toHaveCount(2, { timeout: 30_000 });
  await expect(steps.nth(0)).toContainText("Sent");
  await expect(steps.nth(0)).toContainText("by the clinic");
  await expect(steps.nth(1)).toContainText("Withdrawn");
  await expect(steps.nth(1)).toContainText("by the clinic");
  await expect(card.locator(".step-history")).not.toContainText("e2e.admin");     // a side, never a login
  await card.getByRole("button", { name: `Hide history of ${claim.claim_no}` }).click();
  await expect(steps).toHaveCount(0);
});
