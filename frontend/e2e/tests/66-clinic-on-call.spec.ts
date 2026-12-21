import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { LOGINS, signIn } from "../helpers";

// Robot 66: the clinic's on-call rota says when it has run out (GHE-16 TC45). The rota is mocked;
// the rules are covered by test_clinic_on_call.py.
test("a stale on-call rota is flagged on the team page", async ({ page }) => {
  test.setTimeout(150_000);
  const rota = {
    shifts: [{ public_id: "shift-0001", owner: "Dr Priya Raman", can_act: true,
      starts_at: "2026-12-20T03:30:00Z", ends_at: "2026-12-20T12:30:00Z" }],
    covered_now: false, covered_until: null, stale: true,
    people: [{ id: "a-1", name: "Dr Priya Raman" }], can_manage: true,
  };
  await page.route("**/api/v1/staff/on-call", (r) => r.fulfill({ json: rota }));
  await signIn(page, "staff", LOGINS.admin);
  await page.locator(".nav-item", { hasText: "Team" }).click();
  const button = page.getByRole("button", { name: "Add to rota" });
  await expect(button).toBeVisible({ timeout: 60_000 });
  await expect(page.getByRole("alert").filter({ hasText: "Nobody is on call now" })).toBeVisible();
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await button.evaluate((e) => e.scrollIntoView({ block: "center" }));
  await page.screenshot({ path: "test-results/clinic-on-call-wide.png" });
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await button.evaluate((e) => e.scrollIntoView({ block: "center" }));
  await page.screenshot({ path: "test-results/clinic-on-call-320.png" });
});
