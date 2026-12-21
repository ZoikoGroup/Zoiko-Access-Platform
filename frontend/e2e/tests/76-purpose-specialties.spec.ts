import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { PLATFORM, signIn } from "../helpers";

// Robot 76: a statement can name the specialties a doctor must hold, and the list shows them
// (GHE-08 AT07, DEV-701). The server is stubbed; the rule itself is test_intended_specialties.py.
test("a purpose statement names the specialties a doctor needs", async ({ page }) => {
  test.setTimeout(150_000);
  const row = {
    public_id: "robot-purpose", capability: "booking", version: 1, statement: "Lets patients book an appointment with a clinic.",
    classification: "administrative", intended_users: "Patients and clinic staff", legal_manufacturer: "",
    allowed_roles: [], allowed_specialties: ["Cardiology", "Dermatology"], min_age: 16, max_age: 65, status: "approved", note: "",
    created_at: "2026-12-01T00:00:00+00:00", reclassifies: false, reviews: 0, reviews_needed: 1, rto_minutes: null,
  };
  let sent: Record<string, unknown> = {};
  await page.route("**/api/v1/platform/purposes", async (r) => {
    if (r.request().method() === "POST") { sent = r.request().postDataJSON(); return r.fulfill({ status: 201, json: { purpose: row } }); }
    return r.fulfill({ json: { purposes: [row], capabilities: ["booking", "messaging"] } });
  });
  await signIn(page, "platform", process.env.E2E_PLATFORM_LOGIN ?? PLATFORM.asker, PLATFORM.org, PLATFORM.password);
  await page.getByRole("button", { name: "Intended purposes", exact: true }).first().click();
  await expect(page.getByText("Doctors need: Cardiology, Dermatology.")).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText("Patients aged 16 to 65.")).toBeVisible();
  const field = page.getByLabel("Doctor specialties (optional)");
  await page.getByLabel("Youngest patient, in years (optional)").fill("16");
  await page.getByLabel(/^Oldest patient, in years/).fill("65");
  await field.fill("Cardiology, Dermatology ,");
  await expect(page.getByText(/Separate with commas/)).toBeVisible();
  const capability = page.getByLabel("Capability");
  await expect(capability.locator("option")).toHaveCount(3);          // "Choose one" and the two stubbed
  await capability.selectOption({ index: 1 });
  await page.getByLabel(/^Class/).selectOption("administrative");
  await page.getByLabel("What it is for").fill("Lets patients book an appointment with a clinic.");
  await page.getByLabel("Who uses it").fill("Patients and clinic staff");
  await page.getByRole("button", { name: /propose/i }).first().click();
  await expect.poll(() => sent.allowed_specialties).toEqual(["Cardiology", "Dermatology"]);
  expect([sent.min_age, sent.max_age]).toEqual([16, 65]);
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await field.evaluate((e) => e.scrollIntoView({ block: "center" }));
  await page.screenshot({ path: "test-results/purpose-specialties-wide.png" });
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await field.evaluate((e) => e.scrollIntoView({ block: "center" }));
  await page.screenshot({ path: "test-results/purpose-specialties-320.png" });
});
