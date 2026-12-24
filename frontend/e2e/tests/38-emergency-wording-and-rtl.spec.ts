import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { APPS as ADDRESS, LOGINS, PLATFORM, signIn } from "../helpers";

// Robot 38: emergency wording in the patient's own language, and a right-to-left layout (DEV-591).
// The Arabic below is a placeholder ("this is test text, not a translation"), never real guidance.
const PLACEHOLDER = "هذا نص تجريبي وليس ترجمة";

async function sound(page: Page) {
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
}

async function fits(page: Page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
}

test("a patient sees approved wording in their language beside the English", async ({ page }) => {
  test.setTimeout(150_000);
  await page.route("**/api/v1/my/emergency?*", (r) => r.fulfill({ json: { number: "112", text: { language: "ar", wording: PLACEHOLDER } } }));
  await signIn(page, "patient", LOGINS.patient);
  await page.locator(".nav-item", { hasText: "Help" }).first().click();
  const shown = page.getByText(PLACEHOLDER);
  await expect(shown).toBeVisible({ timeout: 60_000 });
  await expect(page.locator('[lang="ar"][dir="rtl"]')).toBeVisible();
  await expect(page.getByText("Zoiko Access is not an emergency service.").first()).toBeVisible();
  await sound(page);
  await page.screenshot({ path: "test-results/wording-help-wide.png" });
  await page.setViewportSize({ width: 320, height: 640 });
  await fits(page);
  await shown.scrollIntoViewIfNeeded();
  await page.screenshot({ path: "test-results/wording-help-320.png" });
  await page.setViewportSize({ width: 1280, height: 720 });
  await page.locator(".nav-item", { hasText: "Messages" }).first().click();
  await expect(shown).toBeVisible({ timeout: 60_000 });
});

const APPS = [
  { app: "patient", login: LOGINS.patient },
  { app: "staff", login: LOGINS.admin },
  { app: "doctor", login: LOGINS.doctor },
  { app: "partners", login: "e2e.payer@example.org", org: "E2E Payer" },
  { app: "platform", login: process.env.E2E_PLATFORM_LOGIN ?? PLATFORM.asker, org: PLATFORM.org, password: PLATFORM.password },
] as const;

for (const who of APPS) {
  test(`the ${who.app} app mirrors when written right to left`, async ({ page }) => {
    test.setTimeout(150_000);
    await page.addInitScript(() => localStorage.setItem("zoiko.direction", "rtl"));
    await signIn(page, who.app, who.login, "org" in who ? who.org : undefined, "password" in who ? who.password : undefined);
    const menu = page.locator(".sidebar");
    await expect(menu).toBeVisible({ timeout: 60_000 });
    await expect(page.locator("html")).toHaveAttribute("dir", "rtl");
    await page.waitForLoadState("networkidle");
    const box = (await menu.boundingBox())!;
    expect(box.x + box.width / 2).toBeGreaterThan(page.viewportSize()!.width / 2);     // menu on the right
    await fits(page);
    await sound(page);
    await page.screenshot({ path: `test-results/rtl-${who.app}-wide.png` });
    await page.setViewportSize({ width: 320, height: 640 });
    await fits(page);
    await page.screenshot({ path: `test-results/rtl-${who.app}-320.png` });
  });
}

test("a country pack can be given wording for a language", async ({ page }) => {
  test.setTimeout(150_000);
  await signIn(page, "platform", process.env.E2E_PLATFORM_LOGIN ?? PLATFORM.asker, PLATFORM.org, PLATFORM.password);
  await page.getByRole("button", { name: "Country packs", exact: true }).first().click();
  const code = page.getByLabel("Language code").first();
  await expect(code).toBeVisible({ timeout: 60_000 });
  await code.fill("ar");
  await page.getByRole("button", { name: "Add wording in this language" }).first().click();
  const box = page.getByLabel("Wording in ar");
  await expect(box).toHaveAttribute("dir", "rtl");
  await box.fill(PLACEHOLDER);                                      // never saved
  await box.scrollIntoViewIfNeeded();
  await page.screenshot({ path: "test-results/wording-pack-wide.png" });
  await sound(page);
  await page.setViewportSize({ width: 320, height: 640 });
  await fits(page);
  await box.scrollIntoViewIfNeeded();
  await page.screenshot({ path: "test-results/wording-pack-320.png" });
});

// TC35 (DEV-873): a language choice on every sign-in page, and a font for the script when written
// right to left. Only English is approved today (DEV-402), so the list has one entry.
for (const app of ["patient", "staff", "doctor", "partners", "platform"] as const) {
  test(`the ${app} sign-in page offers a language and right-to-left uses a font for the script`, async ({ page }) => {
    await page.goto(ADDRESS[app] + "/");
    const choice = page.getByLabel("Language");
    await expect(choice).toBeVisible({ timeout: 60_000 });
    await expect(choice.locator("option")).toHaveText(["English"]);
    await page.evaluate(() => localStorage.setItem("zoiko.direction", "rtl"));
    await page.reload();
    await expect(page.locator("html")).toHaveAttribute("dir", "rtl");
    const font = await page.evaluate(() => getComputedStyle(document.body).fontFamily);
    expect(font).toContain("Noto Sans Arabic");
    await sound(page);
  });
}
