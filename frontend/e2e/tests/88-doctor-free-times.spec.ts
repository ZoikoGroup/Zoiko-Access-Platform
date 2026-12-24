import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { LOGINS, signIn } from "../helpers";

// Robot 88: a doctor adds and takes off their own free times (DEV-736). The server is stubbed
// with a small calendar; the rules (own times only, privileges, bookings) are in
// backend/tests/test_clinician_times.py.
test("a doctor adds free times, sees them by day, and takes one off", async ({ page }) => {
  test.setTimeout(200_000);
  type T = { id: string; starts_at: string; ends_at: string; local_start: string; local_zone: string;
    service: { id: string; name: string }; location: { id: string; name: string } };
  let times: T[] = [];
  let posted: Record<string, unknown> | null = null;
  const services = [{ id: "s1", name: "General Physician", duration_minutes: 30, organization: "o1" },
    { id: "s2", name: "Dermatology", duration_minutes: 20, organization: "o1" }];
  const locations = [{ id: "l1", name: "Demo Clinic Main", organization: "o1" }];
  await page.route("**/api/v1/clinician/times", async (r) => {
    if (r.request().method() === "POST") {
      posted = r.request().postDataJSON();
      const day = String(posted!.first_local).slice(0, 10);
      times = ["09:00", "09:30"].map((h, i) => ({ id: `t${i}`, starts_at: `${day}T0${3 + i}:30:00Z`, ends_at: `${day}T0${4 + i}:00:00Z`,
        local_start: `${day}T${h}:00`, local_zone: "Asia/Kolkata", service: { id: "s1", name: "General Physician" },
        location: { id: "l1", name: "Demo Clinic Main" } }));
      return r.fulfill({ status: 201, json: { created: 2 } });
    }
    return r.fulfill({ json: { times, services, locations } });
  });
  await page.route("**/api/v1/clinician/times/*/withdraw", (r) => {
    const id = r.request().url().split("/").slice(-2)[0];
    times = times.filter((t) => t.id !== id);
    return r.fulfill({ json: { withdrawn: true } });
  });
  await signIn(page, "doctor", LOGINS.doctor);
  await page.locator(".nav-item", { hasText: "My free times" }).click();
  await expect(page.getByRole("heading", { name: "My free times" })).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText("You have no free times")).toBeVisible();

  await page.getByLabel("Service").selectOption({ label: "General Physician" });
  await page.getByLabel("Place").selectOption({ label: "Demo Clinic Main" });
  await page.getByLabel("Times per day").fill("2");
  await page.getByRole("button", { name: "Add times" }).click();
  await expect(page.getByText("2 times added.")).toBeVisible();
  expect(posted).toMatchObject({ service: "s1", location: "l1", count: 2, days: 1, weekdays_only: false });
  await expect(page.getByText("Your free times (2)")).toBeVisible();

  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await page.getByText("Your free times (2)").evaluate((e) => e.scrollIntoView({ block: "start" }));
  await page.screenshot({ path: "test-results/doctor-free-times-320.png" });

  await page.getByRole("button", { name: /Take off the time at .* for General Physician/ }).first().click();
  await expect(page.getByText("That time was taken off.")).toBeVisible();
  await expect(page.getByText("Your free times (1)")).toBeVisible();
});

test("a refused add says which field was wrong", async ({ page }) => {
  test.setTimeout(200_000);
  await page.route("**/api/v1/clinician/times", (r) => r.request().method() === "POST"
    ? r.fulfill({ status: 422, json: { code: "VALIDATION_FAILED", title: "Validation failed", status: 422, fields: ["service"] } })
    : r.fulfill({ json: { times: [], services: [{ id: "s1", name: "General Physician", duration_minutes: 30, organization: "o1" }],
        locations: [{ id: "l1", name: "Demo Clinic Main", organization: "o1" }] } }));
  await signIn(page, "doctor", LOGINS.doctor);
  await page.locator(".nav-item", { hasText: "My free times" }).click();
  await page.getByLabel("Service").selectOption({ label: "General Physician" });
  await page.getByLabel("Place").selectOption({ label: "Demo Clinic Main" });
  await page.getByRole("button", { name: "Add times" }).click();
  await expect(page.getByRole("alert")).toContainText("Choose a service you offer at this clinic.");
});
