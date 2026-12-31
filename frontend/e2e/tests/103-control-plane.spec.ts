import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { PLATFORM, signIn } from "../helpers";

// Robot 103: the control plane page says what is refused while contact is lost (GHE-04 AT-18,
// DEV-757). The rule is covered by test_control_plane.py.
test("the control plane page lists what is refused and what still works", async ({ page }) => {
  test.setTimeout(150_000);
  await page.route("**/api/v1/platform/control-plane", (r) => r.fulfill({ json: {
    lost: true, mode: "no new entitlements",
    refused: [{ kind: "role_grant", label: "x" }, { kind: "transfer_approval", label: "x" }, { kind: "support_access_approval", label: "x" }],
    still_works: ["a", "b", "c"],
  } }));
  await signIn(page, "platform", process.env.E2E_PLATFORM_LOGIN ?? PLATFORM.asker, PLATFORM.org, PLATFORM.password);
  await page.getByRole("button", { name: "Control plane contact", exact: true }).first().click();
  await expect(page.getByText("Contact lost: nothing new is granted")).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText("A person is given a role at a site")).toBeVisible();
  await expect(page.getByText("A country approves a data transfer corridor")).toBeVisible();
  await expect(page.getByText("Everything already granted stays in force")).toBeVisible();
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await page.screenshot({ path: "test-results/control-plane-320.png" });
});
