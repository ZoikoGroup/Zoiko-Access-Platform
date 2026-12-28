import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { PLATFORM, signIn } from "../helpers";

// Robot 85: a drifted country pack with no owner says so, and support names one (GHE-18 F-02,
// DEV-733). The server is stubbed; the rule is test_pack_owner.py.
test("support names the owner of a country pack that has drifted", async ({ page }) => {
  test.setTimeout(150_000);
  let pack = {
    id: "robot-pack", public_id: "robot-pack", pack_ref: "gb-robot", country: "GB", service: "care_navigation", revision: 1,
    status: "signed", content_hash: "0".repeat(64), note: "", author: "a", created_at: "2026-12-01T00:00:00+00:00",
    approvals: {}, missing: [], expired: false, days_left: 200, no_purpose: [], signature: { key_id: "k", valid: false }, owner: "", owner_id: "",
    manifest: { settings: { data_request_days: 30, emergency_number: "999", default_language: "en", time_zone: "Europe/London" },
      capabilities: {}, evidence: { legal: "PROVIDED", dpia: "PROVIDED", cyber: "PROVIDED", clinical: "PROVIDED" },
      validity: { expires_on: "2027-06-22" } },
  };
  let sent: Record<string, unknown> = {};
  await page.route("**/api/v1/platform/packs", (r) => r.fulfill({ json: { packs: [pack], enforced: true, countries: [] } }));
  await page.route("**/api/v1/platform/incidents/on-call-staff", (r) => r.fulfill({ json: { staff: [{ id: "p1", name: "Asha Rao" }, { id: "p2", name: "Dev Iyer" }] } }));
  await page.route("**/api/v1/platform/packs/robot-pack/owner", (r) => {
    sent = r.request().postDataJSON();
    pack = { ...pack, owner: "Dev Iyer", owner_id: "p2" };
    return r.fulfill({ json: { pack } });
  });
  await signIn(page, "platform", process.env.E2E_PLATFORM_LOGIN ?? PLATFORM.asker, PLATFORM.org, PLATFORM.password);
  await page.getByRole("button", { name: "Country packs", exact: true }).first().click();
  await expect(page.getByText("No owner named, and this pack has drifted")).toBeVisible({ timeout: 60_000 });
  await page.getByRole("button", { name: "Name an owner" }).click();
  await page.getByLabel("Owner of gb-robot").selectOption("p2");
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await page.getByLabel("Owner of gb-robot").evaluate((e) => e.scrollIntoView({ block: "center" }));
  await page.screenshot({ path: "test-results/pack-owner-320.png" });
  await page.getByRole("button", { name: "Save owner" }).click();
  await expect.poll(() => sent.owner).toEqual("p2");
  await expect(page.getByText("Owner: Dev Iyer")).toBeVisible();
});
