# Alarms to an e-mail topic. People are paged through PagerDuty by the app itself (error budgets,
# unacknowledged incidents: DEV-388, DEV-400); these alarms are the infrastructure backstop.

resource "aws_sns_topic" "alerts" {
  name              = "${local.name}-alerts"
  kms_master_key_id = aws_kms_key.main.id
}

resource "aws_sns_topic_subscription" "alerts_email" {
  topic_arn = aws_sns_topic.alerts.arn
  protocol  = "email"
  endpoint  = var.alert_email
}

locals {
  alarms = {
    "web-5xx" = {
      namespace  = "AWS/ApplicationELB", metric = "HTTPCode_Target_5XX_Count", stat = "Sum",
      threshold  = 25, comparison = "GreaterThanThreshold",
      dimensions = { LoadBalancer = aws_lb.main.arn_suffix }
    }
    "web-unhealthy" = {
      namespace  = "AWS/ApplicationELB", metric = "UnHealthyHostCount", stat = "Maximum",
      threshold  = 0, comparison = "GreaterThanThreshold",
      dimensions = { LoadBalancer = aws_lb.main.arn_suffix, TargetGroup = aws_lb_target_group.web.arn_suffix }
    }
    "db-cpu" = {
      namespace  = "AWS/RDS", metric = "CPUUtilization", stat = "Average",
      threshold  = 80, comparison = "GreaterThanThreshold",
      dimensions = { DBInstanceIdentifier = aws_db_instance.main.identifier }
    }
    "db-storage" = {
      namespace  = "AWS/RDS", metric = "FreeStorageSpace", stat = "Minimum",
      threshold  = 10737418240, comparison = "LessThanThreshold", # 10 GB
      dimensions = { DBInstanceIdentifier = aws_db_instance.main.identifier }
    }
    "worker-down" = {
      namespace  = "ECS/ContainerInsights", metric = "RunningTaskCount", stat = "Minimum",
      threshold  = 1, comparison = "LessThanThreshold",
      dimensions = { ClusterName = aws_ecs_cluster.main.name, ServiceName = aws_ecs_service.background["worker"].name }
    }
    "scanner-down" = {
      namespace  = "ECS/ContainerInsights", metric = "RunningTaskCount", stat = "Minimum",
      threshold  = 1, comparison = "LessThanThreshold",
      dimensions = { ClusterName = aws_ecs_cluster.main.name, ServiceName = aws_ecs_service.clamav.name }
    }
  }
}

resource "aws_cloudwatch_metric_alarm" "a" {
  for_each            = local.alarms
  alarm_name          = "${local.name}-${each.key}"
  namespace           = each.value.namespace
  metric_name         = each.value.metric
  statistic           = each.value.stat
  dimensions          = each.value.dimensions
  period              = 300
  evaluation_periods  = 2
  threshold           = each.value.threshold
  comparison_operator = each.value.comparison
  treat_missing_data  = "breaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
  ok_actions          = [aws_sns_topic.alerts.arn]
}

# From outside: is https://api.<domain>/readyz answering?
resource "aws_route53_health_check" "ready" {
  fqdn              = local.api_host
  type              = "HTTPS"
  port              = 443
  resource_path     = "/readyz"
  request_interval  = 30
  failure_threshold = 3
}
