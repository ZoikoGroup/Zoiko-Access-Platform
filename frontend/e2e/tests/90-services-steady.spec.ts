import { expect, test } from "@playwright/test";
import { LOGINS, signIn } from "../helpers";

// Robot 90: the staff Services page does not blank and reload itself. The staff app checks the
// server every 10 seconds; that used to rebuild the `staff` object, which made the page reload its
// lists and flash "Loading..." (the screen enlarging and shrinking). With the fix the list is
// asked for once, however long the page stays open.
test("the Services page stays put while the app checks the server", async ({ page }) => {
  test.setTimeout(200_000);
  let asked = 0;
  await page.route(/\/api\/v1\/services\?all=1$/, (r) => { asked += 1; return r.fulfill({ json: { services: [{
    id: "s1", name: "General Physician", category: "general_physician", description: "", duration_minutes: 30, mode: "in_person",
    status: "active", listing_state: "published", organization: { id: "o1", name: "Demo Clinic" }, waiting: 0,
    next_slot_local: null, next_slot_zone: null, listing: { can_approve: false, you_requested: false } }] } }); });
  await signIn(page, "staff", LOGINS.admin);
  await page.locator(".nav-item", { hasText: "Services" }).first().click();
  await expect(page.getByText("General Physician").first()).toBeVisible({ timeout: 60_000 });
  const before = asked;
  let blanked = false;
  const watch = setInterval(() => { void page.getByText("Loading").first().isVisible().then((v) => { if (v) blanked = true; }).catch(() => undefined); }, 250);
  await page.waitForTimeout(25_000);                 // two health checks (10 s apart) and a bit more
  clearInterval(watch);
  expect(asked).toBe(before);                        // never asked again
  expect(blanked).toBe(false);                       // never replaced by "Loading..."
});
