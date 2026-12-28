variable "project_id" {
  description = "The Google Cloud project to deploy into."
  type        = string
}

variable "region" {
  description = "Where everything lives. London keeps UK patient data in the UK (DEV-195)."
  type        = string
  default     = "europe-west2"
}

variable "cell_id" {
  description = "The cell's id, recorded on every audit row. Must not start with DEV- or TEST-."
  type        = string
  default     = "UK-01"
}

variable "cell_location" {
  description = "The country this cell runs in (an ISO code). Must be the place approved for the cell (GHE-18 A-02)."
  type        = string
  default     = "GB"
}

variable "approved_cells" {
  description = "The places the business approved for cells, as CELL=CC pairs separated by commas (GHE-18 A-02). A cell not listed here, or listed for another country, does not start."
  type        = string
  default     = "UK-01=GB"
}

variable "build" {
  description = "The release id or commit this image was built from (ZOIKO_BUILD)."
  type        = string
}

variable "release_ref" {
  description = "The release in the readiness register this deploy is for. The migration task refuses to run unless the register approves it for this build and cell (DEV-634)."
  type        = string
  default     = ""
  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{2,62}$", var.release_ref)) || var.first_run
    error_message = "release_ref must name a release in the readiness register (lower case letters, digits and hyphens), unless this is the first run."
  }
}

variable "release_country" {
  description = "A two-letter country code, to require the country's authorisation (G4) too. Empty for the production release alone (G3)."
  type        = string
  default     = ""
  validation {
    condition     = var.release_country == "" || can(regex("^[A-Z]{2}$", var.release_country))
    error_message = "release_country is empty or two capital letters."
  }
}

variable "first_run" {
  description = "True only for the very first migration of an empty database, which has no register to read. The gate itself refuses it once the register exists."
  type        = bool
  default     = false
}

variable "image" {
  description = "The production image, built from backend/Dockerfile.production and pushed to the registry."
  type        = string
}

variable "domain" {
  description = "The domain the apps live under: patient., staff., doctor., platform., partners. and api. are made from it."
  type        = string
}

variable "db_tier" {
  description = "The Cloud SQL machine size. A starting point, to be measured."
  type        = string
  default     = "db-custom-2-7680"
}

variable "web_max_instances" {
  description = "The most copies of the web service Cloud Run may start."
  type        = number
  default     = 4
}

variable "alert_email" {
  description = "Where the not-ready alert goes."
  type        = string
}

variable "email_host" {
  description = "The SMTP server, kept as a fallback; mail goes through SendGrid's web API (DEV-350)."
  type        = string
}

variable "email_port" {
  type    = number
  default = 587
}

variable "email_user" {
  type = string
}

variable "email_from" {
  type = string
}

variable "manual_secrets_ready" {
  description = "Set to true once the e-mail and Twilio secrets have been given values by a person."
  type        = bool
  default     = false
}

variable "twilio_account_sid" {
  description = "Twilio account SID (not secret). Empty means no texts are sent."
  type        = string
  default     = ""
}

variable "twilio_from" {
  description = "The sending number (+44...) or messaging service (MG...)."
  type        = string
  default     = ""
}

variable "scanner_machine_type" {
  description = "The VM size for the ClamAV virus scanner (DEV-351); it needs about 2 GB of memory."
  type        = string
  default     = "e2-medium"
}

variable "sendgrid_webhook_public_key" {
  description = "SendGrid's Event Webhook verification key (public, base64), from the SendGrid account (DEV-354). Empty: receipts are refused."
  type        = string
  default     = ""
}

variable "kms_protection_level" {
  description = "SOFTWARE, or HSM to keep the key that wraps the field keys in a hardware module (DEV-894)."
  type        = string
  default     = "HSM"
  validation {
    condition     = contains(["SOFTWARE", "HSM"], var.kms_protection_level)
    error_message = "kms_protection_level must be SOFTWARE or HSM."
  }
}
