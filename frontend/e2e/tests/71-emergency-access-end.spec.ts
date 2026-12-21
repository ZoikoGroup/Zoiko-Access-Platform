import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { LOGINS, signIn } from "../helpers";

// Robot 71: a doctor ends their own emergency access early, and is told plainly when their
// registration is not in force (GHE-06 AT-34, AT-35). The rules are covered by test_emergency_limits.py.
test("the doctor opens emergency access and ends it before the hour is up", async ({ page }) => {
  test.setTimeout(150_000);
  let ended = false;
  await page.route("**/api/v1/clinician/emergency-access/search", (r) =>
    r.fulfill({ json: { match: { person: "PER-E2E", initials: "A. R." } } }));
  await page.route("**/api/v1/clinician/emergency-access", (r) =>
    r.fulfill({ status: 201, json: { access: { id: "EA-1", expires_at: new Date(Date.now() + 3_600_000).toISOString() } } }));
  await page.route("**/api/v1/clinician/emergency-access/EA-1/end", (r) => {
    ended = true; return r.fulfill({ json: { access: { active: false } } });
  });
  await signIn(page, "doctor", LOGINS.doctor);
  await page.locator(".nav-item", { hasText: "Emergency access" }).click();
  await page.getByLabel("Full name").fill("Asha Rao");
  await page.getByLabel("Date of birth").fill("1990-04-12");
  await page.getByRole("button", { name: "Find", exact: true }).click();
  await page.getByLabel("Note").fill("Brought in unresponsive");
  await page.getByLabel("Your password").fill("not-checked-here");
  await page.getByRole("button", { name: "Open emergency access" }).click();
  const card = page.locator(".card", { hasText: "Access open" });
  await expect(card.getByRole("button", { name: "End access now" })).toBeVisible({ timeout: 60_000 });
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await card.evaluate((e) => e.scrollIntoView({ block: "center" }));
  await page.screenshot({ path: "test-results/emergency-open-wide.png" });
  await card.getByRole("button", { name: "End access now" }).click();
  await expect(card.getByText("Your emergency access has ended.")).toBeVisible();
  expect(ended).toBe(true);
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await card.evaluate((e) => e.scrollIntoView({ block: "center" }));
  await page.screenshot({ path: "test-results/emergency-ended-320.png" });
});

test("a doctor whose registration is not in force is told so", async ({ page }) => {
  test.setTimeout(150_000);
  await page.route("**/api/v1/clinician/emergency-access/search", (r) =>
    r.fulfill({ status: 403, json: { code: "POLICY_DENIED", fields: ["credentials"] } }));
  await signIn(page, "doctor", LOGINS.doctor);
  await page.locator(".nav-item", { hasText: "Emergency access" }).click();
  await page.getByLabel("Full name").fill("Asha Rao");
  await page.getByLabel("Date of birth").fill("1990-04-12");
  await page.getByRole("button", { name: "Find", exact: true }).click();
  await expect(page.getByRole("alert")).toContainText("Your registration is not in force at this clinic", { timeout: 60_000 });
});
