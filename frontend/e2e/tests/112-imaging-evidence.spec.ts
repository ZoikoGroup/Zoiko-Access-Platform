import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { LOGINS, signIn } from "../helpers";

// Robot 112: staff see the imaging studies a partner filed by identity (GHE-13 T-28, DEV-774).
// The server is stubbed; the identity rules are covered by test_imaging_identity.py.
test("staff see verified imaging evidence with its version and status", async ({ page }) => {
  test.setTimeout(150_000);
  const items = [
    { id: "img2", request: "ord-1", study_uid: "1.2.840.113619.2.55.3.604688119.969.1268071829.6", version: 2, series: 3,
      state: "current", partner: "City Lab", received_at: "2026-12-29T10:00:00Z" },
    { id: "img1", request: "ord-1", study_uid: "1.2.840.113619.2.55.3.604688119.969.1268071829.6", version: 1, series: 2,
      state: "superseded", partner: "City Lab", received_at: "2026-12-28T10:00:00Z" },
  ];
  await page.route("**/api/v1/staff/fhir/imaging", (r) => r.fulfill({ json: { items } }));
  await signIn(page, "staff", LOGINS.admin);
  await page.locator(".nav-item", { hasText: "Integrations" }).click();
  await expect(page.getByText("Imaging evidence from partners")).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText("version 2").first()).toBeVisible();
  await expect(page.getByText("Replaced by a newer version")).toBeVisible();
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await page.getByText("Imaging evidence from partners").scrollIntoViewIfNeeded();
  await page.screenshot({ path: "test-results/imaging-evidence-320.png" });
  await page.unrouteAll({ behavior: "ignoreErrors" });
});
