import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { PLATFORM, signIn } from "../helpers";

// Robot 69: a country pack shows the day each piece of evidence stops being good, and its quiet
// hours (GHE-04 AT-28, GHE-16 TC30). The pack is given by the robot; the rules are covered by
// test_pack_continuity.py and test_quiet_hours_levels.py.
test("support sees the evidence dates of a country pack", async ({ page }) => {
  test.setTimeout(150_000);
  const pack = {
    public_id: "robot-pack-2", pack_ref: "gb-robot", country: "GB", service: "care_navigation", revision: 1,
    status: "signed", content_hash: "0".repeat(64), note: "", author: "a", created_at: "2026-12-01T00:00:00+00:00",
    approvals: {}, missing: [], expired: false, days_left: 40, no_purpose: [], signature: { key_id: "k", valid: true },
    manifest: { settings: { data_request_days: 30, emergency_number: "999", default_language: "en", time_zone: "Europe/London",
        quiet_hours: { start: "22:00", end: "07:00" } },
      capabilities: {}, evidence: { legal: "PROVIDED", dpia: "PROVIDED", cyber: "PROVIDED", clinical: "PROVIDED" },
      validity: { expires_on: "2027-12-22", evidence_until: { legal: "2027-01-25" } } },
  };
  await page.route("**/api/v1/platform/packs", (r) => r.fulfill({ json: { packs: [pack], enforced: true, countries: [] } }));
  await signIn(page, "platform", process.env.E2E_PLATFORM_LOGIN ?? PLATFORM.asker, PLATFORM.org, PLATFORM.password);
  await page.getByRole("button", { name: "Country packs", exact: true }).first().click();
  const line = page.getByText("Evidence good until: legal 2027-01-25");
  await expect(line).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText("Review due in 40 days")).toHaveCount(0);   // only the last 30 days warn
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await line.evaluate((e) => e.scrollIntoView({ block: "center" }));
  await page.screenshot({ path: "test-results/pack-evidence-wide.png" });
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await line.evaluate((e) => e.scrollIntoView({ block: "center" }));
  await page.screenshot({ path: "test-results/pack-evidence-320.png" });
});
