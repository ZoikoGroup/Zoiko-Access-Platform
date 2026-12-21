import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { PLATFORM, SAFETY, signIn } from "../helpers";

// Robot 92: a safety officer proposes how long an unanswered clinical handoff may wait, and cannot
// approve their own proposal (GHE-18 E-10, DEV-741). The server is stubbed; the rules are in
// backend/tests/test_escalation_protocol.py.
test("a safety officer proposes an escalation protocol and another approves it", async ({ page }) => {
  test.setTimeout(180_000);
  let protocols: Record<string, unknown>[] = [];
  let sent: Record<string, unknown> = {};
  let me = "officer-1";
  const state = () => ({
    protocols: [...protocols].reverse(), can_decide: true, me,
    wait_hours: protocols.some((p) => p.status === "approved") ? 4 : null,
  });
  await page.route("**/api/v1/platform/escalation-protocols", (r) => {
    if (r.request().method() === "POST") {
      sent = r.request().postDataJSON();
      protocols = [{ id: "p1", revision: 1, wait_hours: 4, basis: String(sent.basis), status: "proposed", proposed_by: "officer-1", decided_by: "", note: "", decided_at: null, created_at: "2026-12-21T09:00:00+00:00" }];
      return r.fulfill({ status: 201, json: { protocol: protocols[0] } });
    }
    return r.fulfill({ json: state() });
  });
  await page.route("**/api/v1/platform/escalation-protocols/p1/approve", (r) => {
    protocols = [{ ...protocols[0], status: "approved", decided_by: "officer-2", decided_at: "2026-12-21T10:00:00+00:00" }];
    return r.fulfill({ json: { protocol: protocols[0] } });
  });
  await signIn(page, "platform", SAFETY.first, PLATFORM.org, PLATFORM.password);
  await page.getByRole("button", { name: "Hazards", exact: true }).click();
  await expect(page.getByText("Unanswered handoffs are not escalated.")).toBeVisible({ timeout: 60_000 });
  await page.getByLabel("Escalate after (hours, 1 to 24)").fill("4");
  await page.getByLabel("Why this wait is safe").fill("A doctor answers within four hours in the day");
  await page.getByRole("button", { name: "Propose this protocol" }).click();
  await expect.poll(() => sent.wait_hours).toEqual(4);
  await expect(page.getByText("You proposed this one: a different safety officer must approve it.")).toBeVisible();
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await page.getByText("You proposed this one").evaluate((e) => e.scrollIntoView({ block: "center" }));
  await page.screenshot({ path: "test-results/escalation-protocol-320.png" });

  // Another officer opens it and approves.
  await page.setViewportSize({ width: 1280, height: 900 });
  me = "officer-2";
  await page.getByRole("button", { name: "Incidents", exact: true }).click();
  await page.getByRole("button", { name: "Hazards", exact: true }).click();
  await page.getByRole("button", { name: "Approve", exact: true }).click();
  await expect(page.getByText("after 4 hours.")).toBeVisible();
});
