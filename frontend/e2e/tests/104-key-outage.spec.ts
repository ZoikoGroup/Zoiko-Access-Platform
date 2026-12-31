import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { PLATFORM, signIn } from "../helpers";

// Robot 104: while the field key cannot be loaded the platform overview says so, how long, and how
// much protected work is waiting (GHE-18 B-10, DEV-759). The rule is in test_key_outage.py.
test("the overview names a key outage and the protected backlog", async ({ page }) => {
  test.setTimeout(150_000);
  await page.route("**/api/v1/platform/overview", async (route) => {
    const response = await route.fetch();
    const body = await response.json();
    body.key_service = { down: true, down_seconds: 600, grace_seconds: 120, incident_open: true };
    body.outbox = { ...body.outbox, pending: 7 };
    body.mail = { ...body.mail, queued: 4 };
    await route.fulfill({ response, json: body });
  });
  await signIn(page, "platform", process.env.E2E_PLATFORM_LOGIN ?? PLATFORM.asker, PLATFORM.org, PLATFORM.password);
  const note = page.getByText(/The field key has been unreachable for 10 minute/);
  await expect(note).toBeVisible({ timeout: 60_000 });
  await expect(note).toContainText("7 events and 4 emails are waiting");
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await note.scrollIntoViewIfNeeded();
  await page.screenshot({ path: "test-results/key-outage-320.png" });
});
