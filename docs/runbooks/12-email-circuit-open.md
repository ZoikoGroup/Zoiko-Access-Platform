# 12: Email circuit open

**Signs:** an unassessed platform incident titled "Email circuit breaker open" (DEV-779), and
Service levels shows the Email circuit "open". After 5 failures in a row nothing is sent to the
mail server for 5 minutes. Emails wait safely in the queue, including **sign-in links and password
resets**, so people may say they cannot get in.

## Check
1. Service levels, **Email** card: how many emails are waiting, how many times the circuit has
   opened, when it tries again.
2. Is the mail server (SendGrid) having an outage? Check its status page.
3. Our side: `SENDGRID_API_HOST` (must be one of its own hosts), the API key, the sender address.
4. Is the worker running? (`docker compose ps worker`.)
5. Held emails (template not approved) are a different thing: see [04](04-email-not-going-out.md).

## Act
- Wait: the circuit tries again by itself after 5 minutes and the queue then drains in order.
- If people cannot sign in meanwhile, tell support: a person who is already signed in is not
  affected. Do not resend one-time links by hand and do not switch the circuit off.
- If critical-result alerts depend on email (texts also go to doctors, see [05](05-texts-circuit-open.md)),
  or the outage lasts more than an hour, assess the incident and set its severity.

## Done when
The circuit is closed, the waiting count is falling, and the incident's timeline says what the
cause was.
