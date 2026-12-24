import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { PLATFORM, signIn } from "../helpers";

// Robot 106: approving an outgoing address sends the country the data is kept in, and a sandbox
// address refused by a real server is explained in words (GHE-18 F-10, DEV-762). The rule is
// covered by test_environment_guard.py.
test("approving sends the country, and a refused sandbox address is explained", async ({ page }) => {
  test.setTimeout(150_000);
  let sent: { data_country?: string } | null = null;
  await page.route("**/api/v1/platform/egress", (r) => r.request().method() === "GET" ? r.fulfill({ json: {
    mode: "enforce", can_decide: true, customers: [{ id: "c1", name: "Demo Clinic" }],
    permits: [{ id: "p1", customer: "c1", customer_name: "Demo Clinic", host: "sandbox.lab.example.com", purpose: "connector",
      state: "proposed", proposed_by: "the customer", decided_by: "", decided_at: null, reason: "", asked_at: "2026-12-24T10:00:00Z" }],
  } }) : r.continue());
  await page.route("**/api/v1/platform/egress/p1/approve", async (r) => {
    sent = r.request().postDataJSON();
    await r.fulfill({ status: 422, contentType: "application/json", json: { title: "Invalid", code: "VALIDATION_FAILED", fields: ["sandbox_address"] } });
  });
  await signIn(page, "platform", process.env.E2E_PLATFORM_LOGIN ?? PLATFORM.asker, PLATFORM.org, PLATFORM.password);
  await page.getByRole("button", { name: "Outgoing addresses", exact: true }).first().click();
  await expect(page.getByText("sandbox.lab.example.com")).toBeVisible({ timeout: 60_000 });
  await expect(page.getByLabel(/^Country where sandbox.lab.example.com keeps the data/)).toHaveValue("GB");
  await page.getByRole("button", { name: "Approve", exact: true }).click();
  await expect(page.getByRole("alert").filter({ hasText: "names itself as a sandbox" })).toBeVisible();
  expect(sent?.data_country).toBe("GB");
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await page.screenshot({ path: "test-results/sandbox-address-320.png" });
  await page.unrouteAll({ behavior: "ignoreErrors" });
});
