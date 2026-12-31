# Launch readiness: what the team must fill in

For the people launching Zoiko Access. Run this from the repository root and it lists every gap:

```
python scripts/launch_readiness.py --region uk --contacts /path/outside/the/repo/oncall.txt
```

It changes nothing and prints no secret. It exits 1 until all six items are ready. The release gate
(`scripts/release_gate.py`) reads the same files, so what turns green here turns green there.

Nothing below is filled in by the repository on purpose. A number or a name made up to make a check
pass would defeat the check. Only your team knows the real ones.

| # | Item | Who owns it | File |
|---|---|---|---|
| 1 | Launch estimate approved | Whoever approves capacity (a named person) | `deploy/launch_estimate.json` |
| 2 | Two current offline runbook copies | Two on-call people | `deploy/runbook_copies.json` |
| 3 | Deploy credentials in date | The person who holds each deploy credential | `deploy/deploy_credentials.json` |
| 4 | Infrastructure policy | Whoever edits the `.tf` files | `deploy/aws`, `deploy/gcp` |
| 5 | Release signing public key | The releaser | environment variable |
| 6 | On-call contacts | The on-call lead | a file outside the repository |

Item 4 already passes. Fix anything it names, then re-run.

## 1. Launch estimate

Edit `deploy/launch_estimate.json`:

- `approved_by`: the name of the person who approved this estimate, and `approved_on`: the day
  (`YYYY-MM-DD`). Both are required.
- `peak_requests_per_second`: the busiest rate you really expect at launch. The file ships with 10 as a
  placeholder.
- `burst_factor`: how many times that rate the burst test sends (ships with 5).
- `min_essential_success`: the share of essential calls that must still work under the burst (ships
  with 0.99).
- `essential` and `degradable`: the calls that must keep working, and the ones that may only refuse
  with 429 or 503.

Then run the burst test against a staging copy with synthetic data, never production:

```
python scripts/burst_check.py --base-url https://staging.example --seconds 30 --out burst.json
python scripts/release_gate.py --sbom sbom/ --burst-report burst.json --require-burst-test
```

A burst report more than 30 days old holds the release, so re-run it before each launch window.

## 2. Offline runbook copies

Two people must each hold a current offline copy, so a cloud console outage cannot lock the team out
of the runbooks.

1. Make a copy, with the on-call contacts included:
   `python scripts/export_runbooks.py --contacts /path/outside/the/repo/oncall.txt --out zoiko-runbooks-offline.txt`
2. Its first lines show a **runbook fingerprint**. Give the copy to the holder (print it, or keep it on
   their own machine).
3. Record the holder in `deploy/runbook_copies.json`:
   ```json
   { "holders": [
     { "holder": "oncall-lead", "confirmed_on": "2027-01-04", "fingerprint": "<the fingerprint from step 2>" },
     { "holder": "oncall-backup", "confirmed_on": "2027-01-04", "fingerprint": "<the same fingerprint>" }
   ] }
   ```
   Name each holder by role or initials. Never a phone number or an email.

A copy goes stale when any runbook changes (make a new one), and a confirmation older than 90 days
fails (it warns from 75).

## 3. Deploy credentials

List every credential the pipeline deploys with in `deploy/deploy_credentials.json`. Never put the
secret itself in the file.

```json
{ "credentials": [
  { "name": "deploy-uk", "owner": "release-lead", "expires_on": "2027-06-30",
    "scope": "regional", "region": "uk" }
] }
```

A global credential may deploy into a region only with a grant of at most 30 days:
`"scope": "global", "delegation": { "region": "uk", "granted_by": "...", "granted_on": "...", "expires_on": "..." }`.
An expired credential fails the gate, and one that runs out within 14 days warns.

## 5. Release signing key

Set `ZOIKO_RELEASE_PUBLIC_KEY` to the **public** half of the release key (base64, 32 bytes). The
private half stays with the releaser. Never commit it or paste it into a chat or a ticket.

## 6. On-call contacts

Write the contacts in a file kept **outside** the repository and pass it with `--contacts`. It must
exist and not be empty.

## When all six are ready

Switch the release job on for each check, so a missing item holds a release instead of passing quietly:

```
python scripts/release_gate.py ... --require-burst-test --require-offline-copies --require-credentials --region uk
```

Then record the date and who confirmed it in the register of decisions (`docs/decisions/REGISTER.md`).
