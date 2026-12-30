import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { PLATFORM, signIn } from "../helpers";

// Robot 109: a live partner also waits for independent test proof, and the screen explains when the
// same person tried to give both (GHE-13 T-64, DEV-766). The server is stubbed; the rule itself is
// test_partner_checklist.py.
test("a support person records independent test proof and is told when it must be someone else", async ({ page }) => {
  test.setTimeout(150_000);
  const lab = { public_id: "lab1", label: "City Lab", key_id: "pc.lab1.0001", allowed_types: ["partner.lab."],
    state: "pending", customer_ref: "cust1", customer_name: "Robot Clinic", created_at: "2026-12-18T09:00:00Z",
    checks: { identity: true, legal: true, security: true, sandbox_test: true, independent_test: false, dpia: false } };
  let attempts = 0;
  const sent: Record<string, unknown>[] = [];
  await page.route("**/api/v1/platform/partner-checks", (r) => r.fulfill({ json: { partners: [lab] } }));
  await page.route("**/api/v1/platform/partner-checks/cust1/lab1/independent_test", (r) => {
    attempts += 1;
    if (attempts === 1) {
      return r.fulfill({ status: 403, json: { code: "POLICY_DENIED", title: "Not allowed", fields: ["independent"] } });
    }
    sent.push(r.request().postDataJSON());
    lab.checks.independent_test = true;
    return r.fulfill({ json: { client: {} } });
  });
  await signIn(page, "platform", "vikram@zoiko.example", PLATFORM.org, PLATFORM.password);   // support (R11)
  await page.locator(".nav-item", { hasText: "Partner checks" }).click();
  const box = page.getByLabel(/Independent test proof check note for City Lab/i);
  await expect(box).toBeVisible({ timeout: 60_000 });
  await box.fill("Report ITR-7 by an outside tester");
  const record = page.getByRole("button", { name: /Record independent test proof check/i });
  await record.click();
  await expect(page.getByRole("alert").filter({ hasText: "two different people" })).toBeVisible();
  await record.click();
  await expect(page.getByText("Recorded").first()).toBeVisible();
  expect(sent).toEqual([{ note: "Report ITR-7 by an outside tester" }]);
  // A live partner also waits for its privacy impact assessment (DEV-770).
  await expect(page.getByLabel(/Privacy impact assessment check note for City Lab/i)).toBeVisible();
  await expect(page.getByRole("button", { name: /Record privacy impact assessment check/i })).toBeVisible();
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await page.screenshot({ path: "test-results/independent-proof-320.png" });
  await page.unrouteAll({ behavior: "ignoreErrors" });
});
