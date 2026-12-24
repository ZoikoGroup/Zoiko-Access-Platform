import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { PLATFORM, signIn } from "../helpers";

// Robot 100: support says which country it works from, and a refusal for want of a transfer
// corridor is explained (GHE-06 AT-29, DEV-752). The rule is covered by test_support_corridor.py.
test("support can name the country it works from and is told when no corridor allows it", async ({ page }) => {
  test.setTimeout(150_000);
  let sent: Record<string, unknown> | null = null;
  await page.route("**/api/v1/auth/two-step", (r) => r.fulfill({ json: { two_step: { available: true, on: true, recovery_codes_left: 8 } } }));
  await page.route("**/api/v1/platform/support-access", async (r) => {
    if (r.request().method() === "POST") {
      sent = JSON.parse(r.request().postData() ?? "{}");
      return r.fulfill({ status: 403, contentType: "application/json", body: JSON.stringify({
        code: "POLICY_DENIED", title: "Not allowed", fields: ["transfer"] }) });
    }
    return r.fulfill({ json: { access: [], customers: [{ id: "c1", name: "Demo Clinic" }],
      scopes: [{ code: "setup", label: "Clinic setup" }], minutes: [10, 20] } });
  });
  await signIn(page, "platform", process.env.E2E_PLATFORM_LOGIN ?? PLATFORM.asker, PLATFORM.org, PLATFORM.password);
  await page.getByRole("button", { name: "Support access", exact: true }).first().click();
  await page.getByLabel(/^Customer/).selectOption("c1");
  await page.getByLabel(/^Ticket number/).fill("ZD-1042");
  await page.getByLabel(/^Why/).fill("Bookings are not showing for the North clinic");
  await page.getByRole("checkbox").first().check();
  await page.getByLabel(/^Working from/).fill("in");
  await expect(page.getByText("Leave blank when you work from the customer's own country.")).toBeVisible();
  await page.getByRole("button", { name: "Ask for access" }).click();
  await expect(page.getByRole("alert")).toContainText("open transfer corridor");
  expect(sent).toMatchObject({ working_from: "IN" });
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await page.getByRole("alert").scrollIntoViewIfNeeded();
  await page.screenshot({ path: "test-results/support-working-from-320.png" });
});
