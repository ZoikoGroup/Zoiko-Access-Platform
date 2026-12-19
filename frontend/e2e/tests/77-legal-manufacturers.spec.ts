import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { PLATFORM, signIn } from "../helpers";

// Robot 77: a safety officer keeps the list of legal manufacturers a regulated statement may name
// (GHE-08 AT05, DEV-703). The server is stubbed; the rule itself is test_manufacturers.py.
test("a safety officer adds a legal manufacturer and takes one off the list", async ({ page }) => {
  test.setTimeout(150_000);
  const made = (id: string, name: string, status: string) => ({ public_id: id, name, status, added_by_ref: "x", created_at: "2026-12-01T00:00:00+00:00" });
  let list = [made("m1", "Example Devices Ltd", "active")];
  const sent: Record<string, unknown>[] = [];
  await page.route("**/api/v1/platform/purposes", (r) => r.fulfill({ json: { purposes: [], capabilities: ["booking"] } }));
  await page.route("**/api/v1/platform/manufacturers", async (r) => {
    if (r.request().method() === "POST") {
      sent.push(r.request().postDataJSON());
      list = [...list, made("m2", String(sent[0].name), "active")];
      return r.fulfill({ status: 201, json: { manufacturer: list[1] } });
    }
    return r.fulfill({ json: { manufacturers: list, can_decide: true } });
  });
  await page.route("**/api/v1/platform/manufacturers/m1/retire", (r) => {
    list = [{ ...list[0], status: "retired" }, ...list.slice(1)];
    return r.fulfill({ json: { manufacturer: list[0] } });
  });
  await signIn(page, "platform", "iyer@zoiko.example", PLATFORM.org, PLATFORM.password);   // a safety officer (R12)
  await page.getByRole("button", { name: "Intended purposes", exact: true }).first().click();
  await expect(page.getByText("Example Devices Ltd")).toBeVisible({ timeout: 60_000 });
  await page.getByLabel("Manufacturer name").fill("Second Maker GmbH");
  await page.getByRole("button", { name: "Add to the list" }).click();
  await expect(page.getByText("Added to the list.")).toBeVisible();
  expect(sent).toEqual([{ name: "Second Maker GmbH" }]);
  await page.getByRole("button", { name: "Take Example Devices Ltd off the list" }).click();
  await expect(page.getByText(/Taken off the list\./)).toBeVisible();
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  const card = page.getByText("Legal manufacturers", { exact: true });
  await card.evaluate((e) => e.scrollIntoView({ block: "start" }));
  await page.screenshot({ path: "test-results/manufacturers-wide.png" });
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await card.evaluate((e) => e.scrollIntoView({ block: "start" }));
  await page.screenshot({ path: "test-results/manufacturers-320.png" });
});
