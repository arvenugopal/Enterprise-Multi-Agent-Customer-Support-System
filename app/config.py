from urllib.parse import quote

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    aws_access_key_id: str = ''
    aws_secret_access_key: str = ''
    aws_session_token: str = ''
    aws_region: str = 'us-east-1'
    bedrock_chat_model: str = 'amazon.nova-lite-v1:0'
    bedrock_embed_model: str = 'amazon.titan-embed-text-v2:0'
    pinecone_api_key: str = ''
    pinecone_index: str = 'enterprise-multi-agent'
    pinecone_cloud: str = 'aws'
    pinecone_region: str = 'us-east-1'
    database_url: str = ''
    # On AWS the database password comes from Secrets Manager as its own variable, so
    # DATABASE_URL can be built from these parts instead of being stored whole.
    db_host: str = ''
    db_port: int = 5432
    db_name: str = 'support'
    db_user: str = ''
    db_password: str = ''
    db_sslmode: str = 'require'
    rius_api_key: str = ''
    rius_service_name: str = 'enterprise-multi-agent'
    rius_capture_content: bool = False
    enable_nemo: bool = True
    # LOCAL_MODE=true runs without AWS Bedrock or Pinecone: a deterministic mock LLM,
    # an in-memory keyword index and no NeMo rails. PostgreSQL is still required.
    local_mode: bool = False
    # Sign-in. JWT_SECRET is required outside local mode.
    jwt_secret: str = ''
    jwt_ttl_minutes: int = 60
    # Demo accounts (see README). Seeded by default only in local mode.
    seed_demo_users: bool | None = None
    demo_password: str = 'demo-pass-123'
    # Optional first admin account, created at startup if it does not exist.
    bootstrap_admin_email: str = ''
    bootstrap_admin_password: str = ''
    # Refunds above this amount need two different staff members to approve them.
    refund_dual_approval_limit: float = 250.0
    # Copies of the audit log: an S3 bucket with Object Lock, or a local folder for testing.
    audit_export_bucket: str = ''
    audit_export_prefix: str = 'audit/'
    audit_export_dir: str = ''
    # Traces and model cost (app/telemetry.py)
    tracing_enabled: bool = True
    trace_retention_days: int = 30
    # USD per 1,000 tokens, JSON: {"model-id": {"input": 0.0, "output": 0.0}}. Adds to or replaces the defaults.
    model_prices_json: str = ''
    # Print CloudWatch Embedded Metric Format lines (on in the AWS task definition).
    metrics_emf: bool = False
    metrics_namespace: str = 'SupportAgents'
    model_config = SettingsConfigDict(env_file='.env', extra='ignore')

    @model_validator(mode='after')
    def _database_url_from_parts(self):
        if not self.database_url and self.db_host and self.db_user:
            self.database_url = (f'postgresql://{quote(self.db_user, safe="")}:{quote(self.db_password, safe="")}'
                                 f'@{self.db_host}:{self.db_port}/{quote(self.db_name, safe="")}?sslmode={self.db_sslmode}')
        return self

    
settings=Settings()
