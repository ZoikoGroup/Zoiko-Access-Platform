import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { PLATFORM, signIn } from "../helpers";

// Robot 56: a pack that asks for a feature with no stated purpose says so and cannot be approved
// (GHE-08 AT01). The pack is given by the robot; the rule is covered by test_packs.py.
test("a country pack with an unstated purpose cannot be approved", async ({ page }) => {
  test.setTimeout(150_000);
  const pack = {
    public_id: "robot-pack", pack_ref: "gb-robot", country: "GB", service: "care_navigation", revision: 1,
    status: "expert_review", content_hash: "0".repeat(64), note: "", author: "a", created_at: "2026-12-01T00:00:00+00:00",
    approvals: {}, missing: [], expired: false, days_left: null, signature: null, no_purpose: ["clinical_ai", "booking"],
    manifest: { settings: { data_request_days: 30, emergency_number: "999", default_language: "en", time_zone: "Europe/London" },
      capabilities: {}, evidence: { legal: "PROVIDED", dpia: "PROVIDED", cyber: "PROVIDED", clinical: "PROVIDED" },
      validity: { expires_on: "2026-12-22" } },
  };
  await page.route("**/api/v1/platform/packs", (r) => r.fulfill({ json: { packs: [pack], enforced: true, countries: [] } }));
  await signIn(page, "platform", process.env.E2E_PLATFORM_LOGIN ?? PLATFORM.asker, PLATFORM.org, PLATFORM.password);
  await page.getByRole("button", { name: "Country packs", exact: true }).first().click();
  const pill = page.getByText("No approved purpose statement for: clinical ai, booking.");
  await expect(pill).toBeVisible({ timeout: 60_000 });
  await expect(page.getByRole("button", { name: "Approve (legal)" })).toBeDisabled();
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await pill.evaluate((e) => e.scrollIntoView({ block: "center" }));
  await page.screenshot({ path: "test-results/pack-purpose-wide.png" });
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await pill.evaluate((e) => e.scrollIntoView({ block: "center" }));
  await page.screenshot({ path: "test-results/pack-purpose-320.png" });
});
