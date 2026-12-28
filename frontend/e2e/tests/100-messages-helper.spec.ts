import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { API, apiToken, bearer, LOGINS, signIn } from "../helpers";

// Robot 100: the Messages helper (DEV-892). Reception asks for a suggested next step on a patient's
// message, sees what it is about, the step, the free time to offer and why, and "Use this draft"
// only fills the reply box: nothing is sent. The server's answer is given by the robot, as the
// helper is off without a permit; its rules are covered by tests/test_messages_assist.py.

const MOVE = {
  category: "booking", action: "offer_times", option: "A", urgent: false,
  draft: "Thank you for your message. We can offer you Wed 01 Sep at 09:00 instead.",
  reason: "The patient wants another time and a free time exists.",
  time: { slot: "robotslot", starts_at: "2027-09-01T09:00:00+00:00", local_start: "2027-09-01T10:00:00" },
  facts: { upcoming: 1, free_times: 2, open_bills: 0 },
};

async function openConversation(page: Page, subject: string) {
  await signIn(page, "staff", LOGINS.admin);
  await page.locator(".nav-item", { hasText: "Messages" }).first().click();
  await page.locator("div", { hasText: subject }).filter({ has: page.getByRole("button", { name: "Open" }) })
    .last().getByRole("button", { name: "Open" }).click();
}

async function newThread(request: Parameters<typeof apiToken>[0], subject: string) {
  const patient = bearer(await apiToken(request, LOGINS.patient));
  const made = await request.post(`${API}messages/threads`, { headers: patient, data: { subject, body: "Can I move my appointment to another day?" } });
  expect(made.status()).toBe(201);
}

test("reception sees a suggested next step and uses its draft without sending it (DEV-892)", async ({ page, request }) => {
  test.setTimeout(150_000);
  const subject = `Robot helper ${Date.now()}`;
  await newThread(request, subject);
  let sent = 0;
  await page.route("**/api/v1/messages/threads/*/assist", (r) => r.fulfill({ json: { suggestion: MOVE, decision: "HUMAN_REVIEW", note: "" } }));
  await page.route("**/api/v1/messages/threads/*/reply", (r) => { sent += 1; return r.continue(); });
  await openConversation(page, subject);
  await page.getByRole("button", { name: "Suggest next step" }).click();
  const card = page.getByRole("region", { name: "Suggested next step" });
  await expect(card).toBeVisible();
  await expect(card.getByText("About: a booking or a new time")).toBeVisible();
  await expect(card.getByText("Next step: offer the free time below")).toBeVisible();
  await expect(card.getByText("Free time to offer:", { exact: false })).toBeVisible();
  await expect(card.getByText("Why: The patient wants another time and a free time exists.")).toBeVisible();
  await expect(card.getByText("Seen: 1 upcoming appointments, 2 free times, 0 open bills.")).toBeVisible();
  const found = await new AxeBuilder({ page }).include("main").withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  await page.screenshot({ path: "test-results/messages-helper-wide.png" });
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  await card.scrollIntoViewIfNeeded();
  await page.screenshot({ path: "test-results/messages-helper-320.png" });
  await card.getByRole("button", { name: "Use this draft" }).click();
  await expect(page.getByLabel("Your reply")).toHaveValue(MOVE.draft);
  await expect(card).toHaveCount(0);
  expect(sent).toBe(0);                                                   // filling is not sending
});

test("an urgent message is shown as urgent, and no permit means a plain notice (DEV-892)", async ({ page, request }) => {
  test.setTimeout(150_000);
  const subject = `Robot urgent ${Date.now()}`;
  await newThread(request, subject);
  let answer: object = { suggestion: { ...MOVE, category: "urgent", action: "call_now", option: null, time: null, urgent: true,
    draft: "If this is an emergency, call emergency services now.", reason: "The message has words that may mean it is urgent." }, decision: "HUMAN_REVIEW", note: "" };
  await page.route("**/api/v1/messages/threads/*/assist", (r) => answer ? r.fulfill({ json: answer })
    : r.fulfill({ status: 403, json: { code: "POLICY_DENIED", title: "Forbidden" } }));
  await openConversation(page, subject);
  await page.getByRole("button", { name: "Suggest next step" }).click();
  await expect(page.getByRole("alert").filter({ hasText: "This message may be urgent" })).toBeVisible();
  await expect(page.getByText("Next step: call the patient now")).toBeVisible();
  await page.getByRole("region", { name: "Suggested next step" }).getByRole("button", { name: "Dismiss" }).click();
  answer = null as unknown as object;
  await page.getByRole("button", { name: "Suggest next step" }).click();
  await expect(page.getByRole("status").filter({ hasText: "the Messages helper is switched off for your clinic" })).toBeVisible();
});
