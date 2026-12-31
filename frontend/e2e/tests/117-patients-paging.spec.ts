import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { signIn } from "../helpers";

// Robot 117: the staff Patients page reads the registry a page at a time and offers "Show more
// patients" (DEV-794). The server's pages are stubbed so the test needs no hundred patients; the
// paging itself is test_patient_paging.py.
const row = (n: number) => ({
  id: `per_stub${n}`, patient_name: `Stub Patient ${n}`, status: "active", identity_status: "unverified",
  has_login: true, care: [], proxies: [], under_review: false, same_as_another: false, merged_into: "",
});

test("the patient list shows a page, then more on request", async ({ page }) => {
  test.setTimeout(200_000);
  await signIn(page, "staff", "e2e.reception@example.org");
  await page.route(/\/staff\/patients(\?|$)/, async (route) => {
    const more = route.request().url().includes("cursor=");
    await route.fulfill({
      status: 200, contentType: "application/json",
      body: JSON.stringify(more ? { patients: [row(4), row(5)], next_cursor: null }
        : { patients: [row(1), row(2), row(3)], next_cursor: "stub-cursor" }),
    });
  });
  await page.getByRole("navigation", { name: "Main" }).getByRole("button", { name: "Patients", exact: true }).click();
  await expect(page.getByText("3+ patients")).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText("Stub Patient 3")).toBeVisible();
  await expect(page.getByText("Stub Patient 4")).toHaveCount(0);
  await page.getByRole("textbox", { name: "Search patients by name" }).fill("Stub");
  await expect(page.getByText("look through the 3 patients loaded so far")).toBeVisible();
  await page.getByRole("textbox", { name: "Search patients by name" }).fill("");
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await page.setViewportSize({ width: 1280, height: 800 });
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await page.getByRole("button", { name: "Show more patients" }).click();
  await expect(page.getByText("Stub Patient 5")).toBeVisible();
  await expect(page.getByText("5 patients", { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Show more patients" })).toHaveCount(0);
  await page.screenshot({ path: "test-results/patients-paged.png" });
  await page.unrouteAll({ behavior: "ignoreErrors" });
});

test("three letters are searched across every patient on the server", async ({ page }) => {
  test.setTimeout(200_000);
  await signIn(page, "staff", "e2e.reception@example.org");
  const asked: string[] = [];
  await page.route(/\/staff\/patients(\?|$)/, async (route) => {
    const q = new URL(route.request().url()).searchParams.get("q") ?? "";
    asked.push(q);
    await route.fulfill({
      status: 200, contentType: "application/json",
      body: JSON.stringify(q ? { patients: [row(9)], next_cursor: null }
        : { patients: [row(1), row(2)], next_cursor: "stub-cursor" }),
    });
  });
  await page.getByRole("navigation", { name: "Main" }).getByRole("button", { name: "Patients", exact: true }).click();
  await expect(page.getByText("2+ patients")).toBeVisible({ timeout: 60_000 });
  const box = page.getByRole("textbox", { name: "Search patients by name" });
  await box.fill("St");                                    // too short: no server search
  await expect(page.getByText("look through the 2 patients loaded so far")).toBeVisible();
  expect(asked.every((q) => q === "")).toBe(true);
  await box.fill("Stub");
  await expect(page.getByText("Stub Patient 9")).toBeVisible({ timeout: 20_000 });
  await expect(page.getByText("Stub Patient 1", { exact: true })).toHaveCount(0);
  expect(asked).toContain("Stub");
  await expect(page.getByRole("button", { name: "Show more patients" })).toHaveCount(0);
  await page.screenshot({ path: "test-results/patients-search.png" });
  await page.unrouteAll({ behavior: "ignoreErrors" });
});
