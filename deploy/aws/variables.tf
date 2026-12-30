variable "region" {
  description = "Where everything lives. London keeps UK patient data in the UK (DEV-403)."
  type        = string
  default     = "eu-west-2"
  validation {
    # DEV-418 (LEAD DECISION 30 Nov 2026): the first release is UK-only. Changing this needs a
    # new decision, a country pack for the new market and transfer approvals first.
    condition     = var.region == "eu-west-2"
    error_message = "Patient data stays in the UK: region must be eu-west-2 (London)."
  }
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

variable "image_tag" {
  description = "The tag the production image (backend/Dockerfile.production) is pushed under to the ECR repository this makes. A label for people: tasks start from image_digest."
  type        = string
}

variable "image_digest" {
  description = "The digest docker push printed for that image (sha256:...). Tasks start from this, so only the image the release gate checked and the attestation signed can run (GHE-18 B-02)."
  type        = string

  validation {
    condition     = can(regex("^sha256:[0-9a-f]{64}$", var.image_digest))
    error_message = "image_digest must be a full sha256 digest (sha256:, then 64 hexadecimal characters), not a tag."
  }
}

variable "domain" {
  description = "The domain the apps live under: patient., staff., doctor., platform., partners. and api. are made from it."
  type        = string
}

variable "route53_zone_id" {
  description = "The Route 53 hosted zone of `domain`: certificates are validated and every name is published there."
  type        = string
}

variable "mail_from_local" {
  description = "The part before @ of the sending address (no-reply@<domain>)."
  type        = string
  default     = "no-reply"
}

variable "db_instance_class" {
  description = "The RDS size. A starting point, to be measured."
  type        = string
  default     = "db.t4g.large"
}

variable "db_storage_gb" {
  description = "Starting storage; it grows by itself up to db_max_storage_gb."
  type        = number
  default     = 100
}

variable "db_max_storage_gb" {
  type    = number
  default = 1000
}

variable "web_count" {
  description = "How many copies of the web service run (at least 2, in two zones)."
  type        = number
  default     = 2
}

variable "alert_email" {
  description = "Where alarms go (PagerDuty pages people through the app; this is the backstop)."
  type        = string
}

variable "manual_secrets_ready" {
  description = "Set to true once a person has given the hand-filled secrets their values (field keys, pack signing key, PagerDuty, Stripe). The app will not start without them."
  type        = bool
  default     = false
}

variable "texts_on" {
  description = "Send real text messages through SNS. Off until SMS is set up for the account and the UK country pack switches messaging on (DEV-228)."
  type        = bool
  default     = false
}

variable "payments_on" {
  description = "Take card payments through Stripe (needs its two secrets)."
  type        = bool
  default     = false
}

variable "ai_drafting_on" {
  description = "Let Claude draft staff replies (DEV-399): still only under a signed permit, with personal details removed. Needs the anthropic-api-key secret."
  type        = bool
  default     = false
}

variable "sms_sender_id" {
  description = "The alphanumeric sender shown on UK texts (up to 11 letters or digits)."
  type        = string
  default     = "ZoikoAccess"
}

variable "log_retention_days" {
  description = "How long application logs are kept. Secrets are redacted before any line is written (DEV-186)."
  type        = number
  default     = 365
}
