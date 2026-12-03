import { expect, test, type APIRequestContext } from "@playwright/test";
import { API, APPS, LOGINS, apiToken, bearer, signIn } from "../helpers";

// Robot 26 (A11, DEV-423, DEV-425): a person's devices for push alerts are listed on their own page,
// and each can be turned off there. A headless browser cannot make a real push subscription, so the
// device is added through the API with a real P-256 key pair, as a browser would send it.
const b64u = (bytes: ArrayBuffer | Uint8Array) => Buffer.from(bytes as ArrayBuffer).toString("base64url");

async function addDevice(request: APIRequestContext, login: string, label: string) {
  const headers = bearer(await apiToken(request, login));
  const state = await (await request.get(`${API}my/push`, { headers })).json();
  if (!state.available) return false;                    // this server has no push set up
  const pair = await crypto.subtle.generateKey({ name: "ECDH", namedCurve: "P-256" }, true, ["deriveBits"]);
  const subscription = {
    endpoint: `https://fcm.googleapis.com/fcm/send/robot-${Date.now()}`,
    keys: { p256dh: b64u(await crypto.subtle.exportKey("raw", pair.publicKey)), auth: b64u(crypto.getRandomValues(new Uint8Array(16))) },
  };
  const r = await request.post(`${API}my/push`, { headers, data: { subscription, label } });
  expect(r.status(), "adding a push device").toBe(200);
  return true;
}

test("a patient sees their push device and turns it off", async ({ page, request }) => {
  const label = `Robot phone ${Date.now() % 100000}`;
  test.skip(!(await addDevice(request, LOGINS.patient, label)), "push is not set up on this server");
  await signIn(page, "patient", LOGINS.patient);
  await page.locator(".nav-item", { hasText: "Notifications" }).click();
  const card = page.locator(".card", { hasText: "Alerts on your phone or computer" });
  await expect(card).toBeVisible();
  await expect(card.getByText("It never says what changed or about whom", { exact: false })).toBeVisible();
  const row = card.locator("li", { hasText: label });
  await expect(row).toBeVisible();
  await row.getByRole("button", { name: "Turn off" }).click();
  await expect(card.locator("li", { hasText: label })).toHaveCount(0);
});

test("a doctor sees the push card on their account page", async ({ page, request }) => {
  const label = `Robot pager ${Date.now() % 100000}`;
  test.skip(!(await addDevice(request, LOGINS.doctor, label)), "push is not set up on this server");
  await signIn(page, "doctor", LOGINS.doctor);
  await page.locator(".nav-item", { hasText: "My account" }).click();
  const card = page.locator(".card", { hasText: "Alerts on your phone or computer" });
  await expect(card.getByText("when a result you ordered comes back critical", { exact: false })).toBeVisible();
  const row = card.locator("li", { hasText: label });
  await expect(row).toBeVisible();
  await row.getByRole("button", { name: "Turn off" }).click();
  await expect(card.locator("li", { hasText: label })).toHaveCount(0);
});
