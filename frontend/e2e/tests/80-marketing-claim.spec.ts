import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { PLATFORM, signIn } from "../helpers";

// Robot 80: a statement records its marketing claim, and a changed claim is shown as needing two
// different safety officers (GHE-08 AT02, DEV-723). The server is stubbed; the rule itself is in
// test_purposes.py.
test("a purpose statement records a marketing claim and a changed one needs two reviewers", async ({ page }) => {
  test.setTimeout(150_000);
  const row = {
    public_id: "robot-claim", capability: "booking", version: 2, statement: "Lets patients book an appointment with a clinic.",
    classification: "administrative", intended_users: "Patients and clinic staff", legal_manufacturer: "",
    allowed_roles: [], allowed_specialties: [], min_age: null, max_age: null,
    marketing_claim: "Diagnoses skin conditions from a photo", status: "draft", note: "",
    created_at: "2026-12-01T00:00:00+00:00", reclassifies: true, reviews: 0, reviews_needed: 2, rto_minutes: null,
  };
  let sent: Record<string, unknown> = {};
  await page.route("**/api/v1/platform/purposes", async (r) => {
    if (r.request().method() === "POST") { sent = r.request().postDataJSON(); return r.fulfill({ status: 201, json: { purpose: row } }); }
    return r.fulfill({ json: { purposes: [row], capabilities: ["booking", "messaging"] } });
  });
  await page.route("**/api/v1/platform/manufacturers", (r) => r.fulfill({ json: { manufacturers: [], can_decide: false } }));
  await page.route("**/api/v1/platform/care-operators", (r) => r.fulfill({ json: { care_operators: [], can_decide: false } }));
  await signIn(page, "platform", process.env.E2E_PLATFORM_LOGIN ?? PLATFORM.asker, PLATFORM.org, PLATFORM.password);
  await page.getByRole("button", { name: "Intended purposes", exact: true }).first().click();
  await expect(page.getByText("Marketing claim: Diagnoses skin conditions from a photo.")).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText(/classed as or claims, so two different safety officers/)).toBeVisible();
  const claim = page.getByLabel("Marketing claim (if any)");
  await claim.fill("Diagnoses skin conditions from a photo");
  await expect(page.getByText(/needs two different safety officers/).first()).toBeVisible();
  await page.getByLabel("Capability").selectOption({ index: 1 });
  await page.getByLabel(/^Class/).selectOption("administrative");
  await page.getByLabel("What it is for").fill("Lets patients book an appointment with a clinic.");
  await page.getByLabel("Who uses it").fill("Patients and clinic staff");
  await page.getByRole("button", { name: /propose/i }).first().click();
  await expect.poll(() => sent.marketing_claim).toEqual("Diagnoses skin conditions from a photo");
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await claim.evaluate((e) => e.scrollIntoView({ block: "center" }));
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await page.screenshot({ path: "test-results/marketing-claim-320.png" });
});
