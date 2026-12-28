# Zoiko Access on Google Cloud, London region (DEV-195, DEV-196).
#
# VALIDATED, NOT APPLIED: `terraform validate` passes (Terraform 1.9, google ~> 6.0, random ~> 3.6),
# but no plan has been run against a real project. Run `terraform plan` with a Google Cloud account
# and have the plan reviewed. Nothing here is created until someone runs `terraform apply`.
#
# What it makes: a private network; Cloud SQL PostgreSQL 16 with no public address, daily backups,
# point-in-time recovery and high availability; Secret Manager secrets (generated where possible);
# an image registry; the web service on Cloud Run; a migration job; the background worker as a job
# run every minute by Cloud Scheduler; an uptime check with an e-mail alert.

terraform {
  required_version = ">= 1.9" # a variable check may read another variable (release_ref)
  required_providers {
    google = { source = "hashicorp/google", version = "~> 6.0" }
    random = { source = "hashicorp/random", version = "~> 3.6" }
  }
}

provider "google" {
  project = var.project_id
  region  = var.region
}

locals {
  # The migration job runs the readiness check first and stops there if the register does not
  # approve this release, this build and this cell (GHE-18 F-05, F-08, H-08, H-10; DEV-634).
  release_gate = join(" ", compact([
    "python manage.py release_gate --release '${var.release_ref}' --build \"$ZOIKO_BUILD\"",
    var.release_country == "" ? "" : "--country ${var.release_country}",
    var.first_run ? "--first-run" : "",
  ]))
  name   = "zoiko-${lower(var.cell_id)}"
  labels = { app = "zoiko-access", cell = lower(var.cell_id) }
  # Plain settings every container gets. Secrets are added separately, from Secret Manager.
  plain_env = {
    DJANGO_SETTINGS_MODULE = "config.settings.production"
    DJANGO_ALLOWED_HOSTS   = join(",", local.all_hosts)
    POSTGRES_DB            = "zoiko"
    POSTGRES_HOST          = google_sql_database_instance.main.private_ip_address
    POSTGRES_PORT          = "5432"
    POSTGRES_USER          = "zoiko_app"
    ZOIKO_CELL_ID          = var.cell_id
    ZOIKO_CELL_LOCATION    = var.cell_location
    ZOIKO_APPROVED_CELLS   = var.approved_cells
    ZOIKO_BUILD            = var.build
    ZOIKO_FIELD_KEY_ID     = "k1"
    # DEV-894: the field keys are stored wrapped by Cloud KMS and unwrapped by it, as this service's
    # own identity; the release check refuses to start without a key service.
    ZOIKO_KEY_SOURCE = "gcp_kms"
    # The load balancer appends "<client>, <its own address>" to X-Forwarded-For, so the client is two
    # entries from the right (DEV-412, DEV-894). Without this every visitor shares one rate limit.
    # Confirm on the first deployment (docs/DEPLOYMENT-GCP.md, step 12).
    ZOIKO_PROXY_HOPS  = "2"
    ZOIKO_GCP_KMS_KEY = google_kms_crypto_key.field_keys.id
    EMAIL_HOST        = var.email_host
    EMAIL_PORT        = tostring(var.email_port)
    EMAIL_HOST_USER   = var.email_user
    EMAIL_USE_TLS     = "1"
    EMAIL_FROM        = var.email_from
    MAIL_PROVIDER     = "sendgrid" # DEV-350
    # SendGrid signs its delivery receipts; this is its PUBLIC key, from the SendGrid account (DEV-354).
    SENDGRID_WEBHOOK_PUBLIC_KEY = var.sendgrid_webhook_public_key
    ATTACHMENT_SCANNER          = "clamav" # DEV-345, DEV-351: files open only after this scan
    CLAMAV_HOST                 = google_compute_instance.clamav.network_interface[0].network_ip
    CLAMAV_PORT                 = "3310"
    TEXT_PROVIDER               = var.twilio_account_sid == "" ? "" : "twilio"
    TWILIO_ACCOUNT_SID          = var.twilio_account_sid
    TWILIO_FROM                 = var.twilio_from
    TWILIO_STATUS_URL           = "https://api.${var.domain}/api/v1/webhooks/twilio/status"
    PATIENT_APP_URL             = "https://${local.app_hosts["patient"]}"
  }
  # Cloud Run will not start with a secret that has no value, so the secrets a person fills in by
  # hand are attached only once `manual_secrets_ready` is set to true. The field keys are among them
  # (DEV-894): a person generates and wraps them with Cloud KMS (docs/DEPLOYMENT-GCP.md, step 8), so
  # the plain key is never in this file, its variables or Terraform's state.
  secret_env = merge({
    DJANGO_SECRET_KEY   = google_secret_manager_secret.s["django-secret-key"].secret_id
    POSTGRES_PASSWORD   = google_secret_manager_secret.s["db-app-password"].secret_id
    ZOIKO_METRICS_TOKEN = google_secret_manager_secret.s["metrics-token"].secret_id
    }, var.manual_secrets_ready ? {
    ZOIKO_FIELD_KEYS    = google_secret_manager_secret.s["field-keys"].secret_id
    EMAIL_HOST_PASSWORD = google_secret_manager_secret.s["email-password"].secret_id
    SENDGRID_API_KEY    = google_secret_manager_secret.s["sendgrid-api-key"].secret_id
    TWILIO_AUTH_TOKEN   = google_secret_manager_secret.s["twilio-auth-token"].secret_id
  } : {})
}

# ------------------------------------------------------------------ APIs
resource "google_project_service" "apis" {
  for_each = toset([
    "run.googleapis.com", "sqladmin.googleapis.com", "secretmanager.googleapis.com",
    "artifactregistry.googleapis.com", "servicenetworking.googleapis.com",
    "cloudscheduler.googleapis.com", "monitoring.googleapis.com", "compute.googleapis.com",
    "cloudkms.googleapis.com",
  ])
  service            = each.value
  disable_on_destroy = false
}

# ------------------------------------------------------------------ network (private only)
resource "google_compute_network" "main" {
  name                    = local.name
  auto_create_subnetworks = false
  depends_on              = [google_project_service.apis]
}

resource "google_compute_subnetwork" "main" {
  name                     = local.name
  network                  = google_compute_network.main.id
  region                   = var.region
  ip_cidr_range            = "10.10.0.0/24"
  private_ip_google_access = true
}

resource "google_compute_global_address" "sql_range" {
  name          = "${local.name}-sql"
  purpose       = "VPC_PEERING"
  address_type  = "INTERNAL"
  prefix_length = 20
  network       = google_compute_network.main.id
}

resource "google_service_networking_connection" "private" {
  network                 = google_compute_network.main.id
  service                 = "servicenetworking.googleapis.com"
  reserved_peering_ranges = [google_compute_global_address.sql_range.name]
}

# ------------------------------------------------------------------ database
resource "google_sql_database_instance" "main" {
  name                = local.name
  database_version    = "POSTGRES_16"
  region              = var.region
  deletion_protection = true
  depends_on          = [google_service_networking_connection.private]

  settings {
    tier              = var.db_tier
    availability_type = "REGIONAL" # a standby in another zone of the same region
    disk_autoresize   = true
    user_labels       = local.labels

    ip_configuration {
      ipv4_enabled    = false # no public address at all
      private_network = google_compute_network.main.id
      ssl_mode        = "ENCRYPTED_ONLY"
    }

    backup_configuration {
      enabled                        = true
      start_time                     = "02:00"
      location                       = var.region # backups stay in the UK region
      point_in_time_recovery_enabled = true
      transaction_log_retention_days = 7
      backup_retention_settings {
        retained_backups = 30
        retention_unit   = "COUNT"
      }
    }

    maintenance_window {
      day  = 7
      hour = 3
    }
  }
}

resource "google_sql_database" "zoiko" {
  name     = "zoiko"
  instance = google_sql_database_instance.main.name
}

# The table OWNER, used only to run migrations. The application logs in as `zoiko_app`, created by
# deploy/create_db_roles.sql (see docs/DEPLOYMENT-GCP.md): never as the owner, because PostgreSQL
# skips row-level security for table owners (DEV-083).
resource "google_sql_user" "owner" {
  name     = "zoiko_owner"
  instance = google_sql_database_instance.main.name
  password = random_password.db["db-owner-password"].result
}

# ------------------------------------------------------------------ secrets
resource "random_password" "db" {
  for_each = toset(["db-owner-password", "db-app-password", "metrics-token"])
  length   = 40
  special  = false
}

resource "random_password" "django" {
  length  = 64
  special = false
}

resource "google_secret_manager_secret" "s" {
  for_each = toset([
    "django-secret-key", "field-keys", "db-owner-password", "db-app-password", "metrics-token",
    "email-password", "twilio-auth-token", "sendgrid-api-key",
  ])
  secret_id = "${local.name}-${each.value}"
  labels    = local.labels
  replication {
    user_managed {
      replicas { location = var.region } # secrets stay in the UK region too
    }
  }
  depends_on = [google_project_service.apis]
}

resource "google_secret_manager_secret_version" "generated" {
  for_each = {
    "django-secret-key" = random_password.django.result
    "db-owner-password" = random_password.db["db-owner-password"].result
    "db-app-password"   = random_password.db["db-app-password"].result
    "metrics-token"     = random_password.db["metrics-token"].result
  }
  secret      = google_secret_manager_secret.s[each.key].id
  secret_data = each.value
}
# `field-keys`, `email-password`, `sendgrid-api-key` and `twilio-auth-token` get their values from a
# person, never from this file: gcloud secrets versions add <name> --data-file=-

# ------------------------------------------------------------------ the key service (DEV-894)
# One key in London that wraps the field keys. Only the app's own identity may unwrap with it, and
# only unwrap; people wrap a new field key with it during set-up and key rotation (the guide). A new
# version every 90 days: older versions stay usable for unwrapping, so nothing has to be re-wrapped.
resource "google_kms_key_ring" "main" {
  name       = local.name
  location   = var.region
  depends_on = [google_project_service.apis]
}

resource "google_kms_crypto_key" "field_keys" {
  name            = "field-keys"
  key_ring        = google_kms_key_ring.main.id
  purpose         = "ENCRYPT_DECRYPT"
  rotation_period = "7776000s" # 90 days
  labels          = local.labels
  version_template {
    algorithm        = "GOOGLE_SYMMETRIC_ENCRYPTION"
    protection_level = var.kms_protection_level
  }
  lifecycle {
    prevent_destroy = true # destroying it would make every encrypted note unreadable
  }
}

resource "google_kms_crypto_key_iam_member" "app_unwraps" {
  crypto_key_id = google_kms_crypto_key.field_keys.id
  role          = "roles/cloudkms.cryptoKeyDecrypter"
  member        = "serviceAccount:${google_service_account.app.email}"
}

# ------------------------------------------------------------------ images and identity
resource "google_artifact_registry_repository" "images" {
  location      = var.region
  repository_id = "zoiko"
  format        = "DOCKER"
  labels        = local.labels
  depends_on    = [google_project_service.apis]
}

resource "google_service_account" "app" {
  account_id   = "${local.name}-app"
  display_name = "Zoiko Access application"
}

resource "google_secret_manager_secret_iam_member" "app_reads" {
  for_each  = google_secret_manager_secret.s
  secret_id = each.value.id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.app.email}"
}

resource "google_project_iam_member" "app_sql" {
  project = var.project_id
  role    = "roles/cloudsql.client"
  member  = "serviceAccount:${google_service_account.app.email}"
}

resource "google_service_account" "scheduler" {
  account_id   = "${local.name}-scheduler"
  display_name = "Starts the Zoiko worker job"
}

resource "google_project_iam_member" "scheduler_runs_jobs" {
  project = var.project_id
  role    = "roles/run.invoker"
  member  = "serviceAccount:${google_service_account.scheduler.email}"
}
