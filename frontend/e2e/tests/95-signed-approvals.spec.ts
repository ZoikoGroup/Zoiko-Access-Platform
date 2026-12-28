import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { PLATFORM, signIn } from "../helpers";

// Robot 95: each step towards live is signed, and a partner whose signature no longer holds says so
// (GHE-13 T-47, DEV-744). The list is given by the robot; the rule is covered by test_signed_approvals.py.
const cert = (key: string, signed: boolean) => ({
  public_id: key, connector_key: key, profile_version: "1", stage: "live", enrolled_by: "sam", certified_by: "iyer",
  live_by: "tess", note: "", created_at: "2026-12-23T09:00:00Z", regions: ["GB"], use_cases: ["booking"],
  contract_ref: "MSA-2026-001", scoped: true, auth_scheme: "", compatibility: { ok: true, problems: [], risk: "new", reasons: [] },
  signed, approvals: ["enrolled", "certified", "live"].map((step) => ({ step, actor: "x", at: "2026-12-23T09:00:00Z", valid: signed })),
});
test("a partner shows its signed approvals, or that a signature no longer holds", async ({ page }) => {
  test.setTimeout(150_000);
  await page.route("**/api/v1/platform/connectors", (r) => r.fulfill({ json: {
    connectors: [
      { connector_key: "acme-booking", profile_version: "1", simulated: false, source: "plugin", auth_scheme: "", changed: false, certification: cert("acme-booking", true) },
      { connector_key: "beta-labs", profile_version: "1", simulated: false, source: "plugin", auth_scheme: "", changed: false, certification: cert("beta-labs", false) },
    ],
    can_write: true, can_attest: true, not_loaded: [], applications: [],
  } }));
  await signIn(page, "platform", process.env.E2E_PLATFORM_LOGIN ?? PLATFORM.asker, PLATFORM.org, PLATFORM.password);
  await page.getByRole("button", { name: "Partner systems", exact: true }).first().click();
  await expect(page.getByText("Signed approvals: enrolled, certified, live.")).toBeVisible({ timeout: 60_000 });
  const broken = page.getByText("A signed approval no longer holds: this partner is not live until it is certified again");
  await expect(broken).toBeVisible();
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await broken.scrollIntoViewIfNeeded();
  await page.screenshot({ path: "test-results/signed-approvals-320.png" });
});
