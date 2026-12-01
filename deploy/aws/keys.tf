# The master key (DEV-396). One customer-managed KMS key, rotated yearly by AWS, encrypts:
#   - the field keys: ZOIKO_FIELD_KEYS holds each field key ENCRYPTED by this key ("k1:<blob>");
#     the app unwraps them through KMS when it starts and never stores them in plain;
#   - the database, its backups and its performance data;
#   - Secrets Manager secrets and CloudWatch logs.
#
# The field key itself is NOT made here, so it never sits in the Terraform state. A person makes it
# once with `aws kms generate-data-key` and stores only the encrypted blob (docs/DEPLOYMENT-AWS.md).
# The sealed recovery copy and its two named holders (DEV-396) are a procedure, not Terraform.

resource "aws_kms_key" "main" {
  description             = "Zoiko Access ${var.cell_id}: field keys, database, secrets, logs"
  enable_key_rotation     = true
  deletion_window_in_days = 30
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "AccountAdministers"
        Effect    = "Allow"
        Principal = { AWS = "arn:aws:iam::${data.aws_caller_identity.me.account_id}:root" }
        Action    = "kms:*"
        Resource  = "*"
      },
      {
        Sid       = "LogsEncrypt"
        Effect    = "Allow"
        Principal = { Service = "logs.${var.region}.amazonaws.com" }
        Action    = ["kms:Encrypt*", "kms:Decrypt*", "kms:ReEncrypt*", "kms:GenerateDataKey*", "kms:Describe*"]
        Resource  = "*"
      },
    ]
  })
}

resource "aws_kms_alias" "main" {
  name          = "alias/${local.name}"
  target_key_id = aws_kms_key.main.key_id
}
