import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { LOGINS, signIn } from "../helpers";

// Robot 116: the staff console offers the screens only the clinic's administrator may open
// (Team, Integrations, AI permits) to the administrator, and not to a receptionist (DEV-793).
// Real server, real logins. The rule itself is test_app_pages_open.py.
const ADMIN_ONLY = ["Team", "Integrations", "AI permits"];

test("a receptionist is not offered the administrator's screens; the administrator is", async ({ page, browser }) => {
  test.setTimeout(200_000);
  await signIn(page, "staff", "e2e.reception@example.org");
  const menu = page.getByRole("navigation", { name: "Main" });
  await expect(menu.getByRole("button", { name: "Appointments" })).toBeVisible({ timeout: 60_000 });
  for (const name of ADMIN_ONLY) await expect(menu.getByRole("button", { name, exact: true })).toHaveCount(0);
  await expect(menu.getByRole("button", { name: "Patients", exact: true })).toBeVisible();   // the rest is still there
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await page.screenshot({ path: "test-results/menu-receptionist-320.png" });
  await page.setViewportSize({ width: 1280, height: 800 });
  // The administrator signs in in a fresh browser, as another person would: signing out and straight
  // back in on the same page raced the sign-out request on a slow machine (CI, 2027-01-01).
  const adminPage = await (await browser.newContext()).newPage();
  await signIn(adminPage, "staff", LOGINS.admin);
  const adminMenu = adminPage.getByRole("navigation", { name: "Main" });
  await expect(adminMenu.getByRole("button", { name: "Appointments" })).toBeVisible({ timeout: 60_000 });
  for (const name of ADMIN_ONLY) await expect(adminMenu.getByRole("button", { name, exact: true })).toBeVisible();
  const found = await new AxeBuilder({ page: adminPage }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await adminPage.screenshot({ path: "test-results/menu-administrator.png" });
  await adminPage.context().close();
});
