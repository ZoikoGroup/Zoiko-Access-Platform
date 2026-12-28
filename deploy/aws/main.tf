# Zoiko Access on AWS, London (eu-west-2) (DEV-400, DEV-403, DEV-411).
#
# VALIDATED, NOT APPLIED: `terraform validate` passes (Terraform 1.9, aws ~> 5.0, random ~> 3.6),
# but no plan has been run against a real account. Run `terraform plan` with an AWS account, have
# the plan reviewed by a second engineer, and only then `terraform apply`. See docs/DEPLOYMENT-AWS.md.
#
# What it makes:
#   network.tf     a VPC over two zones: public subnets (load balancer, NAT), private (app, database)
#   database.tf    RDS PostgreSQL 16, Multi-AZ, encrypted with our key, no public address, 30 days
#                  of backups with point-in-time recovery, TLS required, deletion protection
#   keys.tf        the KMS master key (field encryption, database, secrets, logs)
#   secrets.tf     Secrets Manager: generated where possible, filled in by a person otherwise
#   app.tf         ECR, the ECS Fargate cluster: web, worker, webhook sender, the ClamAV scanner,
#                  and a migration task definition run once per release
#   edge.tf        the HTTPS load balancer with AWS WAF, the certificate and DNS for api.<domain>
#   frontend.tf    the five web apps: private S3 buckets behind CloudFront
#   messaging.tf   SES (domain, DKIM, configuration set, delivery events to SNS) and SMS settings
#   monitoring.tf  alarms to an e-mail topic, and a health check on /readyz
#
# Every resource stays in eu-west-2 except the CloudFront certificate, which AWS requires in
# us-east-1 (it holds no data).

terraform {
  required_version = ">= 1.9" # a variable check may read another variable (release_ref)
  required_providers {
    aws    = { source = "hashicorp/aws", version = "~> 5.0" }
    random = { source = "hashicorp/random", version = "~> 3.6" }
  }
}

provider "aws" {
  region = var.region
  default_tags {
    tags = local.tags
  }
}

# CloudFront only accepts certificates from us-east-1.
provider "aws" {
  alias  = "us_east_1"
  region = "us-east-1"
  default_tags {
    tags = local.tags
  }
}

data "aws_caller_identity" "me" {}
data "aws_availability_zones" "here" {
  state = "available"
}

locals {
  name = "zoiko-${lower(var.cell_id)}"
  tags = { app = "zoiko-access", cell = lower(var.cell_id) }

  app_hosts = {
    patient  = "patient.${var.domain}"
    staff    = "staff.${var.domain}"
    doctor   = "doctor.${var.domain}"
    platform = "platform.${var.domain}"
    partners = "partners.${var.domain}"
  }
  api_host  = "api.${var.domain}"
  all_hosts = concat([local.api_host], values(local.app_hosts))

  # Plain settings every container gets. Secrets come from Secrets Manager (secrets.tf).
  plain_env = {
    DJANGO_SETTINGS_MODULE = "config.settings.production"
    DJANGO_ALLOWED_HOSTS   = join(",", concat(local.all_hosts, ["origin.${var.domain}"]))
    ZOIKO_PROXY_HOPS       = "2" # CloudFront, then the load balancer (DEV-412)
    POSTGRES_DB            = "zoiko"
    POSTGRES_HOST          = aws_db_instance.main.address
    POSTGRES_PORT          = "5432"
    POSTGRES_USER          = "zoiko_app"
    ZOIKO_CELL_ID          = var.cell_id
    ZOIKO_CELL_LOCATION    = var.cell_location
    ZOIKO_APPROVED_CELLS   = var.approved_cells
    ZOIKO_BUILD            = var.build
    ZOIKO_FIELD_KEY_ID     = "k1"
    ZOIKO_KEY_SOURCE       = "aws_kms" # DEV-396: the field keys are unwrapped by KMS
    AWS_REGION             = var.region
    # Email through SES (DEV-400), delivery events from SES through SNS (DEV-403).
    MAIL_PROVIDER         = "ses"
    EMAIL_HOST            = "email-smtp.${var.region}.amazonaws.com" # not used by SES' API; the release check reads it
    EMAIL_PORT            = "587"
    EMAIL_USE_TLS         = "1"
    EMAIL_FROM            = "Zoiko Access <${var.mail_from_local}@${var.domain}>"
    SES_CONFIGURATION_SET = aws_sesv2_configuration_set.main.configuration_set_name
    SES_EVENTS_TOPIC_ARN  = aws_sns_topic.ses_events.arn
    # Texts through SNS (DEV-400), only once a person switches them on.
    TEXT_PROVIDER = var.texts_on ? "sns" : ""
    # Virus scanning (DEV-345, DEV-351): the ClamAV service, found through private DNS.
    ATTACHMENT_SCANNER = "clamav"
    CLAMAV_HOST        = "clamav.${aws_service_discovery_private_dns_namespace.main.name}"
    CLAMAV_PORT        = "3310"
    # Payments (DEV-400): Stripe, only once its secrets are filled in.
    BILLING_PAYMENT_PROVIDER = var.manual_secrets_ready && var.payments_on ? "stripe" : ""
    AI_PROVIDER              = var.manual_secrets_ready && var.ai_drafting_on ? "anthropic" : ""
    PAGER_PROVIDER           = "pagerduty"
    PATIENT_APP_URL          = "https://${local.app_hosts["patient"]}"
    STAFF_APP_URL            = "https://${local.app_hosts["staff"]}"
    CLINICIAN_APP_URL        = "https://${local.app_hosts["doctor"]}"
    PLATFORM_APP_URL         = "https://${local.app_hosts["platform"]}"
    PARTNER_APP_URL          = "https://${local.app_hosts["partners"]}"
  }
}
