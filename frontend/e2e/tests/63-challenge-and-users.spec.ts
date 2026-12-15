import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { LOGINS, PLATFORM, signIn } from "../helpers";

// Robot 63: a safety officer can name who may use a capability (GHE-08 AT07), and a patient can
// say part of their record is someone else's (GHE-06 AT-40). The rules are covered by
// test_intended_users.py and test_identity_challenge.py; nothing is saved here.
async function check(page: Page, name: string, at: () => Promise<void>) {
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await at();
  await page.screenshot({ path: `test-results/${name}-wide.png` });
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await at();
  await page.screenshot({ path: `test-results/${name}-320.png` });
}

test("a purpose statement can name who may use a capability", async ({ page }) => {
  test.setTimeout(150_000);
  await signIn(page, "platform", process.env.E2E_PLATFORM_LOGIN ?? PLATFORM.asker, PLATFORM.org, PLATFORM.password);
  await page.getByRole("button", { name: "Intended purposes", exact: true }).first().click();
  const box = page.getByRole("checkbox", { name: "Clinic staff" });
  await expect(box).toBeVisible({ timeout: 60_000 });
  await box.check();
  await check(page, "intended-users", () => box.evaluate((e) => e.scrollIntoView({ block: "center" })));
});

test("a patient can say part of their record is someone else's", async ({ page }) => {
  test.setTimeout(150_000);
  await signIn(page, "patient", LOGINS.patient);
  const kind = page.getByLabel("What do you want?");
  await page.getByRole("button", { name: /Privacy & Consent/ }).first().click();
  await expect(kind).toBeVisible({ timeout: 60_000 });
  await kind.selectOption({ label: "Something in my record is about someone else" });
  await check(page, "record-challenge", () => kind.evaluate((e) => e.scrollIntoView({ block: "center" })));
});
