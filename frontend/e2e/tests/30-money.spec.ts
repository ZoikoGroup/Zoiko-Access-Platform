import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { LOGINS, signIn } from "../helpers";

// Robot 30: the Money page shows where the money stands and a monthly statement that can be
// downloaded. The sums themselves are covered by backend tests (test_money.py).
test("staff see the money overview and download a monthly statement", async ({ page }) => {
  test.setTimeout(180_000);   // slow on a busy CI machine
  await signIn(page, "staff", LOGINS.admin);
  await page.locator(".nav-item", { hasText: "Money" }).first().click();
  await expect(page.getByRole("heading", { name: "Monthly statement" })).toBeVisible({ timeout: 60_000 });
  await expect(page.getByRole("heading", { name: "Unpaid bills by age" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Insurer payments awaited" })).toBeVisible();

  // this month: earlier robots made bills, but a fresh clinic has none, and then the page says so
  const download = page.getByRole("button", { name: "Download statement (CSV)" });
  const nothing = page.getByText("Nothing was recorded up to the end of this month.");
  await expect(page.getByRole("heading", { name: /^Money received \(/ }).first().or(nothing)).toBeVisible({ timeout: 60_000 });
  if (await download.isEnabled()) {
    const waiting = page.waitForEvent("download");
    await download.click();
    const file = await waiting;
    expect(file.suggestedFilename()).toMatch(/^zoiko-statement-\d{4}-\d{2}\.csv$/);
    const text = (await (await file.createReadStream()).toArray()).join("");
    expect(text.replace(/^﻿/, "").startsWith("Month,From,To,Currency,Part,Line,Amount")).toBe(true);
  }

  const result = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(result.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await page.getByRole("heading", { name: "Money", exact: true }).scrollIntoViewIfNeeded();
  await page.screenshot({ path: "test-results/money-wide.png" });
  await page.getByRole("heading", { name: "Monthly statement" }).scrollIntoViewIfNeeded();
  await page.screenshot({ path: "test-results/money-statement-wide.png" });
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await page.getByRole("heading", { name: "Money", exact: true }).scrollIntoViewIfNeeded();
  await page.screenshot({ path: "test-results/money-320.png" });
  await page.getByRole("heading", { name: "Monthly statement" }).scrollIntoViewIfNeeded();
  await page.screenshot({ path: "test-results/money-statement-320.png" });

  // a month before anything happened
  await page.getByLabel("Month", { exact: true }).fill("2001-01");
  await expect(nothing).toBeVisible({ timeout: 30_000 });
  await expect(download).toBeDisabled();
});
