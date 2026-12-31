output "api_url" {
  value = "https://${local.api_host}"
}

output "app_urls" {
  value = { for k, h in local.app_hosts : k => "https://${h}" }
}

output "image_repository" {
  description = "Push the production image here, tagged with var.image_tag. Tasks start from var.image_digest."
  value       = aws_ecr_repository.app.repository_url
}

output "app_buckets" {
  description = "Upload each app's built files (dist/) to its bucket."
  value       = { for k, b in aws_s3_bucket.app : k => b.bucket }
}

output "app_distributions" {
  description = "Invalidate these after uploading a new build."
  value       = { for k, d in aws_cloudfront_distribution.app : k => d.id }
}

output "kms_key_arn" {
  description = "Wraps the field keys: aws kms generate-data-key --key-id <this> --key-spec AES_256."
  value       = aws_kms_key.main.arn
}

output "cluster" {
  value = aws_ecs_cluster.main.name
}

output "migrate_task" {
  value = aws_ecs_task_definition.migrate.family
}

output "private_subnets" {
  value = aws_subnet.private[*].id
}

output "app_security_group" {
  value = aws_security_group.app.id
}

output "database_host" {
  value = aws_db_instance.main.address
}

output "secrets_to_fill_by_hand" {
  value = [for k in local.manual_secrets : aws_secretsmanager_secret.s[k].name]
}
