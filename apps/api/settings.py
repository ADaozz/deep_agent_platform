"""Platform configuration (connects strictly via non-superuser `dap_app` role)."""

from __future__ import annotations

import json
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class PlatformSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="DAP_", env_file=".env", extra="ignore")

    # PostgreSQL 17 (NOBYPASSRLS app role)
    pg_app_url: str = "postgresql+psycopg://dap_app:dap_app_dev_pass@127.0.0.1:25432/deep_agent_platform"
    pg_checkpoint_url: str = "postgresql://dap_admin:dap_admin_dev_pass@127.0.0.1:25432/deep_agent_platform"

    # Redis 7
    redis_url: str = "redis://127.0.0.1:26379/0"

    # MinIO / S3
    s3_endpoint_url: str = "http://127.0.0.1:29000"
    s3_access_key: str = "dap_minio"
    s3_secret_key: str = "dap_minio_dev_pass"
    s3_bucket: str = "dap-objects"
    s3_region: str = "us-east-1"

    # OpenBao
    openbao_addr: str = "http://127.0.0.1:28200"
    openbao_token: str = ""
    openbao_init_file: str = "/home/neo/project/deep_agent_platform/.platform/secrets/openbao-init.json"

    # Temporal
    temporal_target: str = "127.0.0.1:27233"

    # Runtime & Skills
    runtime_data_dir: str = "/home/neo/project/deep_agent_platform/.platform/runtime"
    builtin_skills_dir: str = "/home/neo/project/deep_agent_platform/skills/builtin"
    cors_origins: str = "http://localhost:23000,http://127.0.0.1:23000"
    enable_dev_auth: bool = True

    # OIDC / JWT
    oidc_issuer: str = "https://auth.deep-agent.local"
    oidc_audience: str = "deep-agent-platform"
    oidc_jwks_url: str | None = None
    oidc_hmac_secret: str | None = "dap-local-dev-oidc-hmac-secret-change-in-prod"
    oidc_algorithms: str = "HS256"

    def resolved_openbao_token(self) -> str:
        if self.openbao_token:
            return self.openbao_token
        init_path = Path(self.openbao_init_file)
        if init_path.is_file():
            data = json.loads(init_path.read_text(encoding="utf-8"))
            token = data.get("root_token")
            if isinstance(token, str) and token:
                return token
        return ""
