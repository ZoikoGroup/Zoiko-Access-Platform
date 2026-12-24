import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { PLATFORM, signIn } from "../helpers";

// Robot 98: a corridor between two countries shows which country has approved and which has not
// (GHE-04 AT-23, DEV-751). The list is given by the robot; the rule is covered by test_transfer_corridors.py.
const corridor = (id: string, state: string, source: string | null, receiving: string | null) => ({
  public_id: id, source_country: "GB", receiving_country: "US", purpose: "partner_webhooks", state,
  requested_by: "Priya", reason: "A US partner reads results for UK patients.",
  source_approved_by: source, receiving_approved_by: receiving, created_at: "2026-12-23T09:00:00Z",
});
test("a corridor shows which country has approved and which is still waiting", async ({ page }) => {
  test.setTimeout(150_000);
  await page.route("**/api/v1/platform/transfers", (r) => r.fulfill({ json: {
    corridors: [corridor("c1", "requested", "Iyer", null), corridor("c2", "approved", "Iyer", "Rao")],
    purposes: ["partner_webhooks", "care_referral", "results_sharing"], can_write: true, can_attest: true,
  } }));
  await signIn(page, "platform", process.env.E2E_PLATFORM_LOGIN ?? PLATFORM.asker, PLATFORM.org, PLATFORM.password);
  await page.getByRole("button", { name: "Data transfers between countries", exact: true }).first().click();
  await expect(page.getByText("Sending country: approved by Iyer").first()).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText("Receiving country: waiting for approval")).toBeVisible();
  await expect(page.getByText("Receiving country: approved by Rao")).toBeVisible();
  await expect(page.getByRole("button", { name: "Approve for the receiving country" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Approve for the sending country" })).toHaveCount(0);
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await page.getByText("Receiving country: waiting for approval").scrollIntoViewIfNeeded();
  await page.screenshot({ path: "test-results/transfer-corridors-320.png" });
});
