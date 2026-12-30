import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { PARTNER_LOGINS, signIn } from "../helpers";

// Robot 113: a developer can give a partner key the right to read the status of an order it was
// given, and the key list says so in plain words (GHE-13 T-11, GHE-06 AT-24, DEV-778). The server is
// stubbed; the rules are in test_order_reads.py.
test("a key can be given the order-status scope and the list says what it may do", async ({ page }) => {
  test.setTimeout(150_000);
  const dev = PARTNER_LOGINS[5];
  const key = { public_id: "pc1", label: "City Lab app", key_id: "pc.cust1.0001", allowed_types: ["partner.lab."],
    state: "active", rate_per_minute: 60, created_at: "2026-12-30T09:00:00Z",
    checks: { identity: true, legal: true, security: true }, last_used_at: null,
    scopes: ["orders:read"], environment: "sandbox" };
  let sent: Record<string, unknown> | null = null;
  await page.route(/\/api\/v1\/staff\/integrations\/partners$/, (r) => {
    if (r.request().method() === "POST") { sent = r.request().postDataJSON(); return r.fulfill({ status: 201, json: { client: key } }); }
    return r.fulfill({ json: { clients: [key] } });
  });
  await signIn(page, "partners", dev.login, dev.org);
  await page.locator(".nav-item", { hasText: "API keys" }).click();
  await expect(page.getByText("read the status of orders they were given")).toBeVisible({ timeout: 60_000 });
  await page.getByLabel("Name").fill("City Lab app");
  await page.getByLabel(/Read the status of an order the partner was given/).check();
  await page.getByRole("button", { name: /add/i }).last().click();
  await expect.poll(() => sent).not.toBeNull();
  expect((sent as unknown as { scopes: string[] }).scopes).toContain("orders:read");
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await page.getByLabel(/Read the status of an order the partner was given/).scrollIntoViewIfNeeded();
  await page.screenshot({ path: "test-results/order-read-scope-320.png" });
  await page.unrouteAll({ behavior: "ignoreErrors" });
});
