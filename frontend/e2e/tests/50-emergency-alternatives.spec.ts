import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { LOGINS, PLATFORM, signIn } from "../helpers";

// Robot 50: approved places to call when the emergency number cannot be reached (GHE-08 AT47). The
// answer is given by the robot: really signing a pack would change what every other robot sees.
// The rules are covered by test_emergency_number.py. The entries below are placeholders.
const OTHERS = [
  { name: "Example crisis line", phone: "000 111" },
  { name: "Example Hospital emergency department with a rather long name", phone: "+00 20 7946 0000" },
];

async function given(page: Page) {
  await page.route("**/api/v1/my/emergency?*", (r) => r.fulfill({ json: { number: "112", text: null, alternatives: OTHERS } }));
}

async function checkLayout(page: Page, name: string) {
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await page.screenshot({ path: `test-results/${name}-wide.png` });
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await page.getByText("If you cannot get through, call:").scrollIntoViewIfNeeded();
  await page.screenshot({ path: `test-results/${name}-320.png` });
}

test("a patient sees who else to call under the emergency number", async ({ page }) => {
  test.setTimeout(200_000);
  await given(page);
  await signIn(page, "patient", LOGINS.patient);
  await page.locator(".nav-item", { hasText: "Help" }).first().click();
  await expect(page.getByText("If you cannot get through, call:")).toBeVisible({ timeout: 60_000 });
  await expect(page.getByRole("link", { name: "000 111" })).toHaveAttribute("href", "tel:000111");
  await checkLayout(page, "alternatives-help");
});

test("a patient of a suspended clinic still sees the numbers", async ({ page }) => {
  test.setTimeout(200_000);
  await given(page);
  await page.route("**/api/v1/me", async (route) => {
    const real = await route.fetch();
    await route.fulfill({ response: real, json: { ...(await real.json()), suspended: true } });
  });
  await signIn(page, "patient", LOGINS.patient);
  await expect(page.getByText("If you cannot get through, call:")).toBeVisible({ timeout: 60_000 });
  await checkLayout(page, "alternatives-suspended");
});

test("a country pack can be given places to call", async ({ page }) => {
  test.setTimeout(200_000);
  await signIn(page, "platform", process.env.E2E_PLATFORM_LOGIN ?? PLATFORM.asker, PLATFORM.org, PLATFORM.password);
  await page.getByRole("button", { name: "Country packs", exact: true }).first().click();
  const name = page.getByLabel("Name of the place or line").first();
  await expect(name).toBeVisible({ timeout: 60_000 });
  await name.fill(OTHERS[1].name);
  await page.getByLabel("Its phone number").first().fill(OTHERS[1].phone);
  await page.getByRole("button", { name: "Add to the list" }).first().click();      // never saved
  const remove = page.getByRole("button", { name: `Remove ${OTHERS[1].name}` });
  await expect(remove).toBeVisible();
  await remove.scrollIntoViewIfNeeded();
  await page.screenshot({ path: "test-results/alternatives-pack-wide.png" });
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await remove.scrollIntoViewIfNeeded();
  await page.screenshot({ path: "test-results/alternatives-pack-320.png" });
});
