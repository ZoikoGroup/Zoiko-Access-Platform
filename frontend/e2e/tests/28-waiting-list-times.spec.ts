import { expect, test } from "@playwright/test";
import { LOGINS, SERVICE, signIn } from "../helpers";

// Robot 28: a clinic administrator gives one service its own time to use an offered slot, sees it
// marked as the service's own rule, and puts it back to follow the clinic.
test("an administrator sets a service's own time to use an offered slot", async ({ page }) => {
  await signIn(page, "staff", LOGINS.admin);
  await page.locator(".nav-item", { hasText: "Waiting list" }).click();
  const card = page.locator(".card", { hasText: "Time to use an offered slot, by service" });
  await expect(card).toBeVisible();
  const row = card.locator(".appt", { has: page.getByLabel(`Hours to use an offered ${SERVICE} time`) });
  const hours = row.getByLabel(`Hours to use an offered ${SERVICE} time`);
  // if an earlier run left an own rule, start from the clinic's rule
  if (await row.getByText("own rule", { exact: true }).isVisible()) {
    await row.getByRole("button", { name: "Follow the clinic" }).click();
    await expect(row.getByText("follows the clinic", { exact: true })).toBeVisible();
  }
  await hours.fill("7");
  await row.getByRole("button", { name: "Save" }).click();
  await expect(row.getByText("own rule", { exact: true })).toBeVisible();
  await expect(row.getByText("A person has 7 hours to use an offered time.")).toBeVisible();
  await row.getByRole("button", { name: "Follow the clinic" }).click();
  await expect(row.getByText("follows the clinic", { exact: true })).toBeVisible();
});
