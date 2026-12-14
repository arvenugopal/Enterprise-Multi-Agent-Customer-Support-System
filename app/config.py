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
    model_config = SettingsConfigDict(env_file='.env', extra='ignore')

    
settings=Settings()
