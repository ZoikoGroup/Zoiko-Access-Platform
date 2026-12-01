# Secrets Manager, encrypted with our key. Two kinds:
#   generated  Terraform makes the value (it is then in the Terraform state: keep the state in an
#              encrypted, access-controlled bucket; see the guide);
#   by hand    a person puts the value in with `aws secretsmanager put-secret-value`. These are
#              attached to the containers only once `manual_secrets_ready` is true, because a task
#              does not start with a secret that has no value.

locals {
  generated_secrets = ["django-secret-key", "db-owner-password", "db-app-password", "metrics-token"]
  manual_secrets = [
    "field-keys",       # "k1:<KMS-encrypted 32-byte key, base64>" (DEV-396)
    "pack-signing-key", # base64 of 32 bytes, Ed25519 (DEV-210)
    "pagerduty-routing-key",
    "stripe-secret-key",
    "stripe-webhook-secret", # "whsec_..." (DEV-403)
    "anthropic-api-key",     # only if AI drafting is switched on under a permit (DEV-399)
  ]
}

resource "random_password" "generated" {
  for_each = toset(local.generated_secrets)
  length   = each.key == "django-secret-key" ? 64 : 40
  special  = false
}

resource "aws_secretsmanager_secret" "s" {
  for_each   = toset(concat(local.generated_secrets, local.manual_secrets))
  name       = "${local.name}/${each.key}"
  kms_key_id = aws_kms_key.main.arn
}

resource "aws_secretsmanager_secret_version" "generated" {
  for_each      = toset(local.generated_secrets)
  secret_id     = aws_secretsmanager_secret.s[each.key].id
  secret_string = random_password.generated[each.key].result
}

locals {
  # Environment variable -> secret, for every container.
  secret_env = merge({
    DJANGO_SECRET_KEY   = aws_secretsmanager_secret.s["django-secret-key"].arn
    POSTGRES_PASSWORD   = aws_secretsmanager_secret.s["db-app-password"].arn
    ZOIKO_METRICS_TOKEN = aws_secretsmanager_secret.s["metrics-token"].arn
    }, var.manual_secrets_ready ? merge({
      ZOIKO_FIELD_KEYS       = aws_secretsmanager_secret.s["field-keys"].arn
      ZOIKO_PACK_SIGNING_KEY = aws_secretsmanager_secret.s["pack-signing-key"].arn
      PAGERDUTY_ROUTING_KEY  = aws_secretsmanager_secret.s["pagerduty-routing-key"].arn
      }, var.ai_drafting_on ? {
      ANTHROPIC_API_KEY = aws_secretsmanager_secret.s["anthropic-api-key"].arn
      } : {}, var.payments_on ? {
      STRIPE_SECRET_KEY     = aws_secretsmanager_secret.s["stripe-secret-key"].arn
      STRIPE_WEBHOOK_SECRET = aws_secretsmanager_secret.s["stripe-webhook-secret"].arn
  } : {}) : {})
}
