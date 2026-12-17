import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { LOGINS, signIn } from "../helpers";

// Robot 75: when the clinic's market is switched off, a patient still sees the conversations they
// already have, and a new message is refused in plain words (GHE-04 AT-20, AT-29, DEV-688). What is
// allowed and refused is covered by test_market_off_messages_referrals.py; the answers are given
// by the robot.
test("a patient keeps their conversations and is told a new message cannot be sent", async ({ page }) => {
  test.setTimeout(150_000);
  await page.route("**/api/v1/messages/threads*", (r) => {
    if (r.request().method() === "POST") {
      return r.fulfill({ status: 403, json: { code: "JURISDICTION_INACTIVE", title: "Not switched on", fields: ["messaging"] } });
    }
    return r.fulfill({ json: { threads: [
      { id: "THR-OLD0001", subject: "About my appointment", status: "open", last_message_at: "2026-12-10T09:00:00+00:00", unread: 0, unread_for_me: 0 },
    ], next_cursor: null } });
  });
  await signIn(page, "patient", LOGINS.patient);
  await page.locator(".nav-item", { hasText: "Messages" }).first().click();
  await expect(page.getByText("About my appointment")).toBeVisible({ timeout: 60_000 });
  await page.getByLabel("Subject").fill("A new question");
  await page.getByLabel("Your message").fill("Can I change my time?");
  await page.getByRole("button", { name: "Send to the clinic" }).click();
  const alert = page.getByRole("alert").filter({ hasText: "not yet approved for your organization's country" });
  await expect(alert).toBeVisible({ timeout: 30_000 });
  await expect(page.getByText("About my appointment")).toBeVisible();
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await alert.scrollIntoViewIfNeeded();
  await page.screenshot({ path: "test-results/messages-off-wide.png" });
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await alert.scrollIntoViewIfNeeded();
  await page.screenshot({ path: "test-results/messages-off-320.png" });
});
