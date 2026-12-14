import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { LOGINS, signIn } from "../helpers";

// Robot 47: while a clinic is suspended its patients and administrator see only the data requests
// (GHE-04 AT-30). The suspension is given by the robot: really suspending the test clinic would
// stop every other robot. The rules are covered by test_suspended_rights.py.
async function suspended(page: Page) {
  await page.route("**/api/v1/me", async (route) => {
    const real = await route.fetch();
    await route.fulfill({ response: real, json: { ...(await real.json()), suspended: true } });
  });
}

async function checkLayout(page: Page, name: string) {
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await page.screenshot({ path: `test-results/${name}-wide.png`, fullPage: true });
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await page.screenshot({ path: `test-results/${name}-320.png`, fullPage: true });
}

test("a patient of a suspended clinic sees their data requests and can download", async ({ page }) => {
  test.setTimeout(200_000);
  await suspended(page);
  await signIn(page, "patient", LOGINS.patient);
  await expect(page.getByText("E2E Clinic is suspended")).toBeVisible({ timeout: 60_000 });
  await expect(page.getByRole("button", { name: "Download my data" })).toBeVisible();
  await expect(page.locator(".nav-item")).toHaveCount(0);
  await checkLayout(page, "suspended-patient");
});

test("the administrator of a suspended clinic sees only the requests to answer", async ({ page }) => {
  test.setTimeout(200_000);
  await suspended(page);
  await signIn(page, "staff", LOGINS.admin);
  await expect(page.getByText("E2E Clinic is suspended")).toBeVisible({ timeout: 60_000 });
  await expect(page.getByRole("button", { name: "Sign out" })).toBeVisible();
  await expect(page.getByText("Loading…")).toHaveCount(0, { timeout: 60_000 });
  await expect(page.locator(".nav-item")).toHaveCount(0);
  await checkLayout(page, "suspended-staff");
});
