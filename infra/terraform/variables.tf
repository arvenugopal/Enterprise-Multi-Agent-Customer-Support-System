variable "project" {
  description = "Short name used in every resource name."
  type        = string
  default     = "support-agents"
}

variable "environment" {
  description = "Environment name, for example prod or staging."
  type        = string
  default     = "prod"
}

variable "aws_region" {
  description = "Region for every resource. Bedrock models must be enabled here."
  type        = string
  default     = "us-east-1"
}

variable "github_repository" {
  description = "owner/name of the repository whose main branch may deploy."
  type        = string
  default     = "arvenugopal/enterprise-multi-agent-customer-support-system"
}

# ---------------- Network ----------------

variable "vpc_cidr" {
  type    = string
  default = "10.20.0.0/16"
}

variable "az_count" {
  description = "Availability zones to spread subnets over (2 or 3)."
  type        = number
  default     = 2
  validation {
    condition     = var.az_count >= 2 && var.az_count <= 3
    error_message = "az_count must be 2 or 3."
  }
}

variable "single_nat_gateway" {
  description = "One NAT gateway for all zones (cheaper) instead of one per zone (survives a zone outage)."
  type        = bool
  default     = true
}

variable "allowed_ingress_cidrs" {
  description = "Who may reach the load balancer."
  type        = list(string)
  default     = ["0.0.0.0/0"]
}

variable "certificate_arn" {
  description = "ACM certificate for HTTPS. Leave empty only for a short-lived demo: traffic is then plain HTTP."
  type        = string
  default     = ""
}

variable "enable_waf" {
  description = "Attach AWS WAF with managed rule sets and a per-IP rate limit to the load balancer."
  type        = bool
  default     = true
}

variable "waf_rate_limit" {
  description = "Requests per 5 minutes allowed from one IP before WAF blocks it."
  type        = number
  default     = 2000
}

# ---------------- Database ----------------

variable "db_instance_class" {
  type    = string
  default = "db.t4g.micro"
}

variable "db_allocated_storage" {
  description = "Starting storage in GiB; it grows automatically up to 5x."
  type        = number
  default     = 20
}

variable "db_multi_az" {
  description = "Standby in a second zone. Turn on for production."
  type        = bool
  default     = false
}

variable "db_backup_retention_days" {
  type    = number
  default = 7
}

variable "db_deletion_protection" {
  type    = bool
  default = true
}

# ---------------- Application ----------------

variable "desired_count" {
  description = "Running app tasks. Use 0 for the very first apply, before CI has pushed an image."
  type        = number
  default     = 2
}

variable "task_cpu" {
  type    = number
  default = 512
}

variable "task_memory" {
  type    = number
  default = 1024
}

variable "image_tag" {
  description = "Image tag for the first task definition. CI registers new revisions after that."
  type        = string
  default     = "initial"
}

variable "bedrock_chat_model" {
  type    = string
  default = "amazon.nova-lite-v1:0"
}

variable "bedrock_embed_model" {
  type    = string
  default = "amazon.titan-embed-text-v2:0"
}

variable "pinecone_index" {
  type    = string
  default = "enterprise-multi-agent"
}

variable "refund_dual_approval_limit" {
  description = "Refunds above this amount need two different approvers."
  type        = number
  default     = 250
}

variable "log_retention_days" {
  type    = number
  default = 365
}

# ---------------- Audit archive ----------------

variable "audit_lock_mode" {
  description = "GOVERNANCE lets specially permitted admins remove a lock; COMPLIANCE lets nobody, not even the account root, until it expires."
  type        = string
  default     = "GOVERNANCE"
  validation {
    condition     = contains(["GOVERNANCE", "COMPLIANCE"], var.audit_lock_mode)
    error_message = "audit_lock_mode must be GOVERNANCE or COMPLIANCE."
  }
}

variable "audit_retention_days" {
  description = "How long each exported audit file is locked."
  type        = number
  default     = 365
}

variable "audit_export_schedule" {
  description = "How often to copy new audit entries to the locked bucket."
  type        = string
  default     = "rate(1 hour)"
}

# ---------------- CI/CD ----------------

variable "create_github_oidc_provider" {
  description = "Create the GitHub Actions OIDC provider. Set false if the account already has one."
  type        = bool
  default     = true
}

variable "bootstrap_admin_email" {
  description = "Email for the first admin account. Its password is generated and kept in Secrets Manager. Leave empty to skip."
  type        = string
  default     = ""
}

# ---------------- Monitoring ----------------

variable "alarm_email" {
  description = "Email that gets alarm and budget alerts. AWS sends a confirmation mail first. Leave empty to add subscribers yourself."
  type        = string
  default     = ""
}

variable "alarm_5xx_per_5min" {
  description = "Server errors in 5 minutes that raise the 5xx alarm."
  type        = number
  default     = 5
}

variable "alarm_p95_seconds" {
  description = "p95 response time, in seconds, that raises the slow-responses alarm. Chat waits on the model, so this is higher than for a normal API."
  type        = number
  default     = 8
}

variable "alarm_model_cost_usd_per_hour" {
  description = "Estimated Bedrock spend in one hour that raises the model-cost alarm."
  type        = number
  default     = 5
}

variable "audit_export_max_gap_hours" {
  description = "Hours without a successful audit export before the alarm fires. Keep it above the export schedule."
  type        = number
  default     = 3
  validation {
    condition     = var.audit_export_max_gap_hours >= 2 && var.audit_export_max_gap_hours <= 24
    error_message = "audit_export_max_gap_hours must be between 2 and 24."
  }
}

variable "monthly_budget_usd" {
  description = "Monthly AWS budget for the account, with alerts at 80% spent and 100% forecast. 0 means no budget."
  type        = number
  default     = 0
}
