import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { PLATFORM, signIn } from "../helpers";

// Robot 101: the telemetry privacy filter page shows what may leave and what was refused, by kind
// only (GHE-18 A-03, DEV-754). The rule is covered by test_telemetry_export.py.
test("the privacy filter page lists refusals by kind and never a value", async ({ page }) => {
  test.setTimeout(150_000);
  const kinds = ["label not on the list", "person or object identifier", "email address", "telephone number", "NHS number", "secret", "free text"];
  await page.route("**/api/v1/platform/telemetry-filter", (r) => r.fulfill({ json: {
    allowed_labels: ["route", "class", "le", "region"], max_characters: 80, max_words: 4,
    refused: kinds.map((kind, i) => ({ kind, count: i === 1 ? 3 : i === 6 ? 1 : 0 })), refused_total: 4,
  } }));
  await signIn(page, "platform", process.env.E2E_PLATFORM_LOGIN ?? PLATFORM.asker, PLATFORM.org, PLATFORM.password);
  await page.getByRole("button", { name: "Privacy filter for telemetry", exact: true }).first().click();
  await expect(page.getByText("A person or object identifier")).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText("3 refused")).toBeVisible();
  await expect(page.getByText("Free text (such as a message body)")).toBeVisible();
  await expect(page.getByText("An email address", { exact: true })).toHaveCount(0);
  await expect(page.getByText("A value may be at most 80 characters and 4 words.")).toBeVisible();
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await page.getByText("3 refused").scrollIntoViewIfNeeded();
  await page.screenshot({ path: "test-results/telemetry-filter-320.png" });
});
