import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { PLATFORM, signIn } from "../helpers";

// Robot 94: a country pack names the cells it is for, and the page says so (GHE-04 AT-09,
// DEV-743). The server is stubbed; the rules are in backend/tests/test_pack_cells.py.
test("a pack that names its cells says which, and the editor changes them", async ({ page }) => {
  test.setTimeout(150_000);
  const pack = {
    id: "robot-pack", public_id: "robot-pack", pack_ref: "gb-cells", country: "GB", service: "care_navigation", revision: 1,
    status: "draft", content_hash: "0".repeat(64), note: "", author: "a", created_at: "2026-12-01T00:00:00+00:00",
    approvals: {}, missing: [], expired: false, days_left: 200, no_purpose: [], signature: { key_id: "", valid: false }, owner: "", owner_id: "",
    manifest: { settings: { data_request_days: 30, emergency_number: "", default_language: "", time_zone: "", cells: ["UK-01", "UK-02"] },
      capabilities: {}, evidence: { legal: "PROVIDED", dpia: "PROVIDED", cyber: "PROVIDED", clinical: "PROVIDED" },
      validity: { expires_on: "2027-06-22" } },
  };
  await page.route("**/api/v1/platform/packs", (r) => r.fulfill({ json: { packs: [pack], enforced: true, countries: [] } }));
  await signIn(page, "platform", process.env.E2E_PLATFORM_LOGIN ?? PLATFORM.asker, PLATFORM.org, PLATFORM.password);
  await page.getByRole("button", { name: "Country packs", exact: true }).first().click();
  await expect(page.getByText("For cells UK-01, UK-02.")).toBeVisible({ timeout: 60_000 });
  await page.getByRole("button", { name: "Edit", exact: true }).click();
  const cells = page.getByLabel("Cells this pack is for").last();   // the new-pack form has one too
  await expect(cells).toHaveValue("UK-01, UK-02");
  await cells.fill("UK-03");
  await expect(cells).toHaveValue("UK-03");
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await cells.evaluate((e) => e.scrollIntoView({ block: "center" }));
  await page.screenshot({ path: "test-results/pack-cells-320.png" });
});
