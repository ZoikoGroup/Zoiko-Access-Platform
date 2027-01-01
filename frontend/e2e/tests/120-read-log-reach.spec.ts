import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { PLATFORM, signIn } from "../helpers";

// Robot 120: the restore check can read where the database's logs reach instead of a person typing
// it, and says plainly when the database does not report it (GHE-18 D-03; DEV-799). The answers are
// stubbed; the reader itself is covered by test_recovery_plan.py.
test("the restore check fills in the log reach from the database, or says it cannot", async ({ page }) => {
  test.setTimeout(150_000);
  let calls = 0;
  await page.route("**/api/v1/platform/recovery-check", async (r) => {
    const body = JSON.parse(r.request().postData() ?? "{}");
    if (body.read_logs === true) {
      calls += 1;
      return r.fulfill({ json: { logs: calls === 1 ? { reach: null, source: "unknown" }
        : { reach: "2026-12-24T11:30:00+00:00", source: "wal_archive" } } });
    }
    return r.fulfill({ json: { restore: { restored_to: "2026-12-24T11:30:00+00:00", gap_seconds: 0, objective_seconds: 300, within_objective: true } } });
  });
  await signIn(page, "platform", process.env.E2E_PLATFORM_LOGIN ?? PLATFORM.asker, PLATFORM.org, PLATFORM.password);
  await page.getByRole("button", { name: "Failover and restore check", exact: true }).first().click();
  const reach = page.getByLabel(/^Logs reach until/);
  await page.getByRole("button", { name: "Read it from the database" }).click();
  await expect(page.getByText("The database does not say how far its logs reach")).toBeVisible({ timeout: 60_000 });
  await expect(reach).toHaveValue("");
  await page.getByRole("button", { name: "Read it from the database" }).click();
  await expect(reach).toHaveValue("2026-12-24T11:30:00+00:00");
  await expect(page.getByText("Filled in from the database (the last log file archived)")).toBeVisible();
  await page.getByLabel(/^Time asked for/).fill("2026-12-24T11:30:00Z");
  await page.getByRole("button", { name: "Measure it" }).click();
  await expect(page.getByText(/objective/).first()).toBeVisible();
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await page.setViewportSize({ width: 1280, height: 800 });
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await page.screenshot({ path: "test-results/read-log-reach.png" });
  await page.unrouteAll({ behavior: "ignoreErrors" });
});
