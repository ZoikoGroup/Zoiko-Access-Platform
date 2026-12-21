import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { PLATFORM, signIn } from "../helpers";

// Robot 93: a country pack can be for one UK nation, and the page says so (GHE-04 AT-03, DEV-740).
// The server is stubbed; the rules are in backend/tests/test_regional_packs.py.
test("a pack for one UK nation says which, and the editor can change it", async ({ page }) => {
  test.setTimeout(150_000);
  const pack = {
    id: "robot-pack", public_id: "robot-pack", pack_ref: "gb-scotland", country: "GB", service: "scotland", revision: 1,
    status: "draft", content_hash: "0".repeat(64), note: "", author: "a", created_at: "2026-12-01T00:00:00+00:00",
    approvals: {}, missing: [], expired: false, days_left: 200, no_purpose: [], signature: { key_id: "", valid: false }, owner: "", owner_id: "",
    manifest: { settings: { data_request_days: 14, emergency_number: "", default_language: "", time_zone: "", region: "GB-SCT" },
      capabilities: {}, evidence: { legal: "PROVIDED", dpia: "PROVIDED", cyber: "PROVIDED", clinical: "PROVIDED" },
      validity: { expires_on: "2027-06-22" } },
  };
  await page.route("**/api/v1/platform/packs", (r) => r.fulfill({ json: { packs: [pack], enforced: true, countries: [] } }));
  await signIn(page, "platform", process.env.E2E_PLATFORM_LOGIN ?? PLATFORM.asker, PLATFORM.org, PLATFORM.password);
  await page.getByRole("button", { name: "Country packs", exact: true }).first().click();
  await expect(page.getByText("Only for Scotland.")).toBeVisible({ timeout: 60_000 });
  await page.getByRole("button", { name: "Edit", exact: true }).click();
  const applies = page.getByLabel("Applies to").last();    // the new-pack form has one too
  await expect(applies).toHaveValue("GB-SCT");
  await applies.selectOption("");
  await expect(applies).toHaveValue("");
  await applies.selectOption("GB-WLS");
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await applies.evaluate((e) => e.scrollIntoView({ block: "center" }));
  await page.screenshot({ path: "test-results/regional-pack-320.png" });
});
