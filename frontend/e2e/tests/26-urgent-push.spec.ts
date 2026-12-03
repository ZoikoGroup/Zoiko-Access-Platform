import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { LOGINS, signIn } from "../helpers";

// Robot 26: a doctor and a member of staff can see, and turn off, the devices that get urgent
// alerts (A11b). The test server has no push key, so the robot answers the push call itself: this
// checks the screen, not the browser's own push permission or a real phone.
function fakePush(page: Page) {
  let devices = [{ id: "dev1", label: "Chrome on Windows", since: "2026-12-01T09:00:00+00:00" }];
  return page.route(/\/api\/v1\/my\/push$/, async (route) => {
    if (route.request().method() === "POST") {
      const body = route.request().postDataJSON() as { off?: string };
      if (body.off) devices = devices.filter((d) => d.id !== body.off);
    }
    await route.fulfill({ json: { available: true, public_key: "BNcRdreALRFXTkOOUHK1EtK2wtaz5Ry4YfYCA_0QTpQtUbVlUls0VJXg7A8u-Ts1XbjhazAkj7I99e8QcYP7DkM", devices } });
  });
}

const cases = [
  { name: "a member of staff", app: "staff" as const, login: LOGINS.admin, page: "Settings" },
  { name: "a doctor", app: "doctor" as const, login: LOGINS.doctor, page: "Account" },
];

for (const c of cases) {
  test(`${c.name} sees the urgent-alerts card, its devices, and can turn one off`, async ({ page }) => {
    test.setTimeout(180_000);   // slow on a busy CI machine
    await fakePush(page);
    await signIn(page, c.app, c.login);
    await page.locator(".nav-item", { hasText: c.page }).first().click();
    await expect(page.getByRole("heading", { name: "Urgent alerts on this device" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Turn on urgent alerts on this device" })).toBeVisible();
    const row = page.locator("li", { hasText: "Chrome on Windows" });
    await expect(row).toBeVisible();
    const result = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
    expect(result.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
    await row.getByRole("button", { name: "Turn off" }).click();
    await expect(page.locator("li", { hasText: "Chrome on Windows" })).toHaveCount(0);
  });
}

test("the urgent-alerts card is hidden when the server has no push set up", async ({ page }) => {
  test.setTimeout(180_000);
  await page.route(/\/api\/v1\/my\/push$/, (route) => route.fulfill({ json: { available: false, public_key: "", devices: [] } }));
  await signIn(page, "staff", LOGINS.admin);
  await page.locator(".nav-item", { hasText: "Settings" }).first().click();
  await expect(page.getByRole("heading", { name: /settings/i }).first()).toBeVisible();
  await expect(page.getByRole("heading", { name: "Urgent alerts on this device" })).toHaveCount(0);
});
