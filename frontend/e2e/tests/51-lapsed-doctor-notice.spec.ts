import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { LOGINS, signIn } from "../helpers";

// Robot 51: a doctor whose clinic enforces credentials, and who has none in force, is told before
// they try to act (GHE-08 AT11). The answer is given by the robot: switching enforcement on would
// change what every other robot may do. The refusals are covered by test_revoked_attestation.py.
test("a doctor without a registration in force is told what they cannot do", async ({ page }) => {
  test.setTimeout(200_000);
  await page.route("**/api/v1/clinician/qualifications", (r) => r.fulfill({
    json: { qualifications: [], privileges: [], registration_in_force: false, registration_expires_soon: null, blocked: true },
  }));
  await signIn(page, "doctor", LOGINS.doctor);
  const notice = page.getByText("Your clinic needs a checked professional registration");
  await expect(notice).toBeVisible({ timeout: 60_000 });
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await page.screenshot({ path: "test-results/lapsed-notice-wide.png" });
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await notice.scrollIntoViewIfNeeded();
  await page.screenshot({ path: "test-results/lapsed-notice-320.png" });
  await page.getByRole("button", { name: "See my qualifications" }).click();
  await expect(page.getByText("You have no checked professional registration in force.")).toBeVisible();
});
