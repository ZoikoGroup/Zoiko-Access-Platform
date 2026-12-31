import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { APPS, LOGINS, ORG, PASSWORD } from "../helpers";

// Robot 108: a partner app sends a clinic manager to approve its access (GHE-13 T-09, DEV-765).
// The rules are covered by test_oauth_partner.py; here the consent screen is checked.
const RETURN = "https://app.example.org/callback";
const ASK = `client_id=zpc_demo&redirect_uri=${encodeURIComponent(RETURN)}&code_challenge=${"a".repeat(43)}&code_challenge_method=S256&scope=catalog:read&state=xyz`;

async function open(page: import("@playwright/test").Page, registered: string[]) {
  await page.route("**/api/v1/staff/oauth/authorize**", async (route) => {
    if (route.request().method() === "GET") {
      await route.fulfill({ json: { app: { client_id: "zpc_demo", label: "Demo Booking App", environment: "live", scopes: ["catalog:read"], redirect_uris: registered } } });
    } else {
      await route.fulfill({ json: { redirect_to: `${RETURN}?code=abc&state=xyz`, scopes: ["catalog:read"] } });
    }
  });
  await page.goto(`${APPS.staff}/authorize?${ASK}`);
  await page.getByLabel("Organization").fill(ORG);
  await page.getByLabel("Login").fill(LOGINS.admin);
  await page.getByLabel("Password", { exact: true }).fill(PASSWORD);
  await page.getByRole("button", { name: "Log In", exact: true }).click();
}

test("a manager sees what the app asks for and approves it", async ({ page }) => {
  test.setTimeout(150_000);
  await open(page, [RETURN]);
  await expect(page.getByRole("heading", { name: "A partner app asks for access" })).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText("Demo Booking App would like to:")).toBeVisible();
  await expect(page.getByText("Read your published services")).toBeVisible();
  await expect(page.getByText("you are sent back to app.example.org")).toBeVisible();
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await page.screenshot({ path: "test-results/oauth-consent-320.png" });
  await page.route(`${RETURN}**`, (route) => route.fulfill({ body: "ok", contentType: "text/html" }));
  await page.getByRole("button", { name: "Approve", exact: true }).click();
  await page.waitForURL(`${RETURN}?code=abc&state=xyz`);
  await page.unrouteAll({ behavior: "ignoreErrors" });
});

test("an app whose return address is not registered cannot be approved", async ({ page }) => {
  test.setTimeout(150_000);
  await open(page, ["https://other.example.org/callback"]);
  await expect(page.getByText(/no registered return address/)).toBeVisible({ timeout: 60_000 });
  await expect(page.getByRole("button", { name: "Approve", exact: true })).toBeDisabled();
  await page.unrouteAll({ behavior: "ignoreErrors" });
});
