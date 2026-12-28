import { expect, test } from "@playwright/test";
import { LOGINS, SERVICE, signIn } from "../helpers";

// Robot 105: the browser's Back button in the patient app goes back ONE step. In Find care it steps
// from the chosen time to the chosen service, then to the list, then out; coming back to Find care
// with Back reopens what was chosen. A result's own Back button does not leave a step behind that
// the browser's Back would open again.

test("Back in Find care goes one step at a time", async ({ page }) => {
  await signIn(page, "patient", LOGINS.patient);
  await page.locator(".nav-item", { hasText: "Appointments" }).first().click();
  await page.locator(".nav-item", { hasText: "Find Healthcare" }).first().click();
  const pick = page.getByRole("button", { name: SERVICE, exact: true });
  await pick.click();
  await expect(pick).toHaveAttribute("aria-pressed", "true");
  const firstTime = page.locator("button.slot").first();
  await firstTime.click();
  const confirm = page.getByRole("region", { name: "Confirm your booking" });
  await expect(confirm).toBeVisible();

  // Leave through the menu, then come back with Back: the choice is still there.
  await page.locator(".nav-item", { hasText: "Results" }).first().click();
  await expect(page.locator("h1").first()).toHaveText("Test results");
  await page.goBack();
  await expect(confirm).toBeVisible({ timeout: 15_000 });

  await page.goBack();                                     // 1: the time is un-chosen
  await expect(confirm).toHaveCount(0);
  await expect(pick).toHaveAttribute("aria-pressed", "true");
  expect(new URL(page.url()).pathname).toBe("/portal/patient/appointments/new");

  await page.goBack();                                     // 2: the service is un-chosen
  await expect(pick).toHaveAttribute("aria-pressed", "false");
  expect(new URL(page.url()).pathname).toBe("/portal/patient/appointments/new");

  await page.goBack();                                     // 3: out of Find care
  await expect(page).toHaveURL(/\/portal\/patient\/appointments$/);

  await page.goForward();                                  // Forward: the list, then the service
  await expect(pick).toHaveAttribute("aria-pressed", "false", { timeout: 15_000 });
  await page.goForward();
  await expect(pick).toHaveAttribute("aria-pressed", "true", { timeout: 15_000 });
});

test("'Choose another time' is one step back too", async ({ page }) => {
  await signIn(page, "patient", LOGINS.patient);
  await page.locator(".nav-item", { hasText: "Find Healthcare" }).first().click();
  const pick = page.getByRole("button", { name: SERVICE, exact: true });
  await pick.click();
  await page.locator("button.slot").first().click();
  await page.getByRole("button", { name: "Choose another time" }).click();
  await expect(page.getByRole("region", { name: "Confirm your booking" })).toHaveCount(0);
  await page.goBack();                                     // straight to "no service", not the time again
  await expect(pick).toHaveAttribute("aria-pressed", "false");
});

test("a result's own Back button leaves nothing for the browser's Back to reopen", async ({ page }) => {
  // The result itself is not found: its page still has "Back to results", which is what is tested.
  await page.route(/\/api\/v1\/exchange\/mine\/res-1/, (r) => r.fulfill({
    status: 404, json: { code: "NOT_FOUND", title: "Not found" } }));
  await page.route(/\/api\/v1\/exchange\/mine\?/, (r) => r.fulfill({ json: { next_cursor: null, requests: [{
    id: "res-1", kind: "lab_order", partner: "E2E Lab", label: "Full blood count", urgency: "routine",
    state: "reviewed", reviewed_final: true, consent: "granted", consent_expires_at: null,
    created_at: "2026-12-20T09:00:00+00:00", result_at: "2026-12-21T09:00:00+00:00",
    reviewed_at: "2026-12-21T10:00:00+00:00" }] } }));
  await signIn(page, "patient", LOGINS.patient);
  await page.locator(".nav-item", { hasText: "Appointments" }).first().click();
  await page.locator(".nav-item", { hasText: "Results" }).first().click();
  await expect(page.locator("h1").first()).toHaveText("Test results");
  await page.getByRole("button", { name: "Open Full blood count" }).click();
  await expect(page).toHaveURL(/\/results\/res-1$/);
  await page.getByRole("button", { name: "Back to results" }).first().click();
  await expect(page).toHaveURL(/\/portal\/patient\/results$/);
  await page.goBack();                                     // the page before Results, not the result
  await expect(page).toHaveURL(/\/portal\/patient\/appointments$/);
});
