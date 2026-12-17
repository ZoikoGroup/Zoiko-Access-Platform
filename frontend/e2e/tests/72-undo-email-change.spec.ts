import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { APPS } from "../helpers";

// Robot 72: the link sent to the old address when a login email changes ("that was not me"), shown
// in the patient and staff apps (GHE-06 AT-02). The rules are covered by test_email_undo.py.
for (const app of ["patient", "staff"] as const) {
  test(`${app}: the old address's owner undoes an email change`, async ({ page }) => {
    test.setTimeout(120_000);
    let sent: { token?: string } = {};
    await page.route("**/api/v1/auth/email/undo", async (r) => {
      sent = JSON.parse(r.request().postData() ?? "{}");
      await r.fulfill({ json: { undone: true } });
    });
    await page.goto(`${APPS[app]}/?action=undo&token=tenant.secret`);
    await expect(page.getByRole("heading", { name: "Your old address is back" })).toBeVisible({ timeout: 60_000 });
    await expect(page.getByText("choose a new password")).toBeVisible();
    expect(sent.token).toBe("tenant.secret");
    const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
    expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
    await page.screenshot({ path: `test-results/undo-${app}-wide.png` });
    await page.setViewportSize({ width: 320, height: 640 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
    await page.screenshot({ path: `test-results/undo-${app}-320.png` });
  });
}

test("a used or expired undo link says so plainly", async ({ page }) => {
  test.setTimeout(120_000);
  await page.route("**/api/v1/auth/email/undo", (r) => r.fulfill({ status: 400, json: { code: "VALIDATION_FAILED", fields: ["token"] } }));
  await page.goto(`${APPS.patient}/?action=undo&token=tenant.old`);
  await expect(page.getByRole("heading", { name: "This link did not work" })).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText("has expired (it lasts 7 days)")).toBeVisible();
});
