import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { PLATFORM, signIn } from "../helpers";

// Robot 81: a signed country pack that no longer matches its signature offers "Restore approved
// version" (GHE-18 F-02, DEV-726). The server is stubbed; the rule is test_pack_restore.py.
test("support restores the approved version of a country pack that drifted", async ({ page }) => {
  test.setTimeout(150_000);
  let pack = {
    id: "robot-pack", public_id: "robot-pack", pack_ref: "gb-robot", country: "GB", service: "care_navigation", revision: 1,
    status: "signed", content_hash: "0".repeat(64), note: "", author: "a", created_at: "2026-12-01T00:00:00+00:00",
    approvals: {}, missing: [], expired: false, days_left: 200, no_purpose: [], signature: { key_id: "k", valid: false },
    manifest: { settings: { data_request_days: 30, emergency_number: "999", default_language: "en", time_zone: "Europe/London" },
      capabilities: {}, evidence: { legal: "PROVIDED", dpia: "PROVIDED", cyber: "PROVIDED", clinical: "PROVIDED" },
      validity: { expires_on: "2027-06-22" } },
  };
  let restored = 0;
  await page.route("**/api/v1/platform/packs", (r) => r.fulfill({ json: { packs: [pack], enforced: true, countries: [] } }));
  await page.route("**/api/v1/platform/packs/robot-pack/restore", (r) => {
    restored += 1;
    pack = { ...pack, signature: { key_id: "k", valid: true } };
    return r.fulfill({ json: { pack } });
  });
  await signIn(page, "platform", process.env.E2E_PLATFORM_LOGIN ?? PLATFORM.asker, PLATFORM.org, PLATFORM.password);
  await page.getByRole("button", { name: "Country packs", exact: true }).first().click();
  const notice = page.getByText("This pack no longer matches its signature, so its features are switched off.");
  await expect(notice).toBeVisible({ timeout: 60_000 });
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await notice.evaluate((e) => e.scrollIntoView({ block: "center" }));
  await page.screenshot({ path: "test-results/pack-restore-320.png" });
  await page.getByRole("button", { name: "Restore approved version" }).click();
  await expect.poll(() => restored).toBe(1);
  await expect(notice).toHaveCount(0);                                   // valid again: the notice is gone
});
