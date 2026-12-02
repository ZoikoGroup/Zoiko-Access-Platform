# Email through SES (DEV-400) and its delivery events (DEV-403), texts through SNS (DEV-400).
#
# SES starts in its "sandbox" (it only sends to verified addresses). Asking AWS for production
# access is a manual request in the console; see the guide.

resource "aws_sesv2_email_identity" "domain" {
  email_identity         = var.domain
  configuration_set_name = aws_sesv2_configuration_set.main.configuration_set_name
}

# DKIM: three CNAME records, so receivers can check our mail really came from us.
resource "aws_route53_record" "dkim" {
  count   = 3
  zone_id = var.route53_zone_id
  name    = "${aws_sesv2_email_identity.domain.dkim_signing_attributes[0].tokens[count.index]}._domainkey.${var.domain}"
  type    = "CNAME"
  ttl     = 600
  records = ["${aws_sesv2_email_identity.domain.dkim_signing_attributes[0].tokens[count.index]}.dkim.amazonses.com"]
}

# A custom MAIL FROM (mail.<domain>) so SPF lines up with our own domain.
resource "aws_sesv2_email_identity_mail_from_attributes" "domain" {
  email_identity         = aws_sesv2_email_identity.domain.email_identity
  mail_from_domain       = "mail.${var.domain}"
  behavior_on_mx_failure = "USE_DEFAULT_VALUE"
}

resource "aws_route53_record" "mail_from_mx" {
  zone_id = var.route53_zone_id
  name    = "mail.${var.domain}"
  type    = "MX"
  ttl     = 600
  records = ["10 feedback-smtp.${var.region}.amazonses.com"]
}

resource "aws_route53_record" "mail_from_spf" {
  zone_id = var.route53_zone_id
  name    = "mail.${var.domain}"
  type    = "TXT"
  ttl     = 600
  records = ["v=spf1 include:amazonses.com -all"]
}

# DMARC: start by quarantining mail that fails; tighten to reject once reports look clean.
resource "aws_route53_record" "dmarc" {
  zone_id = var.route53_zone_id
  name    = "_dmarc.${var.domain}"
  type    = "TXT"
  ttl     = 600
  records = ["v=DMARC1; p=quarantine; adkim=s; aspf=s"]
}

resource "aws_sesv2_configuration_set" "main" {
  configuration_set_name = local.name
  delivery_options {
    tls_policy = "REQUIRE"
  }
  reputation_options {
    reputation_metrics_enabled = true
  }
  suppression_options {
    suppressed_reasons = ["BOUNCE", "COMPLAINT"]
  }
}

# Delivery events go to ONE SNS topic, which posts them to the app; the app refuses any other
# topic and checks AWS's signature on each message (DEV-403).
resource "aws_sns_topic" "ses_events" {
  name              = "${local.name}-ses-events"
  kms_master_key_id = aws_kms_key.main.id
}

resource "aws_sns_topic_policy" "ses_events" {
  arn = aws_sns_topic.ses_events.arn
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "ses.amazonaws.com" }
      Action    = "sns:Publish"
      Resource  = aws_sns_topic.ses_events.arn
      Condition = { StringEquals = { "AWS:SourceAccount" = data.aws_caller_identity.me.account_id } }
    }]
  })
}

resource "aws_sesv2_configuration_set_event_destination" "sns" {
  configuration_set_name = aws_sesv2_configuration_set.main.configuration_set_name
  event_destination_name = "app"
  event_destination {
    enabled              = true
    matching_event_types = ["DELIVERY", "BOUNCE", "REJECT", "DELIVERY_DELAY"]
    sns_destination {
      topic_arn = aws_sns_topic.ses_events.arn
    }
  }
}

# The app confirms this subscription itself when SNS asks (DEV-403).
resource "aws_sns_topic_subscription" "ses_events_to_app" {
  topic_arn              = aws_sns_topic.ses_events.arn
  protocol               = "https"
  endpoint               = "https://${local.api_host}/api/v1/webhooks/ses/events"
  endpoint_auto_confirms = true
  depends_on             = [aws_ecs_service.web]
}

# Texts: transactional, from our sender name, with a monthly spending cap.
resource "aws_sns_sms_preferences" "main" {
  default_sms_type    = "Transactional"
  default_sender_id   = var.sms_sender_id
  monthly_spend_limit = 100 # US dollars; raise it with AWS when the volume needs it
}
