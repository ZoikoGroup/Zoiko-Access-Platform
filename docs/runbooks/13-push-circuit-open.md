# 13: Push circuit open

**Signs:** an unassessed platform incident titled "Push service circuit breaker open" (DEV-780),
and Service levels shows the Push card "open". After 5 outages in a row (network errors, timeouts,
5xx or 429 answers) nothing is sent to the push service for 5 minutes.

A push is only a nudge: the same news is in the app and goes out by the other channels (email,
text). Nothing is lost, and no clinical information travels in a push.

## Check
1. Service levels, **Push** card: when the circuit opened and when it tries again.
2. Is the push service having an outage? Check its status page.
3. Our side: the push keys and endpoint settings. A device that answers "gone" or a 4xx is
   counted as an answer, not an outage: that is about the device, which is dropped.
4. If email is also open, it is probably our network: see [12](12-email-circuit-open.md) and
   [03](03-database-unavailable.md).

## Act
- Wait: the circuit tries again by itself.
- Only if clinical alerts rely on pushes **and** texts and email are also down, open an incident
  and set its severity. Otherwise record the outage in the incident and close it when clear.

## Done when
The circuit is closed and pushes are going out again.
