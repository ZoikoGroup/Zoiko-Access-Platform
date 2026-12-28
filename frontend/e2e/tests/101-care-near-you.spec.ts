import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { LOGINS, signIn } from "../helpers";

// Robot 101: "Care near you" on the patient's home page (DEV-893). Zoiko's own notice comes before
// the browser is asked for the location; "Not now" asks nothing; after "Allow" the map and the
// numbered list show the clinic's places, nearest first, and "Book" opens Find care. The server's
// answer is given by the robot (the test clinic's sites have no map positions); the route itself is
// covered by tests/test_nearby_search.py.

const HERE = { latitude: 17.4375, longitude: 78.4483 };
const PLACES = {
  within_km: 10,
  places: [
    { id: "site-b", name: "Robot Clinic, Banjara Hills", address: "Road No. 2", phone: "+914012345602",
      organization: { id: "org", name: "E2E Clinic" }, latitude: 17.4156, longitude: 78.4347, distance_km: 2.8,
      services: [{ id: "svc-gp", name: "General Physician", category: "general", duration_minutes: 15,
        next_slot: "2027-01-04T04:30:00+00:00", next_slot_local: "2027-01-04T10:00:00", next_slot_zone: "Asia/Kolkata" }] },
    { id: "site-a", name: "Robot Clinic, Main Block", address: "1 Demo Road", phone: "",
      organization: { id: "org", name: "E2E Clinic" }, latitude: 17.4380, longitude: 78.4490, distance_km: 0.5,
      services: [] },
  ],
};

/** Counts how often the page asks the browser for the location: the notice must come first. */
async function countLocationAsks(page: Page) {
  await page.addInitScript(() => {
    const geo = navigator.geolocation;
    const real = geo.getCurrentPosition.bind(geo);
    (window as unknown as { asks: number }).asks = 0;
    geo.getCurrentPosition = (ok, bad, opts) => { (window as unknown as { asks: number }).asks += 1; real(ok, bad, opts); };
  });
}
const asks = (page: Page) => page.evaluate(() => (window as unknown as { asks: number }).asks);

test.use({ geolocation: HERE, permissions: ["geolocation"] });

test("the patient is asked by Zoiko first, sees nearby places on a map and a list, and books (DEV-893)", async ({ page }) => {
  test.setTimeout(150_000);
  let calls = 0;
  let sentLat = "";
  await page.route("**/api/v1/nearby?*", (r) => {
    calls += 1;
    sentLat = new URL(r.request().url()).searchParams.get("near_lat") ?? "";
    return r.fulfill({ json: PLACES });
  });
  await countLocationAsks(page);
  await signIn(page, "patient", LOGINS.patient);   // a fresh browser: nothing remembered yet

  const card = page.locator("section.nearby");
  await expect(card.getByRole("heading", { name: "Care near you" })).toBeVisible({ timeout: 30_000 });
  // Nothing is asked until the patient presses the button.
  expect(await asks(page)).toBe(0);
  await card.getByRole("button", { name: "Show care near me" }).click();
  const notice = page.getByRole("dialog", { name: "Use your location?" });
  await expect(notice).toBeVisible();
  await expect(notice.getByText("Your exact location stays on this device.", { exact: false })).toBeVisible();
  await expect(notice.getByText("We never save your location", { exact: false })).toBeVisible();
  expect(await asks(page)).toBe(0);

  // "Not now": the notice closes and the browser is never asked.
  await notice.getByRole("button", { name: "Not now" }).click();
  await expect(notice).toBeHidden();
  expect(await asks(page)).toBe(0);
  expect(calls).toBe(0);

  // "Allow": now the browser is asked, and the places come.
  await card.getByRole("button", { name: "Show care near me" }).click();
  await notice.getByRole("button", { name: "Allow" }).click();
  await expect(card.getByRole("img", { name: /Map: you in the middle and 2 places within 10 km/ })).toBeVisible();
  expect(await asks(page)).toBe(1);
  expect(sentLat).toBe("17.44");                     // rounded to about 1 km before it leaves
  const items = card.locator("ol.nearby-list > li");
  await expect(items).toHaveCount(2);
  await expect(items.nth(0)).toContainText("Robot Clinic, Main Block");      // nearest first, measured here
  await expect(items.nth(1)).toContainText("Robot Clinic, Banjara Hills");
  await expect(items.nth(0)).toContainText("No free times here at the moment.");
  await expect(items.nth(1)).toContainText("General Physician");

  const found = await new AxeBuilder({ page }).include("section.nearby").withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await page.screenshot({ path: "test-results/care-near-you-wide.png", fullPage: true });
  await page.setViewportSize({ width: 320, height: 700 });
  await expect(card.getByRole("img", { name: /Map:/ })).toBeVisible();
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect(overflow).toBeLessThanOrEqual(1);
  await page.screenshot({ path: "test-results/care-near-you-320.png", fullPage: true });
  await page.setViewportSize({ width: 1280, height: 900 });

  // Remembered on this device: next time the card fills itself; "Stop" forgets it.
  await page.reload();
  await expect(card.getByRole("img", { name: /Map:/ })).toBeVisible();
  await card.getByRole("button", { name: "Stop using my location" }).click();
  await expect(card.getByRole("button", { name: "Show care near me" })).toBeVisible();
  expect(await page.evaluate(() => localStorage.getItem("zoiko.nearby"))).toBeNull();

  // "Book" opens Find care.
  await card.getByRole("button", { name: "Show care near me" }).click();
  await page.getByRole("dialog", { name: "Use your location?" }).getByRole("button", { name: "Allow" }).click();
  await card.getByRole("button", { name: "Book General Physician at Robot Clinic, Banjara Hills" }).click();
  await expect(page.getByRole("heading", { name: "Find Care" })).toBeVisible();
});
