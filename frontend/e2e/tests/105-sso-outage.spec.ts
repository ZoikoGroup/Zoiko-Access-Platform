import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { PLATFORM, signIn } from "../helpers";

// Robot 105: support opens the staff password form for a customer whose identity provider is down
// (GHE-06 AT-38, DEV-761). The rules are covered by test_sso_outage.py.
test("support can open and close the password form for a customer that requires organization sign-in", async ({ page }) => {
  test.setTimeout(150_000);
  let posted: { minutes?: number; reason?: string; end?: boolean } | null = null;
  await page.route("**/api/v1/platform/overview", async (route) => {
    const response = await route.fetch();
    const body = await response.json();
    const first = body.tenants.find((t: { type: string }) => t.type !== "platform");
    if (first) { first.staff_sso_required = true; first.sso_outage_until = ""; }
    await route.fulfill({ response, json: body });
  });
  await page.route("**/api/v1/platform/customers/*/sso-outage", async (route) => {
    posted = route.request().postDataJSON();
    await route.fulfill({ json: { customer: { id: "x", name: "x", until: "" } } });
  });
  await signIn(page, "platform", process.env.E2E_PLATFORM_LOGIN ?? PLATFORM.asker, PLATFORM.org, PLATFORM.password);
  await page.getByRole("button", { name: "Settings", exact: true }).first().click();
  await expect(page.getByText("Identity provider outage")).toBeVisible({ timeout: 60_000 });
  const open = page.getByRole("button", { name: "Open password sign-in" }).first();
  await expect(open).toBeDisabled();                                  // a reason is needed first
  await page.getByLabel(/^Reason for opening it for/).first().fill("The provider's status page says it is down.");
  await expect(open).toBeEnabled();
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await open.scrollIntoViewIfNeeded();
  await page.screenshot({ path: "test-results/sso-outage-320.png" });
  await open.click();
  await expect.poll(() => posted?.minutes).toBe(60);
  expect(posted?.reason).toContain("status page");
  await page.unrouteAll({ behavior: "ignoreErrors" });
});
