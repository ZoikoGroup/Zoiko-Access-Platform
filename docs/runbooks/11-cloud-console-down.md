# 11. The cloud console is down, or nobody can reach it

**Sign:** the cloud provider's console will not load or will not let you in, the platform console
may still work, and you need to act on the service (GHE-18 G-05, DEV-700).

Written for: the on-call person at Zoiko. Read this from the **offline copy** (see below), not from
the repository, because the repository's host may be down too.

## Keep an offline copy ready

1. From a checkout, run `python scripts/export_runbooks.py --contacts <your-contacts-file>`. It
   writes one plain-text file, `zoiko-runbooks-offline.txt`, holding every runbook and your
   contacts file, with the date and the commit it was made from.
2. Keep that file on each on-call person's own laptop and printed in the on-call folder. Make a
   new one after any runbook changes and at least once a month.
3. Record that you hold it: add yourself (by role or initials, no phone or e-mail) to
   `deploy/runbook_copies.json` with the **runbook fingerprint** printed at the top of the copy and
   today's date. The release gate fails when fewer than two people hold a copy made from the
   current runbooks, when a runbook has changed since a holder's copy was made, or when a
   confirmation is over 90 days old. Changing any runbook makes every held copy stale: send the
   new one round.
4. The **contacts file** is yours and lives outside the repository: it names the people who can
   sign in to the cloud account, the provider's support line and the account number, the
   registrar and DNS owner, and the data-protection and clinical-safety leads. No patient data
   goes in it. Never commit it.

## When the console is down

1. **Patient safety first.** Say so at once to the clinical-safety lead from the contacts file, and
   open an incident in the platform console if it works (Incidents), or write it down by hand with
   the time if it does not. Clinics reach patients another way meanwhile (the "contact another
   way" task and letter).
2. Check the provider's own status page from a phone, not from the affected network.
3. Use the command line and the deploy credentials register (`deploy/deploy_credentials.json`
   names who may deploy and when each credential ends), not the console. Do not create new
   credentials to get around a missing one: ask the person named in the register.
4. Do not switch a safety control off to get a service up (see the rules in the README).
5. When the console is back, write what you did into the incident and fix this runbook if a step
   was wrong.
