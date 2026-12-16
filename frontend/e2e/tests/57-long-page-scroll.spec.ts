import { expect, test } from "@playwright/test";
import { PLATFORM, signIn } from "../helpers";

// Robot 57: a long page scrolls inside the app, and the window itself never does. Hidden
// screen-reader text far down a list once made the whole window scrollable, which pushed the top
// bar and menu out of view and left the screen blank below. The list is given by the robot.
test("a long requirements list does not make the window scroll", async ({ page }) => {
  test.setTimeout(150_000);
  const requirements = Array.from({ length: 200 }, (_, n) => ({ public_id: `r${n}`, source: "GHE-18", req_id: `H-${n}`,
    group: "g", title: "A requirement", status: "partly", evidence: "Shown by a test." }));
  await page.route("**/api/v1/platform/traceability?**", (r) => r.fulfill({ json: {
    requirements, can_write: true, summary: { "GHE-18": { total: 200, met: 0, partly: 200, not_built: 0 } } } }));
  await signIn(page, "platform", process.env.E2E_PLATFORM_LOGIN ?? PLATFORM.asker, PLATFORM.org, PLATFORM.password);
  await page.getByRole("button", { name: "Requirements matrix", exact: true }).first().click();
  await expect(page.locator("b", { hasText: "GHE-18 H-199" })).toBeVisible({ timeout: 60_000 });
  for (const size of [{ width: 1280, height: 640 }, { width: 320, height: 640 }]) {
    await page.setViewportSize(size);
    expect(await page.evaluate(() => document.documentElement.scrollHeight - document.documentElement.clientHeight),
      `window scroll at ${size.width}px`).toBeLessThanOrEqual(1);
    await page.locator("b", { hasText: "GHE-18 H-199" }).scrollIntoViewIfNeeded();
    await expect(page.getByRole("button", { name: "Sign out" })).toBeInViewport();
    await page.screenshot({ path: `test-results/long-page-${size.width}.png` });
  }
});
