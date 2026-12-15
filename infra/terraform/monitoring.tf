# Alerts, a CloudWatch dashboard and an optional monthly budget.
#
# The app writes its own metrics (model calls, tokens, cost, latency, guardrail blocks and the
# audit export heartbeat) as CloudWatch Embedded Metric Format lines in its normal logs, so they
# need no agent and no extra permission. They land in the namespace below.

locals {
  metrics_namespace = "SupportAgents/${var.environment}"
  alarm_actions     = [aws_sns_topic.alerts.arn]
  alb_dims          = { LoadBalancer = aws_lb.main.arn_suffix }
  tg_dims           = { LoadBalancer = aws_lb.main.arn_suffix, TargetGroup = aws_lb_target_group.app.arn_suffix }
  ecs_dims          = { ClusterName = aws_ecs_cluster.main.name, ServiceName = aws_ecs_service.app.name }
  rds_dims          = { DBInstanceIdentifier = aws_db_instance.main.identifier }
}

# ---------------- Where alerts go ----------------

resource "aws_sns_topic" "alerts" {
  name              = "${local.name}-alerts"
  kms_master_key_id = aws_kms_key.main.arn
}

data "aws_iam_policy_document" "alerts" {
  statement {
    sid       = "AccountOwner"
    actions   = ["sns:Publish", "sns:Subscribe", "sns:GetTopicAttributes", "sns:SetTopicAttributes", "sns:ListSubscriptionsByTopic"]
    resources = [aws_sns_topic.alerts.arn]
    principals {
      type        = "AWS"
      identifiers = ["arn:${local.partition}:iam::${local.account_id}:root"]
    }
  }

  statement {
    sid       = "AlarmsAndBudgets"
    actions   = ["sns:Publish"]
    resources = [aws_sns_topic.alerts.arn]
    principals {
      type        = "Service"
      identifiers = ["cloudwatch.amazonaws.com", "budgets.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [local.account_id]
    }
  }
}

resource "aws_sns_topic_policy" "alerts" {
  arn    = aws_sns_topic.alerts.arn
  policy = data.aws_iam_policy_document.alerts.json
}

resource "aws_sns_topic_subscription" "alert_email" {
  count     = var.alarm_email == "" ? 0 : 1
  topic_arn = aws_sns_topic.alerts.arn
  protocol  = "email"
  endpoint  = var.alarm_email # AWS sends a confirmation mail first
}

# ---------------- Is it up, and is it fast? ----------------

resource "aws_cloudwatch_metric_alarm" "http_5xx" {
  alarm_name          = "${local.name}-http-5xx"
  alarm_description   = "The load balancer or the app returned server errors."
  comparison_operator = "GreaterThanOrEqualToThreshold"
  threshold           = var.alarm_5xx_per_5min
  evaluation_periods  = 1
  treat_missing_data  = "notBreaching"
  alarm_actions       = local.alarm_actions
  ok_actions          = local.alarm_actions

  metric_query {
    id          = "errors"
    expression  = "FILL(elb, 0) + FILL(target, 0)"
    label       = "5xx responses"
    return_data = true
  }
  metric_query {
    id = "elb"
    metric {
      namespace   = "AWS/ApplicationELB"
      metric_name = "HTTPCode_ELB_5XX_Count"
      dimensions  = local.alb_dims
      period      = 300
      stat        = "Sum"
    }
  }
  metric_query {
    id = "target"
    metric {
      namespace   = "AWS/ApplicationELB"
      metric_name = "HTTPCode_Target_5XX_Count"
      dimensions  = local.alb_dims
      period      = 300
      stat        = "Sum"
    }
  }
}

resource "aws_cloudwatch_metric_alarm" "slow_responses" {
  alarm_name          = "${local.name}-slow-responses"
  alarm_description   = "p95 response time stayed above the limit for 15 minutes."
  namespace           = "AWS/ApplicationELB"
  metric_name         = "TargetResponseTime"
  dimensions          = local.alb_dims
  extended_statistic  = "p95"
  period              = 300
  evaluation_periods  = 3
  comparison_operator = "GreaterThanThreshold"
  threshold           = var.alarm_p95_seconds
  treat_missing_data  = "notBreaching"
  alarm_actions       = local.alarm_actions
  ok_actions          = local.alarm_actions
}

resource "aws_cloudwatch_metric_alarm" "no_healthy_tasks" {
  count               = var.desired_count > 0 ? 1 : 0 # nothing to watch before the first deploy
  alarm_name          = "${local.name}-no-healthy-tasks"
  alarm_description   = "No app task is passing its health check, so the site is down."
  namespace           = "AWS/ApplicationELB"
  metric_name         = "HealthyHostCount"
  dimensions          = local.tg_dims
  statistic           = "Minimum"
  period              = 60
  evaluation_periods  = 3
  comparison_operator = "LessThanThreshold"
  threshold           = 1
  treat_missing_data  = "breaching"
  alarm_actions       = local.alarm_actions
  ok_actions          = local.alarm_actions
}

resource "aws_cloudwatch_metric_alarm" "ecs_memory" {
  alarm_name          = "${local.name}-ecs-memory"
  alarm_description   = "App tasks are close to their memory limit."
  namespace           = "AWS/ECS"
  metric_name         = "MemoryUtilization"
  dimensions          = local.ecs_dims
  statistic           = "Average"
  period              = 300
  evaluation_periods  = 3
  comparison_operator = "GreaterThanThreshold"
  threshold           = 85
  treat_missing_data  = "notBreaching"
  alarm_actions       = local.alarm_actions
}

resource "aws_cloudwatch_metric_alarm" "rds_cpu" {
  alarm_name          = "${local.name}-rds-cpu"
  alarm_description   = "The database CPU stayed above 80% for 15 minutes."
  namespace           = "AWS/RDS"
  metric_name         = "CPUUtilization"
  dimensions          = local.rds_dims
  statistic           = "Average"
  period              = 300
  evaluation_periods  = 3
  comparison_operator = "GreaterThanThreshold"
  threshold           = 80
  treat_missing_data  = "notBreaching"
  alarm_actions       = local.alarm_actions
}

resource "aws_cloudwatch_metric_alarm" "rds_storage" {
  alarm_name          = "${local.name}-rds-storage"
  alarm_description   = "Less than 10% of the database's starting storage is free. Storage grows by itself up to 5x, so this is an early warning."
  namespace           = "AWS/RDS"
  metric_name         = "FreeStorageSpace"
  dimensions          = local.rds_dims
  statistic           = "Minimum"
  period              = 300
  evaluation_periods  = 1
  comparison_operator = "LessThanThreshold"
  threshold           = var.db_allocated_storage * 1073741824 * 0.1
  treat_missing_data  = "notBreaching"
  alarm_actions       = local.alarm_actions
}

# ---------------- The model: cost and errors ----------------

resource "aws_cloudwatch_metric_alarm" "model_cost" {
  alarm_name          = "${local.name}-model-cost"
  alarm_description   = "Estimated Bedrock spend in the last hour is above the limit. Check the Cost and speed dashboard for the cases behind it."
  namespace           = local.metrics_namespace
  metric_name         = "ModelCostUSD"
  statistic           = "Sum"
  period              = 3600
  evaluation_periods  = 1
  comparison_operator = "GreaterThanThreshold"
  threshold           = var.alarm_model_cost_usd_per_hour
  treat_missing_data  = "notBreaching"
  alarm_actions       = local.alarm_actions
}

resource "aws_cloudwatch_metric_alarm" "model_errors" {
  alarm_name          = "${local.name}-model-errors"
  alarm_description   = "Bedrock calls are failing (throttling, access or model errors)."
  namespace           = local.metrics_namespace
  metric_name         = "ModelErrors"
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  threshold           = 5
  treat_missing_data  = "notBreaching"
  alarm_actions       = local.alarm_actions
  ok_actions          = local.alarm_actions
}

# ---------------- The audit archive ----------------

resource "aws_cloudwatch_metric_alarm" "audit_export_failed" {
  alarm_name          = "${local.name}-audit-export-failed"
  alarm_description   = "The audit export found a broken hash chain and copied nothing. Run GET /api/admin/audit/verify."
  namespace           = local.metrics_namespace
  metric_name         = "AuditExportFailed"
  statistic           = "Sum"
  period              = 3600
  evaluation_periods  = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  threshold           = 1
  treat_missing_data  = "notBreaching"
  alarm_actions       = local.alarm_actions
}

resource "aws_cloudwatch_metric_alarm" "audit_export_missing" {
  count               = var.desired_count > 0 ? 1 : 0
  alarm_name          = "${local.name}-audit-export-missing"
  alarm_description   = "No audit export has succeeded for ${var.audit_export_max_gap_hours} hours (task crashed, or the schedule stopped)."
  namespace           = local.metrics_namespace
  metric_name         = "AuditExportSucceeded"
  statistic           = "Sum"
  period              = 3600
  evaluation_periods  = var.audit_export_max_gap_hours
  comparison_operator = "LessThanThreshold"
  threshold           = 1
  treat_missing_data  = "breaching"
  alarm_actions       = local.alarm_actions
  ok_actions          = local.alarm_actions
}

# ---------------- Dashboard ----------------

resource "aws_cloudwatch_dashboard" "main" {
  dashboard_name = local.name
  dashboard_body = jsonencode({
    widgets = [
      {
        type       = "text", x = 0, y = 0, width = 24, height = 2
        properties = { markdown = "## ${local.name}\nTraffic, model cost and health. Per-case traces are in the app's admin console under **Cost and speed**." }
      },
      {
        type = "metric", x = 0, y = 2, width = 8, height = 6
        properties = {
          title = "Requests and 5xx", region = var.aws_region, stat = "Sum", period = 300
          metrics = [
            ["AWS/ApplicationELB", "RequestCount", "LoadBalancer", aws_lb.main.arn_suffix],
            [".", "HTTPCode_Target_5XX_Count", ".", ".", { color = "#d62728" }],
            [".", "HTTPCode_ELB_5XX_Count", ".", ".", { color = "#ff7f0e" }],
          ]
        }
      },
      {
        type = "metric", x = 8, y = 2, width = 8, height = 6
        properties = {
          title = "Response time (s)", region = var.aws_region, period = 300
          metrics = [
            ["AWS/ApplicationELB", "TargetResponseTime", "LoadBalancer", aws_lb.main.arn_suffix, { stat = "p50", label = "p50" }],
            ["...", { stat = "p95", label = "p95" }],
          ]
          annotations = { horizontal = [{ value = var.alarm_p95_seconds, label = "p95 alarm" }] }
        }
      },
      {
        type = "metric", x = 16, y = 2, width = 8, height = 6
        properties = {
          title   = "Healthy tasks", region = var.aws_region, stat = "Minimum", period = 60
          metrics = [["AWS/ApplicationELB", "HealthyHostCount", "TargetGroup", aws_lb_target_group.app.arn_suffix, "LoadBalancer", aws_lb.main.arn_suffix]]
        }
      },
      {
        type = "metric", x = 0, y = 8, width = 8, height = 6
        properties = {
          title   = "Model cost (USD per hour, estimated)", region = var.aws_region, stat = "Sum", period = 3600
          metrics = [[local.metrics_namespace, "ModelCostUSD"]]
        }
      },
      {
        type = "metric", x = 8, y = 8, width = 8, height = 6
        properties = {
          title   = "Tokens", region = var.aws_region, stat = "Sum", period = 300
          metrics = [[local.metrics_namespace, "InputTokens"], [".", "OutputTokens"]]
        }
      },
      {
        type = "metric", x = 16, y = 8, width = 8, height = 6
        properties = {
          title = "Model calls, errors and guardrail blocks", region = var.aws_region, stat = "Sum", period = 300
          metrics = [
            [local.metrics_namespace, "ModelCalls"],
            [".", "ModelErrors", { color = "#d62728" }],
            [".", "GuardrailBlocks", { color = "#ff7f0e" }],
          ]
        }
      },
      {
        type = "metric", x = 0, y = 14, width = 8, height = 6
        properties = {
          title   = "Agent time p95 (ms)", region = var.aws_region, stat = "p95", period = 300
          metrics = [for a in ["supervisor", "order_agent", "policy_agent", "approval_agent", "answer_agent"] : [local.metrics_namespace, "AgentLatency", "Agent", a]]
        }
      },
      {
        type = "metric", x = 8, y = 14, width = 8, height = 6
        properties = {
          title = "App tasks CPU and memory (%)", region = var.aws_region, stat = "Average", period = 300
          metrics = [
            ["AWS/ECS", "CPUUtilization", "ClusterName", aws_ecs_cluster.main.name, "ServiceName", aws_ecs_service.app.name],
            [".", "MemoryUtilization", ".", ".", ".", "."],
          ]
        }
      },
      {
        type = "metric", x = 16, y = 14, width = 8, height = 6
        properties = {
          title = "Database", region = var.aws_region, period = 300
          metrics = [
            ["AWS/RDS", "CPUUtilization", "DBInstanceIdentifier", aws_db_instance.main.identifier, { stat = "Average" }],
            [".", "DatabaseConnections", ".", ".", { stat = "Maximum", yAxis = "right" }],
          ]
        }
      },
      {
        type = "alarm", x = 0, y = 20, width = 24, height = 3
        properties = {
          title = "Alarms"
          alarms = concat(
            [for a in [aws_cloudwatch_metric_alarm.http_5xx, aws_cloudwatch_metric_alarm.slow_responses,
              aws_cloudwatch_metric_alarm.model_cost, aws_cloudwatch_metric_alarm.model_errors,
              aws_cloudwatch_metric_alarm.audit_export_failed, aws_cloudwatch_metric_alarm.rds_cpu,
            aws_cloudwatch_metric_alarm.rds_storage, aws_cloudwatch_metric_alarm.ecs_memory] : a.arn],
            aws_cloudwatch_metric_alarm.no_healthy_tasks[*].arn,
            aws_cloudwatch_metric_alarm.audit_export_missing[*].arn,
          )
        }
      },
    ]
  })
}

# ---------------- Monthly budget ----------------

# Covers the whole AWS account, because Bedrock on-demand calls carry no resource tags.
# Run this app in its own account (or adjust the filter) for the figure to mean "this app".
resource "aws_budgets_budget" "monthly" {
  count        = var.monthly_budget_usd > 0 ? 1 : 0
  name         = "${local.name}-monthly"
  budget_type  = "COST"
  limit_amount = tostring(var.monthly_budget_usd)
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  notification {
    comparison_operator       = "GREATER_THAN"
    threshold                 = 80
    threshold_type            = "PERCENTAGE"
    notification_type         = "ACTUAL"
    subscriber_sns_topic_arns = [aws_sns_topic.alerts.arn]
  }

  notification {
    comparison_operator       = "GREATER_THAN"
    threshold                 = 100
    threshold_type            = "PERCENTAGE"
    notification_type         = "FORECASTED"
    subscriber_sns_topic_arns = [aws_sns_topic.alerts.arn]
  }

  depends_on = [aws_sns_topic_policy.alerts]
}
