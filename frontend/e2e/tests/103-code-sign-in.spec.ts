import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { API, APPS, LOGINS, ORG, PASSWORD } from "../helpers";

// Robot 103: a patient signs in with only an email or mobile number and a code (DEV-896). No
// clinic name, no password. The robot cannot read the email, so it answers the two code steps
// itself; to finish with a REAL session it signs the same test patient in with the password behind
// the scenes and hands that answer back. The server side (who gets a code, tries, expiry, shared
// phones, two clinics) is covered by tests/test_code_sign_in.py.

async function realSession(page: Page) {
  const r = await page.request.post(`${API}auth/login`, { data: { organization: ORG, login: LOGINS.patient, password: PASSWORD } });
  expect(r.status()).toBe(200);
  return r.json();
}

test("a patient signs in with an email and a 6-digit code, no clinic name or password (DEV-896)", async ({ page }) => {
  test.setTimeout(120_000);
  const asked: unknown[] = [];
  const typed: unknown[] = [];
  await page.route("**/api/v1/auth/code", async (r) => { asked.push(r.request().postDataJSON()); await r.fulfill({ status: 202, json: { sent: true } }); });
  await page.route("**/api/v1/auth/code/verify", async (r) => {
    const body = r.request().postDataJSON() as { code: string };
    typed.push(body);
    if (body.code !== "246810") return r.fulfill({ status: 401, json: { code: "UNAUTHENTICATED", title: "Not signed in" } });
    return r.fulfill({ json: await realSession(page) });
  });

  await page.goto(`${APPS.patient}/`);
  // The code way is the first thing shown: no Organization field, no password.
  await expect(page.getByLabel("Email or mobile number")).toBeVisible();
  await expect(page.getByLabel("Organization")).toHaveCount(0);
  await expect(page.getByLabel("Password", { exact: true })).toHaveCount(0);
  expect((await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze()).violations).toEqual([]);

  await page.getByLabel("Email or mobile number").fill(LOGINS.patient);
  await page.getByRole("button", { name: "Send me a code" }).click();
  await expect(page.getByText(`If ${LOGINS.patient} belongs to an account, we have sent it a 6-digit code.`)).toBeVisible();
  expect(asked).toEqual([{ contact: LOGINS.patient }]);

  const code = page.getByLabel("Your 6-digit code");
  await code.fill("111111");
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page.getByRole("alert")).toContainText("That code is not right");
  await code.fill("246810");
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page.getByRole("button", { name: "Sign out" })).toBeVisible({ timeout: 20_000 });
  expect(typed).toHaveLength(2);
});

test("one phone for two accounts: the accounts are offered after the code, and one is chosen (DEV-896)", async ({ page }) => {
  test.setTimeout(120_000);
  await page.route("**/api/v1/auth/code", (r) => r.fulfill({ status: 202, json: { sent: true } }));
  await page.route("**/api/v1/auth/code/verify", (r) => r.fulfill({ json: { choose: [
    { ticket: "zc1.mum", clinic: "E2E Clinic", login: "m***@example.org" },
    { ticket: "zc1.son", clinic: "E2E Clinic", login: "s***@example.org" },
  ] } }));
  let chosen = "";
  await page.route("**/api/v1/auth/code/choose", async (r) => {
    chosen = (r.request().postDataJSON() as { ticket: string }).ticket;
    await r.fulfill({ json: await realSession(page) });
  });

  await page.goto(`${APPS.patient}/`);
  await page.getByLabel("Email or mobile number").fill("+91 98480 12345");
  await page.getByRole("button", { name: "Send me a code" }).click();
  await page.getByLabel("Your 6-digit code").fill("135791");
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  const list = page.getByRole("list", { name: "Your accounts" });
  await expect(list.getByRole("button")).toHaveCount(2);
  await list.getByRole("button", { name: /s\*\*\*@example\.org/ }).click();
  await expect(page.getByRole("button", { name: "Sign out" })).toBeVisible({ timeout: 20_000 });
  expect(chosen).toBe("zc1.son");
});

test("the password form is still one tap away (DEV-896)", async ({ page }) => {
  await page.goto(`${APPS.patient}/`);
  await page.getByRole("button", { name: "Sign in with a password instead" }).click();
  await expect(page.getByLabel("Organization")).toBeVisible();
  await page.getByRole("button", { name: "Sign in with a code instead" }).click();
  await expect(page.getByLabel("Email or mobile number")).toBeVisible();
});
