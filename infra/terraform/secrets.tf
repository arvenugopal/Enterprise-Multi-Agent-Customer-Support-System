# Signing key for sign-in tokens. Generated here and stored only in Secrets Manager (and in state,
# which is why the state bucket must be encrypted and access-controlled).
resource "random_password" "jwt" {
  length  = 64
  special = false
}

resource "aws_secretsmanager_secret" "jwt" {
  #checkov:skip=CKV2_AWS_57:Rotating the signing key signs everyone out; rotate it by tainting random_password.jwt in a planned window
  name                    = "${local.name}/jwt-secret"
  description             = "Signs the app's sign-in tokens"
  kms_key_id              = aws_kms_key.main.arn
  recovery_window_in_days = 7
}

resource "aws_secretsmanager_secret_version" "jwt" {
  secret_id     = aws_secretsmanager_secret.jwt.id
  secret_string = random_password.jwt.result
}

# Created empty. Put the key in once, outside Terraform, so it never lands in state:
#   aws secretsmanager put-secret-value --secret-id <name> --secret-string "<pinecone key>"
resource "aws_secretsmanager_secret" "pinecone" {
  #checkov:skip=CKV2_AWS_57:Third-party API key, rotated in the Pinecone console
  name                    = "${local.name}/pinecone-api-key"
  description             = "Pinecone API key"
  kms_key_id              = aws_kms_key.main.arn
  recovery_window_in_days = 7
}

# First admin account. The app creates it on start if it does not exist yet.
resource "random_password" "bootstrap_admin" {
  length  = 32
  special = false
}

resource "aws_secretsmanager_secret" "bootstrap_admin" {
  #checkov:skip=CKV2_AWS_57:Used once to create the first admin, who then changes the password
  name                    = "${local.name}/bootstrap-admin-password"
  description             = "Password for the first admin account"
  kms_key_id              = aws_kms_key.main.arn
  recovery_window_in_days = 7
}

resource "aws_secretsmanager_secret_version" "bootstrap_admin" {
  secret_id     = aws_secretsmanager_secret.bootstrap_admin.id
  secret_string = random_password.bootstrap_admin.result
}
