# 09: the synthetic journey is failing

**Alert:** "Synthetic journey failing at <step>" (page `synthetic-journey`, an incident on the platform console). Raised after two runs in a row fail, five minutes apart (DEV-469).

**What it means:** a pretend person could not get through the main journey over the real address. This can happen while request counts and the error budget look healthy, because requests that never arrive are not counted.

| Failed step | Look first at |
|---|---|
| `readiness` | Is `/readyz` reachable from outside? Check DNS, the certificate, the load balancer or CloudFront, and the keys check (DEV-433). |
| `capabilities`, `clinics` | Public routes: the proxy rules for `/api/`, the backend's logs for that minute, and the database. |
| `sign_in` | The synthetic test account (`ZOIKO_SYNTHETIC_LOGIN`): is it locked, or does its password need resetting? Check the sign-in rate limit and the two-step rules. |
| `me` | Token checks: the signing keys and the revocation store (DEV-454). |

**Steps:**

1. Acknowledge the page.
2. Open the incident on the console and take it.
3. Find the failing step in the table above.
4. When the journey passes again, the page resolves by itself. Close the incident with what was wrong.
5. If patients could not reach the service, assess the safety impact as for any outage.

**Never** use a real person's account for the synthetic journey. The test account holds no patient data.
