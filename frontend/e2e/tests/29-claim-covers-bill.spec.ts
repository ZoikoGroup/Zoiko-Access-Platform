import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { API, LOGINS, PARTNER_LOGINS, SERVICE, apiToken, bearer, signIn } from "../helpers";

// Robot 29: staff send a claim that covers a patient's bill; once the insurer approves part of it,
// the clinic and the patient see that the insurer covers that part and the patient pays the rest.
test("an approved claim takes its amount off the patient's bill", async ({ page, browser, request }) => {
  test.setTimeout(180_000);   // slow on a busy CI machine
  const payer = PARTNER_LOGINS.find((p) => p.org === "E2E Payer")!;
  const label = `Robot covered visit ${Date.now()}`;

  // set up: a price, and an issued bill for the robot patient
  const staff = bearer(await apiToken(request, LOGINS.admin));
  const patientToken = bearer(await apiToken(request, LOGINS.patient));
  // the patient's OWN record: of those this login may reach, the one with its own login
  const reach = (await (await request.get(`${API}me`, { headers: patientToken })).json()).persons as string[];
  const rows = (await (await request.get(`${API}staff/patients`, { headers: staff })).json()).patients as { id: string; has_login: boolean }[];
  const me = rows.find((p) => p.has_login && reach.includes(p.id))!.id;
  const service = ((await (await request.get(`${API}services?all=1`, { headers: staff })).json()).services as { id: string; name: string }[])
    .find((s) => s.name === SERVICE)!;
  await request.post(`${API}staff/billing/fees`, { headers: staff, data: { service: service.id, currency: "GBP", amount_minor: 4500 } });
  const made = await request.post(`${API}staff/billing/invoices`, { headers: staff, data: { person: me, lines: [{ service: service.id, quantity: 1 }], due_days: 14 } });
  expect(made.status(), await made.text()).toBe(201);
  const bill = (await made.json()).invoice as { public_id: string; number: string; total_minor: number };
  expect((await request.post(`${API}staff/billing/invoices/${bill.public_id}/issue`, { headers: staff, data: {} })).status()).toBe(200);

  // staff send the claim, naming the bill
  await signIn(page, "staff", LOGINS.admin);
  await page.locator(".nav-item", { hasText: "Claims" }).click();
  await expect(page.getByLabel("Member id", { exact: false })).toBeVisible();
  await page.locator("label", { hasText: /^Payer/ }).locator("select").selectOption({ label: payer.org });
  await page.locator("label", { hasText: /^Patient/ }).locator("select").selectOption(me);
  const covers = page.getByLabel("Covers bill (optional)");
  await expect(covers.locator("option", { hasText: bill.number })).toHaveCount(1, { timeout: 30_000 });
  await covers.selectOption(bill.public_id);
  await expect(page.getByLabel("Amount")).toHaveValue((bill.total_minor / 100).toFixed(2));
  await page.getByLabel("Amount").fill("30.00");
  await page.getByLabel("Member id", { exact: false }).fill(`RB-${Date.now()}`);
  await page.getByLabel(/What was done/).fill(label);
  await page.getByLabel(/Kind of service/).fill(`rb_${Date.now()}`);
  await covers.scrollIntoViewIfNeeded();
  await page.screenshot({ path: "test-results/covered-bill-claim-form.png" });
  await page.setViewportSize({ width: 320, height: 640 });
  await covers.scrollIntoViewIfNeeded();
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await page.screenshot({ path: "test-results/covered-bill-claim-form-320.png" });
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.getByRole("button", { name: "Send claim" }).click();
  const sent = page.locator(".appt", { hasText: label });
  await expect(sent).toContainText(`Covers bill ${bill.number}`, { timeout: 60_000 });

  // the patient agrees and the insurer approves (screens covered by robot 24)
  const claims = (await (await request.get(`${API}claims/sent`, { headers: staff })).json()).claims as { id: string; label: string }[];
  const claim = claims.find((c) => c.label === label)!;
  expect((await request.post(`${API}claims/mine/${claim.id}/agree`, { headers: patientToken, data: {} })).status()).toBe(200);
  const insurer = bearer(await apiToken(request, payer.login, payer.org));
  expect((await request.post(`${API}claims/incoming/${claim.id}/approve`, { headers: insurer, data: {} })).status()).toBe(200);

  // the clinic's bill
  await page.locator(".nav-item", { hasText: "Billing" }).first().click();
  const row = page.locator(".appt").filter({ hasText: bill.number });
  await expect(row).toContainText(/Insurer covers .*30\.00/, { timeout: 60_000 });
  await expect(row).toContainText(/the patient pays .*15\.00/);
  const result = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(result.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await row.scrollIntoViewIfNeeded();
  await page.screenshot({ path: "test-results/covered-bill-staff.png" });

  // the ledger: owed by the insurer, listed under the claim
  await page.locator(".nav-item", { hasText: "Ledger" }).first().click();
  const owing = page.getByRole("heading", { name: /^Owed by insurers/ });
  await expect(owing).toBeVisible({ timeout: 60_000 });
  await expect(page.locator("th", { hasText: "Still owed" })).toBeVisible();
  await owing.scrollIntoViewIfNeeded();
  await page.screenshot({ path: "test-results/covered-bill-ledger.png", fullPage: true });

  // the patient's bill
  const mine = await (await browser.newContext({ viewport: { width: 320, height: 640 } })).newPage();
  await signIn(mine, "patient", LOGINS.patient);
  await mine.getByRole("button", { name: /Bills & Payments/ }).first().click();
  const theirs = mine.locator(".appt").filter({ hasText: bill.number });
  await expect(theirs).toContainText(/Your insurer covers .*30\.00/, { timeout: 60_000 });
  await expect(theirs.getByRole("button", { name: /^Pay .*15\.00/ })).toBeVisible();
  await theirs.scrollIntoViewIfNeeded();
  expect(await mine.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await mine.screenshot({ path: "test-results/covered-bill-patient-320.png" });

  // tidy: the clinic marks the rest as paid, so later robots find no open bill
  expect((await request.post(`${API}staff/billing/invoices/${bill.public_id}/pay`, { headers: staff, data: { payment_ref: "robot-rest-0001" } })).status()).toBe(200);
});
