import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { PLATFORM, signIn } from "../helpers";

// Robot 58: a partner system that changed since it was certified says so (GHE-13 T-48). The list is
// given by the robot; the rule is covered by test_connector_certification.py.
test("support sees that a changed partner system must be certified again", async ({ page }) => {
  test.setTimeout(150_000);
  await page.route("**/api/v1/platform/connectors", (r) => r.fulfill({ json: {
    connectors: [{ connector_key: "acme-booking", profile_version: "1+mutual-tls", simulated: false, source: "plugin",
      auth_method: "mutual-tls", changed: true, certification: null }],
    can_write: true, can_attest: true, not_loaded: [], applications: [],
  } }));
  await signIn(page, "platform", process.env.E2E_PLATFORM_LOGIN ?? PLATFORM.asker, PLATFORM.org, PLATFORM.password);
  await page.getByRole("button", { name: "Partner systems", exact: true }).first().click();
  const line = page.getByText("This system changed since it was certified (it now signs in with mutual-tls).");
  await expect(line).toBeVisible({ timeout: 60_000 });
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await line.scrollIntoViewIfNeeded();
  await page.screenshot({ path: "test-results/connector-changed-320.png" });
});
