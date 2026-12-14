# Standalone Terraform IaC for Secret Manager, Cloud Trace IAM, and Weekly Watchdog Scheduler

terraform {
  required_version = ">= 1.6.0"
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = ">= 5.0"
    }
  }
}

variable "project_id" {
  type        = string
  description = "Target Google Cloud project ID for sub-watchdog resources."
}

variable "region" {
  type        = string
  default     = "us-central1"
  description = "Google Cloud region for Cloud Scheduler and Cloud Run."
}

resource "google_service_account" "watchdog_runtime_sa" {
  project      = var.project_id
  account_id   = "sub-watchdog-runtime"
  display_name = "Sub-Watchdog ADK Runtime Service Account"
}

resource "google_secret_manager_secret" "watchdog_webhook_key" {
  project   = var.project_id
  secret_id = "watchdog-alert-webhook-key"

  replication {
    auto {}
  }
}

resource "google_secret_manager_secret_iam_member" "watchdog_secret_accessor" {
  project   = var.project_id
  secret_id = google_secret_manager_secret.watchdog_webhook_key.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.watchdog_runtime_sa.email}"
}

resource "google_project_iam_member" "watchdog_trace_agent" {
  project = var.project_id
  role    = "roles/cloudtrace.agent"
  member  = "serviceAccount:${google_service_account.watchdog_runtime_sa.email}"
}

resource "google_project_iam_member" "watchdog_log_writer" {
  project = var.project_id
  role    = "roles/logging.logWriter"
  member  = "serviceAccount:${google_service_account.watchdog_runtime_sa.email}"
}

resource "google_pubsub_topic" "weekly_watchdog_audit" {
  project = var.project_id
  name    = "sub-watchdog-weekly-audit"
}

resource "google_cloud_scheduler_job" "weekly_watchdog_cron" {
  project     = var.project_id
  region      = var.region
  name        = "sub-watchdog-sunday-audit"
  description = "Triggers weekly subscription spend audit every Sunday at 18:00 UTC."
  schedule    = "0 18 * * 0"
  time_zone   = "UTC"

  pubsub_target {
    topic_name = google_pubsub_topic.weekly_watchdog_audit.id
    data       = base64encode("{\"prompt\": \"Run weekly synthetic subscription spend audit.\"}")
  }
}

output "runtime_service_account_email" {
  value = google_service_account.watchdog_runtime_sa.email
}

output "weekly_audit_topic" {
  value = google_pubsub_topic.weekly_watchdog_audit.id
}
