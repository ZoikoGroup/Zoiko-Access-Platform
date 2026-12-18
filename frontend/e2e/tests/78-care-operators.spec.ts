import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { PLATFORM, signIn } from "../helpers";

// Robot 78: a safety officer keeps the list of care operators a statement may need, and marks a
// statement as needing one (GHE-08 AT06, DEV-707). The server is stubbed; the rule itself is
// test_care_operators.py.
test("a safety officer adds a care operator and marks a statement as needing one", async ({ page }) => {
  test.setTimeout(150_000);
  const made = (id: string, name: string, status: string) => ({ public_id: id, name, status, added_by_ref: "x", created_at: "2026-12-01T00:00:00+00:00" });
  let list = [made("o1", "North Clinic Group", "active")];
  const added: Record<string, unknown>[] = [];
  const proposed: Record<string, unknown>[] = [];
  await page.route("**/api/v1/platform/purposes", (r) => {
    if (r.request().method() === "POST") {
      proposed.push(r.request().postDataJSON());
      return r.fulfill({ status: 201, json: { purpose: {} } });
    }
    return r.fulfill({ json: { purposes: [], capabilities: ["booking"] } });
  });
  await page.route("**/api/v1/platform/care-operators", async (r) => {
    if (r.request().method() === "POST") {
      added.push(r.request().postDataJSON());
      list = [...list, made("o2", String(added[0].name), "active")];
      return r.fulfill({ status: 201, json: { care_operator: list[1] } });
    }
    return r.fulfill({ json: { care_operators: list, can_decide: true } });
  });
  await page.route("**/api/v1/platform/care-operators/o1/retire", (r) => {
    list = [{ ...list[0], status: "retired" }, ...list.slice(1)];
    return r.fulfill({ json: { care_operator: list[0] } });
  });
  await signIn(page, "platform", "iyer@zoiko.example", PLATFORM.org, PLATFORM.password);   // a safety officer (R12)
  await page.getByRole("button", { name: "Intended purposes", exact: true }).first().click();
  await expect(page.getByText("North Clinic Group")).toBeVisible({ timeout: 60_000 });
  // the list: add one, take one off
  await page.getByLabel("Care operator name").last().fill("South Hospital Trust");
  await page.getByRole("button", { name: "Add care operator" }).click();
  await expect(page.getByText("Added to the list.")).toBeVisible();
  expect(added).toEqual([{ name: "South Hospital Trust" }]);
  await page.getByRole("button", { name: "Take North Clinic Group off the list" }).click();
  await expect(page.getByText(/Taken off the list\./)).toBeVisible();
  // the statement form: the name is asked for only once the box is ticked
  await expect(page.getByLabel("Care operator name")).toHaveCount(1);
  await page.getByLabel(/^Used only with a care operator/).check();
  await expect(page.getByLabel("Care operator name")).toHaveCount(2);
  await page.getByLabel("Capability").selectOption("booking");
  await page.getByLabel(/^Class/).selectOption("administrative");
  await page.getByLabel(/^What it is for/).fill("Lets a patient book an appointment with the clinic they chose.");
  await page.getByLabel(/^Who uses it/).fill("Patients and clinic reception staff");
  await page.getByLabel("Care operator name").first().fill("South Hospital Trust");
  await page.getByRole("button", { name: "Propose", exact: true }).click();
  await expect.poll(() => proposed.length).toBe(1);
  expect(proposed[0]).toMatchObject({ care_operator_required: true, care_operator: "South Hospital Trust" });
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  const card = page.getByText("Care operators", { exact: true });
  await card.evaluate((e) => e.scrollIntoView({ block: "start" }));
  await page.screenshot({ path: "test-results/care-operators-wide.png" });
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await card.evaluate((e) => e.scrollIntoView({ block: "start" }));
  await page.screenshot({ path: "test-results/care-operators-320.png" });
});
