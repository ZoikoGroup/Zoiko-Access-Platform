import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { LOGINS, PARTNER_LOGINS, signIn } from "../helpers";

// Robot 33: the Exceptions page says when a held result is a correction. Making a partner send a
// wrong correction takes a whole lab journey, so the held list is given by the robot; the rules
// are covered by backend tests (test_safety_gaps.py).
test("staff see that a held result is a correction", async ({ page }) => {
  test.setTimeout(120_000);   // slow on a busy CI machine
  await page.route("**/api/v1/exchange/held", (r) => r.fulfill({ json: { held: [
    { id: "robot-held", request: "robot-request", ref_no: "EX-ROBOT01", token: "ORD-ROBOT01", label: "Blood test", partner: "E2E Lab", reason: "patient_mismatch", status: "held", is_correction: true, replaces: 2, created_at: "2026-12-04T09:00:00+00:00" },
    { id: "robot-older", request: "robot-request-3", ref_no: "EX-ROBOT03", token: "ORD-ROBOT03", label: "Blood test", partner: "E2E Lab", reason: "older_version", status: "held", is_correction: true, replaces: 0, created_at: "2026-12-04T11:00:00+00:00" },
  ], closed: [
    { id: "robot-closed", ref_no: "EX-ROBOT02", token: "ORD-ROBOT02", label: "Blood test", partner: "E2E Lab", why: "delivered", closed_at: "2026-12-04T10:00:00+00:00" },
  ] } }));
  await signIn(page, "staff", LOGINS.admin);
  await page.locator(".nav-item", { hasText: "Exceptions" }).first().click();
  const note = page.getByText("A correction to a result already delivered.", { exact: false }).first();
  await expect(note).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText("Earlier versions it replaces: 2.", { exact: false })).toBeVisible();
  await expect(page.getByText("A newer result was filed for this request.")).toBeVisible();
  await expect(page.getByText("it repeats a version that was already replaced", { exact: false })).toBeVisible();  // GHE-13 T-37
  const result = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(result.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await note.scrollIntoViewIfNeeded();
  await page.screenshot({ path: "test-results/held-correction-wide.png" });
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await note.scrollIntoViewIfNeeded();
  await page.screenshot({ path: "test-results/held-correction-320.png" });
});

test("a lab can state the order number and date of birth on a correction", async ({ page }) => {
  test.setTimeout(120_000);
  const row = { id: "robot-request", ref_no: "EX-ROBOT01", token: "ORD-ROBOT01", label: "Blood test", kind: "lab_order", urgency: "routine", from: "E2E Clinic",
    state: "result_available", decision_note: "", result_ref: "RES-ROBOT01", on_hold: false, consent: "granted", identity: null,
    created_at: "2026-12-04T09:00:00+00:00", accepted_at: "2026-12-04T09:10:00+00:00", result_at: "2026-12-04T10:00:00+00:00", last_held: null };
  await page.route(/\/api\/v1\/exchange\/incoming(\?.*)?$/, (r) => r.fulfill({ json: { requests: [row], next_cursor: null } }));
  let sent: Record<string, unknown> = {};
  await page.route("**/api/v1/exchange/incoming/robot-request/correct", (r) => {
    sent = r.request().postDataJSON();
    return r.fulfill({ json: { request: { ...row, held: true } } });
  });
  const lab = PARTNER_LOGINS[0];
  await signIn(page, "partners", lab.login, lab.org);
  await page.locator(".nav-item", { hasText: "Incoming requests" }).first().click();
  await page.getByRole("button", { name: "Send a correction" }).click({ timeout: 60_000 });
  const form = page.getByRole("region", { name: "Correction for ORD-ROBOT01" });
  await form.getByLabel("Order number on your result", { exact: false }).fill("ORD-OTHER");
  await form.getByLabel("Patient's date of birth on your result", { exact: false }).fill("1955-01-30");
  const result = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(result.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await form.screenshot({ path: "test-results/correction-form-wide.png" });
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  // nothing in the form may stick out past its own box on a phone
  expect(await form.evaluate((el) => { const right = el.getBoundingClientRect().right; return [...el.querySelectorAll("textarea, input, select, small, button")].filter((x) => x.getBoundingClientRect().right > right + 1).map((x) => x.tagName + " " + (x.getAttribute("aria-label") ?? x.textContent?.slice(0, 30))); })).toEqual([]);
  expect(await form.evaluate((el) => el.getBoundingClientRect().right - el.parentElement!.getBoundingClientRect().right)).toBeLessThanOrEqual(1);
  await form.getByRole("button", { name: "Send the correction" }).scrollIntoViewIfNeeded();
  await page.screenshot({ path: "test-results/correction-form-320.png" });
  await form.getByRole("button", { name: "Send the correction" }).click();
  await expect.poll(() => sent.order_ref).toBe("ORD-OTHER");
  expect(sent.patient_birth_date).toBe("1955-01-30");
});
