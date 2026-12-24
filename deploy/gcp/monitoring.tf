# Is the service answering? An uptime check on /readyz every minute from several places, and an
# e-mail to the on-call address when it fails for five minutes. (Not applied: see main.tf.)

resource "google_monitoring_uptime_check_config" "ready" {
  display_name = "${local.name} ready"
  timeout      = "10s"
  period       = "60s"

  http_check {
    path         = "/readyz"
    port         = 443
    use_ssl      = true
    validate_ssl = true
  }
  monitored_resource {
    type = "uptime_url"
    labels = {
      project_id = var.project_id
      host       = local.api_host
    }
  }
}

resource "google_monitoring_notification_channel" "oncall" {
  display_name = "Zoiko on-call"
  type         = "email"
  labels       = { email_address = var.alert_email }
}

resource "google_monitoring_alert_policy" "not_ready" {
  display_name = "${local.name}: not ready"
  combiner     = "OR"
  conditions {
    display_name = "Uptime check failing"
    condition_threshold {
      filter          = "metric.type=\"monitoring.googleapis.com/uptime_check/check_passed\" AND resource.type=\"uptime_url\" AND metric.label.check_id=\"${google_monitoring_uptime_check_config.ready.uptime_check_id}\""
      comparison      = "COMPARISON_GT"
      threshold_value = 1
      duration        = "300s"
      aggregations {
        alignment_period     = "60s"
        per_series_aligner   = "ALIGN_NEXT_OLDER"
        cross_series_reducer = "REDUCE_COUNT_FALSE"
        group_by_fields      = ["resource.label.project_id", "resource.label.host"]
      }
    }
  }
  notification_channels = [google_monitoring_notification_channel.oncall.id]
}

# Database backups (DEV-201): an e-mail when Cloud SQL logs an error about a backup. The filter must
# be checked against the instance's real logs once it exists; a backup that is silently MISSING
# (no run at all) is not caught by this and still needs the restore drill in the guide.
resource "google_monitoring_alert_policy" "backup_errors" {
  display_name = "${local.name}: database backup error"
  combiner     = "OR"
  conditions {
    display_name = "Cloud SQL logged an error about a backup"
    condition_matched_log {
      filter = join(" AND ", [
        "resource.type=\"cloudsql_database\"",
        "resource.labels.database_id=\"${var.project_id}:${google_sql_database_instance.main.name}\"",
        "severity>=ERROR",
        "(textPayload:\"backup\" OR protoPayload.methodName:\"backup\")",
      ])
    }
  }
  alert_strategy {
    notification_rate_limit {
      period = "3600s"
    }
  }
  notification_channels = [google_monitoring_notification_channel.oncall.id]
}

# The API answering with server errors (DEV-894): more than 5 a minute for five minutes. A 5xx is
# never a patient's fault, so even a few mean something is broken.
resource "google_monitoring_alert_policy" "server_errors" {
  display_name = "${local.name}: server errors"
  combiner     = "OR"
  conditions {
    display_name = "Cloud Run answers 5xx"
    condition_threshold {
      filter = join(" AND ", [
        "metric.type=\"run.googleapis.com/request_count\"",
        "resource.type=\"cloud_run_revision\"",
        "resource.label.service_name=\"${google_cloud_run_v2_service.web.name}\"",
        "metric.label.response_code_class=\"5xx\"",
      ])
      comparison      = "COMPARISON_GT"
      threshold_value = 5
      duration        = "300s"
      aggregations {
        alignment_period     = "60s"
        per_series_aligner   = "ALIGN_SUM"
        cross_series_reducer = "REDUCE_SUM"
      }
    }
  }
  notification_channels = [google_monitoring_notification_channel.oncall.id]
}

# The worker (events, e-mail, texts, reminders, webhooks) runs every minute; when its runs fail,
# patients stop being told things (DEV-894). Three failed runs in fifteen minutes.
resource "google_monitoring_alert_policy" "worker_failing" {
  display_name = "${local.name}: worker runs failing"
  combiner     = "OR"
  conditions {
    display_name = "Worker job executions failed"
    condition_threshold {
      filter = join(" AND ", [
        "metric.type=\"run.googleapis.com/job/completed_execution_count\"",
        "resource.type=\"cloud_run_job\"",
        "resource.label.job_name=\"${google_cloud_run_v2_job.worker.name}\"",
        "metric.label.result=\"failed\"",
      ])
      comparison      = "COMPARISON_GT"
      threshold_value = 2
      duration        = "0s"
      aggregations {
        alignment_period     = "900s"
        per_series_aligner   = "ALIGN_SUM"
        cross_series_reducer = "REDUCE_SUM"
      }
    }
  }
  notification_channels = [google_monitoring_notification_channel.oncall.id]
}
