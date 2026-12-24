# Running Zoiko Access on Google Cloud (London)

> **The chosen cloud (DEV-894, 23 December 2026).** Google Cloud in London (`europe-west2`), with
> **SendGrid** for email, **Twilio** for text messages and **Google Cloud KMS** for the master key.
> This replaces the AWS choice of 27 November (DEV-400, DEV-403); `deploy/aws/` and
> [DEPLOYMENT-AWS.md](DEPLOYMENT-AWS.md) are kept until someone decides to remove them.

**Status: validated, not applied.** The Terraform in `deploy/gcp/` passes `terraform validate`
(Terraform 1.9, google provider ~> 6.0) and the infrastructure policy check (`scripts/check_iac.py`),
but **no plan has been run against a real project and nothing has been applied**. Someone with a
Google Cloud account must run `terraform plan` and have it reviewed before anything is created.

## What gets created (all in `europe-west2`, London)

| Piece | What it is | Why |
|---|---|---|
| Network | A private VPC with one subnet and a private link to Cloud SQL | The database has no public address at all |
| Database | Cloud SQL PostgreSQL 16, high availability (a standby in another zone), encrypted connections only | Row-level security and the audit chains need PostgreSQL |
| Backups | Daily at 02:00 UTC, 30 kept, point-in-time recovery over 7 days, stored in the same region | Recovery without moving UK data abroad |
| Key service | Cloud KMS key ring and key `field-keys` (hardware-backed by default, a new version every 90 days, protected from deletion). Only the app's own identity may unwrap with it | The master key that protects clinical notes never sits anywhere in plain form (DEV-894) |
| Secrets | Secret Manager, replicated only in London. The Django key, both database passwords and the metrics token are generated. The wrapped field keys, SendGrid key, mail password and Twilio token are added by a person | No secret in a file, an image, Terraform variables or Terraform's state |
| Images | Artifact Registry `zoiko` | Where the production image is pushed |
| Web | Cloud Run service `zoiko-uk-01-web`: gunicorn, at least one copy always running, ready check on `/readyz` | The API for all five apps |
| Migrations | Cloud Run job `zoiko-uk-01-migrate`, run as the table owner, after the release gate | The app itself never logs in as the owner (DEV-083) |
| Worker | Cloud Run job `zoiko-uk-01-worker`, started every minute by Cloud Scheduler: one pass of `relay_outbox` (events, email, texts, reminders) and one of `deliver_webhooks` | Both commands are safe to run as several copies at once |
| Front ends | The five apps, each a static build in its own Cloud Storage bucket behind Cloud CDN, at `patient.`, `staff.`, `doctor.`, `platform.` and `partners.` your domain | The apps hold no data, so they can be cached |
| Load balancer | One global HTTPS load balancer with a Google-managed certificate for every host; `/api/*`, `/healthz` and `/readyz` go to the web service; http redirects to https | The apps call the API at a relative `/api/v1` |
| Virus scanner | A small ClamAV machine reachable only from the app (`scanner.tf`) | Uploaded files open only after a clean scan |
| Monitoring | Uptime check on `/readyz` every minute; e-mail alerts when it fails for 5 minutes, when the API answers more than 5 server errors a minute for 5 minutes, when 3 worker runs fail in 15 minutes, and when Cloud SQL logs a backup error | Someone hears when it is down or quietly failing |

## First deployment, in order

1. **Account and project.** Create the project and turn billing on (a person with authority). Create
   a Cloud Storage bucket in `europe-west2` for Terraform's state and add to `deploy/gcp/main.tf`'s
   `terraform` block: `backend "gcs" { bucket = "<state bucket>" prefix = "zoiko/uk-01" }`.
2. **Fill in the values.** Copy `deploy/gcp/terraform.tfvars.example` to `terraform.tfvars` and fill it
   in. Git ignores that file. No secrets go in it. Leave `manual_secrets_ready = false`.
3. **Check, then create.** In `deploy/gcp`: `terraform init`, `terraform validate`, `terraform plan`.
   Have the plan reviewed, then `terraform apply`. The web service and jobs will not start yet (no
   image, no field keys): that is expected.
4. **Build and push the image** from `backend/`:
   `docker build -f Dockerfile.production -t <image_repository>/backend:<build> .`, then `docker push`.
5. **Make the field key, wrapped by Cloud KMS.** The person doing this needs the role
   `roles/cloudkms.cryptoKeyEncrypter` on the key for this step only (remove it afterwards). The plain
   key exists only inside the pipe, never on disk or in Terraform:

   ```sh
   KEY=$(terraform output -raw field_key_kms_key)
   head -c 32 /dev/urandom \
     | gcloud kms encrypt --key "$KEY" --plaintext-file=- --ciphertext-file=- \
     | base64 -w0 | sed 's/^/k1:/' \
     | gcloud secrets versions add zoiko-uk-01-field-keys --data-file=-
   ```

   **Back the wrapped value up** with the database backups' owner: without the Cloud KMS key and this
   value, encrypted notes cannot be read.
6. **Fill the other by-hand secrets.** The SendGrid API key (`zoiko-uk-01-sendgrid-api-key`), the mail
   password (`zoiko-uk-01-email-password`, the SMTP fallback) and the Twilio auth token
   (`zoiko-uk-01-twilio-auth-token`): `gcloud secrets versions add <name> --data-file=-`. Then set
   `manual_secrets_ready = true`, `twilio_account_sid`, `twilio_from` and
   `sendgrid_webhook_public_key` in `terraform.tfvars`, and apply again.
7. **Create the application login.** The app connects as `zoiko_app`, which must not own the tables
   and must not bypass row-level security. Connect as `zoiko_owner` (password in Secret Manager) and
   run `deploy/create_db_roles.sql`, using the `db-app-password` secret as the app password. Check
   afterwards that `zoiko_app` has `rolbypassrls = false` and owns nothing. The app refuses to start
   otherwise (DEV-083).
8. **Migrate.** `gcloud run jobs execute zoiko-uk-01-migrate --region europe-west2 --wait`. The job
   runs the release gate first and stops if the register does not approve this release.
9. **Check the deployment settings.** Run `python manage.py check --deploy` in the image with the
   production values. It refuses development settings, placeholder secrets, a master key not held by
   a key service (`ZOIKO_KEY_SOURCE` must be `gcp_kms`, with `ZOIKO_GCP_KMS_KEY` naming the key),
   local mail servers and `DEV-` cell ids.
10. **Load the reference data.** `python manage.py load_traceability`. Draft the UK country pack and
    have it approved by a legal and a clinical reviewer (it switches nothing on until then).
11. **Build and upload the apps.** In each of `frontend/operations`, `patient`, `clinician`, `platform`
    and `partners`: `npm ci && npm run build`, then `gsutil -m rsync -r -d dist gs://<bucket>` using
    the `app_buckets` output (`operations` goes to `staff`, `clinician` to `doctor`).
12. **Point the domain and confirm.** Create an A record for each host in the `hosts` output, pointing
    at `public_ip`. The certificate turns active once the records resolve (up to an hour). Then:
    the uptime check is green; a test email and a test text arrive; and the rate limit sees real
    addresses: sign in wrongly six times from one network and confirm a second network can still
    sign in (if both are refused, `ZOIKO_PROXY_HOPS` is wrong for this load balancer).
13. **Rehearse a restore** before the first patient: restore the newest backup to a new instance
    (`gcloud sql backups restore` or a point-in-time clone), point a copy of the web service at it,
    and run `python manage.py` checks and `scripts/recovery_drill.py` against it. Record the time it
    took. Then delete the copy.

## Every later release

Build and push the image with a new `build` tag, run the migration job, and update `image` and `build`
in `terraform.tfvars` and apply (or deploy a new revision with `gcloud run deploy`).

**Rotating the field key:** wrap a new key as in step 5 with id `k2`, add a secret version holding
both entries (`k1:…,k2:…`), set `ZOIKO_FIELD_KEY_ID` to `k2` (in `main.tf`) and apply. Old notes stay
readable with `k1`; `python manage.py rotate_field_keys` moves them onto `k2`, after which `k1` can be retired. The Cloud KMS key's own
versions rotate by themselves every 90 days and need nothing.

## Not done yet: who does what

| What | Who | Why it is not code |
|---|---|---|
| A Google Cloud project, billing and an owner | Lead / finance | Needs an account and a person with authority |
| Run the plan, have it reviewed, apply | Operations | Needs the account; a second person reviews |
| SendGrid account: verify the sending domain, create the API key, turn on signed event webhooks | Operations | Accounts and DNS |
| Twilio account: a UK sender number, the auth token, the status callback address | Operations | Accounts and a number |
| A domain and its DNS records | Operations | Ownership of the domain |
| The restore rehearsal on the real database, timed (step 13) | Operations | Needs the real database |
| On-call: who gets the alert e-mails, and PagerDuty if wanted | Lead | People |
| Security review of the plan; a penetration test | Security / an outside firm | Independent people |
| Cloud Armor (web firewall), budgets and cost alerts | Operations | Choices about limits and money |
| Log retention: how long Cloud Logging keeps logs | Lead / privacy | A retention decision (logs hold no personal data, DEV-186) |
| Signed images and a deploy pipeline with Workload Identity (no stored keys) | Operations | Needs the project; the drift check is ready (`GCP_DRIFT_PROVIDER`, `GCP_DRIFT_SA`) |
| A second region or failover | Lead | One region by design for UK data (DEV-418) |
