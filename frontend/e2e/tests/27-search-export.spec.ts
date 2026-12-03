import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { LOGINS, signIn } from "../helpers";

// Robot 27: staff search bills and claims on the server and download what matches as a CSV file.
const cases = [
  { name: "bills", nav: "Billing", form: "Search bills", box: "Bill number", none: "No bill matches this search.", file: /^zoiko-bills-\d{4}-\d{2}-\d{2}\.csv$/, header: "Bill,Made on,Status" },
  { name: "claims", nav: "Claims", form: "Search claims", box: "Claim number or what was done", none: "No claim matches this search.", file: /^zoiko-claims-\d{4}-\d{2}-\d{2}\.csv$/, header: "Claim,State,Payer" },
];

for (const c of cases) {
  test(`staff search ${c.name} and download the matches`, async ({ page }) => {
    test.setTimeout(180_000);   // slow on a busy CI machine
    await signIn(page, "staff", LOGINS.admin);
    await page.locator(".nav-item", { hasText: c.nav }).first().click();
    const search = page.getByRole("search", { name: c.form });
    await search.getByLabel(c.box).fill("zz-no-such-thing");
    await search.getByRole("button", { name: "Search", exact: true }).click();
    await expect(page.getByText(c.none)).toBeVisible();
    await search.getByRole("button", { name: "Clear" }).click();
    await expect(page.getByText(c.none)).toHaveCount(0);
    const waiting = page.waitForEvent("download");
    await search.getByRole("button", { name: "Download CSV" }).click();
    const file = await waiting;
    expect(file.suggestedFilename()).toMatch(c.file);
    const text = (await (await file.createReadStream()).toArray()).join("");
    expect(text.replace(/^﻿/, "").startsWith(c.header)).toBe(true);
    const result = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
    expect(result.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
    await page.setViewportSize({ width: 320, height: 640 });
    const sideways = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(sideways).toBeLessThanOrEqual(1);
    await search.scrollIntoViewIfNeeded();
    await page.screenshot({ path: `test-results/search-${c.name}-320.png` });
    await page.setViewportSize({ width: 1280, height: 800 });
    await search.scrollIntoViewIfNeeded();
    await page.screenshot({ path: `test-results/search-${c.name}-wide.png` });
  });
}
