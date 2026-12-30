import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { PLATFORM, signIn } from "../helpers";

// Robot 102: the failover and restore check explains a veto and a restore gap in plain words
// (GHE-18 A-08, D-03, D-04, D-05; DEV-755). The rules are covered by test_recovery_plan.py.
test("a vetoed failover says why and a restore gap is measured", async ({ page }) => {
  test.setTimeout(150_000);
  let sent: Record<string, unknown> | null = null;
  await page.route("**/api/v1/platform/recovery-check", async (r) => {
    const body = JSON.parse(r.request().postData() ?? "{}");
    if ("last_backup_at" in body) {
      return r.fulfill({ json: { backup: { last_backup_at: body.last_backup_at, age_hours: 30.5, allowed_hours: 26, covered: false, objective_at_risk: true } } });
    }
    if ("asked_for" in body) {
      return r.fulfill({ json: { restore: { restored_to: "2026-12-24T11:30:00+00:00", gap_seconds: 1800, objective_seconds: 300, within_objective: false } } });
    }
    sent = body;
    return r.fulfill({ json: { vetoes_known: [], verdict: { allowed: false, continuity: true,
      vetoes: ["target_country_not_cleared", "old_primary_not_fenced"] } } });
  });
  await signIn(page, "platform", process.env.E2E_PLATFORM_LOGIN ?? PLATFORM.asker, PLATFORM.org, PLATFORM.password);
  await page.getByRole("button", { name: "Failover and restore check", exact: true }).first().click();
  await page.getByLabel(/^Moving from/).fill("GB");
  await page.getByLabel(/^Moving to/).fill("US");
  await page.getByLabel(/^Countries the target/).fill("GB");
  await page.getByLabel(/^Who holds the copy/).fill("aws");
  await page.getByLabel(/^Witnesses that agree/).fill("2");
  await page.getByLabel(/^New fence number/).fill("8");
  await page.getByLabel(/^Last fence number/).fill("7");
  await page.getByRole("button", { name: "Check it" }).click();
  await expect(page.getByText("The target country is not one patient data may be held in")).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText("The old primary has not been fenced off")).toBeVisible();
  await expect(page.getByText("The service stays where it is and the continuity channel is engaged.")).toBeVisible();
  expect(sent).toMatchObject({ source_country: "GB", target_country: "US", witnesses_down: 2, fence_epoch: 8, old_primary_fenced: false });
  await page.getByLabel(/^Time asked for/).fill("2026-12-24T12:00:00Z");
  await page.getByLabel(/^Logs reach until/).fill("2026-12-24T11:30:00Z");
  await page.getByRole("button", { name: "Measure it" }).click();
  await expect(page.getByText("Gap 1800 s, past the 300 s objective: the objective fails.")).toBeVisible();
  await page.getByLabel(/^Last backup finished/).fill("2026-12-23T03:00:00Z");
  await page.getByRole("button", { name: "Check coverage" }).click();
  await expect(page.getByText("Recovery objective at risk").first()).toBeVisible();
  await expect(page.getByText(/30.5 hours ago, past the 26 hours allowed/)).toBeVisible();
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await page.getByText("Gap 1800 s, past the 300 s objective: the objective fails.").scrollIntoViewIfNeeded();
  await page.screenshot({ path: "test-results/recovery-check-320.png" });
});
