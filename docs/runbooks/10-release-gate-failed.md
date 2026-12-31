# 10: The release gate or the infrastructure policy failed

**Signs:** the `infrastructure`, `image` or `release-gate` job in CI is red, or `scripts/release_gate.py`
prints `problem:` lines when you run it before a release.

## Check
1. **`open to the whole internet`, `every protocol`, `other than HTTPS`**: a Terraform rule is wider
   than the policy allows (`python scripts/check_iac.py` names the file and line). Narrow it. Only if
   it truly must stay, write `# approved: <the reason, at least 20 letters>` on the line or above it,
   and have a second person read the reason in the review.
2. **`no software bill of materials`**: the `security` job did not make one for that part. Read its log.
3. **`not named by its digest`**: you gave a tag. Use the digest from `docker push` or from ECR
   (`repository@sha256:...`).
4. **`not from our registry`**: the image came from somewhere else. Do not release it.
5. **`expired on ...`**: a deploy credential in `deploy/deploy_credentials.json` ran out. Renew it
   with its owner, then change the date. A warning (14 days before) is the time to do it.
   **`no delegated, time-limited grant for <region>`, `delegation ... ended`, `no more than 30 days`**
   (when releasing with `--region`): a credential marked `global` may deploy into one region only
   under a grant naming that region, who granted it, and a start and end day at most 30 days apart.
   Ask the person who can grant it to write a new one in `deploy/deploy_credentials.json`; do not
   widen the dates past 30 days. A credential made for one region says `"scope": "regional"` and its
   `"region"`.
6. **Image scan failed**: a critical flaw with a fix. Update the package or base image. A flaw that
   cannot be fixed yet needs a signed entry in `backend/security/vulnerability_exceptions.json`.
7. **`refused: not approved; blocked by ...` (the migration task stopped)**: the readiness register
   does not approve this release, build and cell. The blockers are named (for example
   `g3.cto_signoff:missing`). Get the missing signature or fix the failing check in the platform
   console; do not change the release name to one that is approved for something else.
8. **`different build`, `different cell`, `no such release`**: `release_ref`, `build` or `cell_id` in
   the Terraform variables is not the one in the register. Correct the variable. A release never
   changes, so make a new release in the register for a new build.
9. **`not the first run`**: `first_run = true` was left on. Turn it off.

## Act
Fix the cause and run the job again. Never turn a check off or delete the line it names.

## Done when
`python scripts/check_iac.py` and `python scripts/release_gate.py ...` both print `0 problem(s)`.
