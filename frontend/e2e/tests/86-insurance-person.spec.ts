import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { LOGINS, signIn } from "../helpers";

// Robot 86: when a login reaches more than one person, adding insurance says it goes to their own
// record and sends that person; a refusal names the real problem instead of blaming the dates
// (DEV-734). The server is stubbed; the rules themselves are in the coverage backend tests.
test("adding insurance goes to the login's own record and says what was wrong", async ({ page }) => {
  test.setTimeout(200_000);
  const people = [
    { person: "p-own", own: true, editable: true, name: "Asha Rao", birth_date: "1990-01-01", phone: "" },
    { person: "p-kid", own: false, editable: true, name: "Ravi Rao", birth_date: "2018-05-05", phone: "" },
  ];
  await page.route("**/api/v1/profile", (r) => r.fulfill({ json: { profiles: people } }));
  await page.route("**/api/v1/coverage/sharing", (r) => r.fulfill({ json: { sharing: [
    { person: "p-own", share_with_staff: false }, { person: "p-kid", share_with_staff: false }] } }));
  const sent: Record<string, unknown>[] = [];
  await page.route("**/api/v1/coverage", async (r) => {
    if (r.request().method() !== "POST") return r.continue();
    sent.push(r.request().postDataJSON());
    if (sent.length === 1) {
      return r.fulfill({ status: 422, json: { title: "Validation failed", code: "VALIDATION_FAILED", fields: ["member_id"] } });
    }
    return r.fulfill({ status: 201, json: { coverage: {} } });
  });
  await signIn(page, "patient", LOGINS.patient);
  await page.locator(".nav-item", { hasText: "Insurance & Claims" }).click();
  const form = page.locator("form", { hasText: "Plan (optional)" });
  await expect(form.getByText("This is added to your own insurance.")).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText("Let the clinic's staff see the insurance of Ravi Rao")).toBeVisible();
  await form.getByLabel("Insurer").fill("Acme Health");
  await form.getByLabel("Member or policy number").fill("12");
  await form.getByRole("button", { name: "Add insurance" }).click();
  await expect(page.getByText(/member or policy number must be 3 to 40 characters/)).toBeVisible();
  expect(sent[0].person).toEqual("p-own");
  await expect(page.getByText(/end date cannot be before/)).toHaveCount(0);     // no longer blames the dates
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await form.evaluate((e) => e.scrollIntoView({ block: "center" }));
  await page.screenshot({ path: "test-results/insurance-person-320.png" });
});
