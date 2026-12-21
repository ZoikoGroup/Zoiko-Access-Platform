import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { PLATFORM, signIn } from "../helpers";

// Robot 84: the claim history of a capability lists each version's marketing claim, marks a changed
// claim, and shows who proposed and approved it (GHE-08 AT02, DEV-732). The server is stubbed; the
// history itself is built in test_claim_history.py.
test("a capability's marketing claim history shows each version and who decided it", async ({ page }) => {
  test.setTimeout(150_000);
  const row = {
    public_id: "robot-hist-2", capability: "booking", version: 2, statement: "Lets patients book an appointment with a clinic.",
    classification: "administrative", intended_users: "Patients and clinic staff", legal_manufacturer: "",
    allowed_roles: [], allowed_specialties: [], min_age: null, max_age: null,
    marketing_claim: "Diagnoses skin conditions from a photo", status: "draft", note: "",
    created_at: "2026-12-01T00:00:00+00:00", reclassifies: true, reviews: 0, reviews_needed: 2, rto_minutes: null,
  };
  await page.route("**/api/v1/platform/purposes", (r) => r.fulfill({ json: { purposes: [row], capabilities: ["booking"] } }));
  await page.route("**/api/v1/platform/manufacturers", (r) => r.fulfill({ json: { manufacturers: [], can_decide: false } }));
  await page.route("**/api/v1/platform/care-operators", (r) => r.fulfill({ json: { care_operators: [], can_decide: false } }));
  await page.route("**/api/v1/platform/purposes/booking/claims", (r) => r.fulfill({ json: { capability: "booking", versions: [
    { public_id: "robot-hist-1", version: 1, status: "approved", marketing_claim: "", changed: false, reclassifies: false,
      trail: [{ what: "proposed", at: "2026-11-01T00:00:00+00:00", by: "Asha Rao" }, { what: "approved", at: "2026-11-02T00:00:00+00:00", by: "Dev Iyer" }] },
    { public_id: "robot-hist-2", version: 2, status: "draft", marketing_claim: "Diagnoses skin conditions from a photo", changed: true, reclassifies: true,
      trail: [{ what: "proposed", at: "2026-12-01T00:00:00+00:00", by: "Asha Rao" }] },
  ] } }));
  await signIn(page, "platform", process.env.E2E_PLATFORM_LOGIN ?? PLATFORM.asker, PLATFORM.org, PLATFORM.password);
  await page.getByRole("button", { name: "Intended purposes", exact: true }).first().click();
  await page.getByRole("button", { name: "Claim history" }).click({ timeout: 60_000 });
  const list = page.getByRole("list", { name: "Marketing claim history for booking" });
  await expect(list.getByText("no marketing claim")).toBeVisible();
  await expect(list.getByText("claim changed")).toBeVisible();
  await expect(list.getByText(/approved .*Dev Iyer/)).toBeVisible();
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await page.setViewportSize({ width: 320, height: 640 });
  await list.evaluate((e) => e.scrollIntoView({ block: "center" }));
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await page.screenshot({ path: "test-results/claim-history-320.png" });
});
