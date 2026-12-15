output "app_url" {
  description = "Where the app answers. Point your DNS name here when you add a certificate."
  value       = "${local.https ? "https" : "http"}://${aws_lb.main.dns_name}"
}

output "ecr_repository_url" {
  value = aws_ecr_repository.app.repository_url
}

output "ecs_cluster" {
  value = aws_ecs_cluster.main.name
}

output "ecs_service" {
  value = aws_ecs_service.app.name
}

output "task_definition_family" {
  value = aws_ecs_task_definition.app.family
}

output "github_deploy_role_arn" {
  description = "Set this as the AWS_DEPLOY_ROLE_ARN variable on the GitHub repository."
  value       = aws_iam_role.deploy.arn
}

output "audit_bucket" {
  value = aws_s3_bucket.audit.id
}

output "pinecone_secret_arn" {
  description = "Put the Pinecone key into this secret once, outside Terraform."
  value       = aws_secretsmanager_secret.pinecone.arn
}

output "bootstrap_admin_secret_arn" {
  description = "Read the first admin's password from here."
  value       = aws_secretsmanager_secret.bootstrap_admin.arn
}

output "db_endpoint" {
  value = aws_db_instance.main.address
}

output "dashboard_url" {
  value = "https://${var.aws_region}.console.aws.amazon.com/cloudwatch/home?region=${var.aws_region}#dashboards/dashboard/${aws_cloudwatch_dashboard.main.dashboard_name}"
}

output "alerts_topic_arn" {
  description = "Subscribe more people or a chat tool to this topic."
  value       = aws_sns_topic.alerts.arn
}
