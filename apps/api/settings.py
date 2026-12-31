"""Platform configuration (connects strictly via non-superuser `dap_app` role)."""

from __future__ import annotations

import json
import os
import secrets
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from packages.platform_core.adapters.models.catalog_factory import PlatformModel


class PlatformSettings(BaseSettings):
    upload_limit_mib: int = 512
    knowledge_model_id: str | None = None
    retrieval_port: int = 39141
    retrieval_generation: str = "qwen3-embedding-0.6b-97b0c614-bm25-v1"
    models: tuple[PlatformModel, ...] = ()
    deepseek_api_key: str | None = Field(default=None, repr=False)
    web_search_enabled: bool = True
    web_search_mcp_url: str = "https://mcp.parallel.ai/mcp"
    parallel_api_key: str | None = Field(default=None, repr=False)
    web_search_trust_env: bool = False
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
    agent_queue: str = "dap-agent"
    workflow_queue: str = "dap-workflow"
    agent_worker_concurrency: int = 12
    workflow_worker_concurrency: int = 64
    run_embedded_workflow_worker: bool = True
    workflow_stuck_node_timeout_seconds: int = 600
    workflow_api_rate_limit_rpm: int = 300
    temporal_target: str = "127.0.0.1:27233"

    # Runtime & Skills
    runtime_data_dir: str = ".platform/runtime"
    builtin_skills_dir: str = "skills/builtin"
    cors_origins: str = "http://localhost:23000,http://127.0.0.1:23000"
    environment: Literal["development", "production"] = "development"
    enable_dev_auth: bool = False
    allow_server_chrome_cdp: bool = False

    # OIDC / JWT
    oidc_issuer: str = "https://auth.deep-agent.local"
    oidc_audience: str = "deep-agent-platform"
    oidc_jwks_url: str | None = None
    oidc_hmac_secret: str | None = Field(default=None, repr=False)
    oidc_hmac_secret_file: str = "/home/neo/project/deep_agent_platform/.platform/secrets/jwt-hmac.secret"
    oidc_algorithms: str = "HS256"

    @model_validator(mode="after")
    def validate_production_identity(self) -> PlatformSettings:
        if self.environment == "production":
            if self.enable_dev_auth:
                raise ValueError("Production cannot enable dev_auth")
            if not self.oidc_jwks_url or not self.oidc_jwks_url.startswith("https://"):
                raise ValueError("Production requires an HTTPS JWKS endpoint")
            algorithms = {alg.strip() for alg in self.oidc_algorithms.split(",")}
            if not algorithms <= {"RS256", "RS384", "RS512", "ES256", "ES384", "ES512", "EdDSA"}:
                raise ValueError("Production requires asymmetric OIDC signatures")
        return self

    def resolved_oidc_hmac_secret(self) -> str | None:
        if self.oidc_jwks_url:
            return None
        if self.oidc_hmac_secret and len(self.oidc_hmac_secret.strip()) >= 32:
            return self.oidc_hmac_secret.strip()
        if self.oidc_hmac_secret and self.oidc_hmac_secret.strip():
            return self.oidc_hmac_secret.strip()
        secret_path = Path(self.oidc_hmac_secret_file)
        if secret_path.is_file():
            existing = secret_path.read_text(encoding="utf-8").strip()
            if len(existing) >= 32:
                return existing
        if self.environment != "development":
            return None
        secret_path.parent.mkdir(parents=True, exist_ok=True)
        generated = secrets.token_urlsafe(48)
        fd = os.open(secret_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.write(fd, (generated + "\n").encode("utf-8"))
        finally:
            os.close(fd)
        return generated

    @property
    def dev_token_enabled(self) -> bool:
        return bool(
            self.environment == "development"
            and self.enable_dev_auth
            and not self.oidc_jwks_url
            and self.resolved_oidc_hmac_secret()
        )

    def resolved_deepseek_api_key(self) -> str:
        if self.deepseek_api_key and self.deepseek_api_key.strip():
            return self.deepseek_api_key.strip()
        return (os.environ.get("DEEPSEEK_API_KEY") or "").strip()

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
