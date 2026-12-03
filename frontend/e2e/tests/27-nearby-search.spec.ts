import { expect, test } from "@playwright/test";
import { API, LOGINS, SERVICE, addFreeTimes, apiToken, bearer, signIn } from "../helpers";

// Robot 27 (nearby search): with the patient's own location, Find Healthcare sorts by distance and
// shows the nearest site of each service. The browser is given a made-up position in London; the
// clinic's first site is put about 1 km away. Positions are only ever used rounded (about 1 km).
test.use({ geolocation: { latitude: 51.5074, longitude: -0.1278 }, permissions: ["geolocation"] });

test("a patient finds care near them", async ({ page, request }) => {
  // A site counts as "nearest" only where the service has a free time; earlier robots may have
  // booked every seeded one, so give the first site (the one placed on the map below) its own.
  await addFreeTimes(request);
  const headers = bearer(await apiToken(request, LOGINS.admin));
  const place = ((await (await request.get(`${API}locations`, { headers })).json()).locations as
    { id: string; name: string; phone: string; address: string }[])[0];
  const moved = await request.post(`${API}locations/${place.id}/contact`, {
    headers, data: { phone: place.phone, address: place.address, latitude: 51.5155, longitude: -0.1410 },
  });
  expect(moved.status(), "placing the clinic's site on the map").toBe(200);

  await signIn(page, "patient", LOGINS.patient);
  await page.locator(".nav-item", { hasText: "Find Healthcare" }).click();
  await page.getByRole("button", { name: "Use my location" }).click();
  await expect(page.getByText("Sorted by distance from you")).toBeVisible();
  const card = page.locator(".service", { has: page.getByRole("button", { name: SERVICE, exact: true }) }).first();
  await expect(card.getByText(`Nearest: ${place.name}`, { exact: false })).toBeVisible();
  // and the patient can forget it again: nothing about where they are is kept
  await page.getByRole("button", { name: "Stop using my location" }).click();
  await expect(page.getByRole("button", { name: "Use my location" })).toBeVisible();
});
