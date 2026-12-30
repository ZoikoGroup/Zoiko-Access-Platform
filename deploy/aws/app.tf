# The application on ECS Fargate, in the private subnets.
#   web       gunicorn behind the load balancer (at least two copies, in two zones)
#   worker    relays the event outbox: events, emails, texts, scheduled jobs (relay_outbox)
#   webhooks  sends partner webhooks (deliver_webhooks)
#   clamav    the virus scanner, reached by private DNS as clamav.<namespace>:3310
#   migrate   a task DEFINITION only: run once per release (`aws ecs run-task`), then db_grants
#
# AWS credentials: none are stored. Each task's ROLE gives it short-lived credentials through the
# container credentials endpoint, which foundation/aws.py reads (DEV-411).

resource "aws_ecr_repository" "app" {
  name                 = local.name
  image_tag_mutability = "IMMUTABLE" # a release tag always means the same image
  image_scanning_configuration {
    scan_on_push = true
  }
  encryption_configuration {
    encryption_type = "KMS"
    kms_key         = aws_kms_key.main.arn
  }
}

resource "aws_ecs_cluster" "main" {
  name = local.name
  setting {
    name  = "containerInsights"
    value = "enabled"
  }
}

resource "aws_cloudwatch_log_group" "app" {
  name              = "/zoiko/${local.name}/app"
  retention_in_days = var.log_retention_days
  kms_key_id        = aws_kms_key.main.arn
}

resource "aws_service_discovery_private_dns_namespace" "main" {
  name = "${local.name}.internal"
  vpc  = aws_vpc.main.id
}

# ------------------------------------------------------------------ roles
data "aws_iam_policy_document" "ecs_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ecs-tasks.amazonaws.com"]
    }
  }
}

# Used by ECS itself to start a task: pull the image, read the secrets, write logs.
resource "aws_iam_role" "execution" {
  name               = "${local.name}-execution"
  assume_role_policy = data.aws_iam_policy_document.ecs_assume.json
}

resource "aws_iam_role_policy_attachment" "execution_base" {
  role       = aws_iam_role.execution.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
}

resource "aws_iam_role_policy" "execution_secrets" {
  role = aws_iam_role.execution.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["secretsmanager:GetSecretValue"], Resource = [for s in aws_secretsmanager_secret.s : s.arn] },
      { Effect = "Allow", Action = ["kms:Decrypt"], Resource = [aws_kms_key.main.arn] },
    ]
  })
}

# What the running app may do: unwrap its field keys, send email from our domain and texts.
resource "aws_iam_role" "task" {
  name               = "${local.name}-task"
  assume_role_policy = data.aws_iam_policy_document.ecs_assume.json
}

resource "aws_iam_role_policy" "task" {
  role = aws_iam_role.task.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["kms:Decrypt"], Resource = [aws_kms_key.main.arn] },
      {
        Effect   = "Allow"
        Action   = ["ses:SendEmail"]
        Resource = [aws_sesv2_email_identity.domain.arn, aws_sesv2_configuration_set.main.arn]
      },
      # SMS to a phone number has no resource to name; SNS publishes only, never subscribes.
      { Effect = "Allow", Action = ["sns:Publish"], Resource = ["*"] },
    ]
  })
}

# ------------------------------------------------------------------ task definitions
locals {
  # Started by DIGEST, never by tag (GHE-18 B-02, DEV-772): a tag can be pushed again by someone else,
  # a digest names exactly the image the release gate checked and the attestation signed.
  image = "${aws_ecr_repository.app.repository_url}@${var.image_digest}"

  # The migration task runs the readiness check first and stops there if the register does not
  # approve this release, this build and this cell (GHE-18 F-05, F-08, H-08, H-10; DEV-634).
  release_gate = join(" ", compact([
    "python manage.py release_gate --release '${var.release_ref}' --build \"$ZOIKO_BUILD\"",
    var.release_country == "" ? "" : "--country ${var.release_country}",
    var.first_run ? "--first-run" : "",
  ]))

  env_list    = [for k, v in local.plain_env : { name = k, value = v }]
  secret_list = [for k, v in local.secret_env : { name = k, valueFrom = v }]

  log_config = {
    logDriver = "awslogs"
    options = {
      awslogs-group         = aws_cloudwatch_log_group.app.name
      awslogs-region        = var.region
      awslogs-stream-prefix = "app"
    }
  }

  # Per task: the web task listens and is health-checked; the others run a command.
  task_extra = {
    web = {
      portMappings = [{ containerPort = 8000, protocol = "tcp" }]
      healthCheck = {
        command     = ["CMD-SHELL", "python -c \"import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=3)\""]
        interval    = 30
        timeout     = 5
        retries     = 3
        startPeriod = 60
      }
    }
    worker   = { command = ["python", "manage.py", "relay_outbox"] }
    webhooks = { command = ["python", "manage.py", "deliver_webhooks"] }
  }

  # name -> (cpu, memory)
  app_tasks = {
    web      = { cpu = 1024, memory = 2048 }
    worker   = { cpu = 512, memory = 1024 }
    webhooks = { cpu = 256, memory = 512 }
  }
}

resource "aws_ecs_task_definition" "app" {
  for_each                 = local.app_tasks
  family                   = "${local.name}-${each.key}"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = each.value.cpu
  memory                   = each.value.memory
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.task.arn
  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = "X86_64"
  }
  container_definitions = jsonencode([merge({
    name                   = each.key
    image                  = local.image
    essential              = true
    readonlyRootFilesystem = false
    environment            = concat(local.env_list, [{ name = "PORT", value = "8000" }])
    secrets                = local.secret_list
    logConfiguration       = local.log_config
  }, local.task_extra[each.key])])
}

# Migrations run as the table OWNER (DB password from the owner secret), once per release, before
# the new web tasks take traffic. Then `manage.py db_grants --apply` gives zoiko_app its rights.
resource "aws_ecs_task_definition" "migrate" {
  family                   = "${local.name}-migrate"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = 512
  memory                   = 1024
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.task.arn
  container_definitions = jsonencode([{
    name        = "migrate"
    image       = local.image
    essential   = true
    command     = ["sh", "-c", "${local.release_gate} && python manage.py migrate --noinput && python manage.py db_grants --apply && python manage.py pack_check"]
    environment = [for k, v in merge(local.plain_env, { POSTGRES_USER = "zoiko_owner" }) : { name = k, value = v }]
    secrets = [for k, v in merge(local.secret_env, {
      POSTGRES_PASSWORD = aws_secretsmanager_secret.s["db-owner-password"].arn
    }) : { name = k, valueFrom = v }]
    logConfiguration = local.log_config
  }])
}

resource "aws_ecs_task_definition" "clamav" {
  family                   = "${local.name}-clamav"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = 1024
  memory                   = 3072 # ClamAV holds its definitions in memory (about 2 GB)
  execution_role_arn       = aws_iam_role.execution.arn
  container_definitions = jsonencode([{
    name             = "clamav"
    image            = "clamav/clamav:stable"
    essential        = true
    portMappings     = [{ containerPort = 3310, protocol = "tcp" }]
    logConfiguration = merge(local.log_config, { options = merge(local.log_config.options, { awslogs-stream-prefix = "clamav" }) })
  }])
}

# ------------------------------------------------------------------ services
resource "aws_ecs_service" "web" {
  name                              = "${local.name}-web"
  cluster                           = aws_ecs_cluster.main.id
  task_definition                   = aws_ecs_task_definition.app["web"].arn
  desired_count                     = var.web_count
  launch_type                       = "FARGATE"
  health_check_grace_period_seconds = 90
  enable_execute_command            = false
  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }
  network_configuration {
    subnets          = aws_subnet.private[*].id
    security_groups  = [aws_security_group.app.id]
    assign_public_ip = false
  }
  load_balancer {
    target_group_arn = aws_lb_target_group.web.arn
    container_name   = "web"
    container_port   = 8000
  }
  depends_on = [aws_lb_listener.https]
}

resource "aws_ecs_service" "background" {
  for_each        = toset(["worker", "webhooks"])
  name            = "${local.name}-${each.key}"
  cluster         = aws_ecs_cluster.main.id
  task_definition = aws_ecs_task_definition.app[each.key].arn
  desired_count   = 1 # both are safe to run as several copies (they skip rows another holds)
  launch_type     = "FARGATE"
  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }
  network_configuration {
    subnets          = aws_subnet.private[*].id
    security_groups  = [aws_security_group.app.id]
    assign_public_ip = false
  }
}

resource "aws_service_discovery_service" "clamav" {
  name = "clamav"
  dns_config {
    namespace_id = aws_service_discovery_private_dns_namespace.main.id
    dns_records {
      type = "A"
      ttl  = 10
    }
  }
  health_check_custom_config {
    failure_threshold = 1
  }
}

resource "aws_ecs_service" "clamav" {
  name            = "${local.name}-clamav"
  cluster         = aws_ecs_cluster.main.id
  task_definition = aws_ecs_task_definition.clamav.arn
  desired_count   = 1
  launch_type     = "FARGATE"
  network_configuration {
    subnets          = aws_subnet.private[*].id
    security_groups  = [aws_security_group.scanner.id]
    assign_public_ip = false
  }
  service_registries {
    registry_arn = aws_service_discovery_service.clamav.arn
  }
}
