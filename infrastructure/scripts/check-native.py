"""Probe local middleware with the same unprivileged credentials used by FastAPI."""

import asyncio
import subprocess
from contextlib import closing

import boto3
import httpx
import psycopg
import redis
from temporalio.client import Client

from apps.api.settings import PlatformSettings


def main() -> None:
    for name in ("postgres", "redis", "s3", "openbao", "temporal"):
        unit = f"deep-agent-platform-{name}.service"
        for action in ("is-enabled", "is-active"):
            subprocess.run(["systemctl", "--user", action, "--quiet", unit], check=True)
    settings = PlatformSettings()
    for url in (settings.pg_app_url.replace("+psycopg", ""), settings.pg_checkpoint_url):
        with psycopg.connect(url, connect_timeout=5) as conn:
            role, elevated = conn.execute(
                "SELECT rolname, rolsuper OR rolbypassrls FROM pg_roles WHERE rolname=current_user"
            ).fetchone()
            if elevated or conn.info.server_version // 10000 != 17:
                raise RuntimeError("Unexpected database role or version")
            print("PostgreSQL 17", role)
            if role == "dap_app":
                print(
                    "pgvector", conn.execute("SELECT extversion FROM pg_extension WHERE extname='vector'").fetchone()[0]
                )
    with redis.Redis.from_url(settings.redis_url, socket_timeout=5) as cache:
        if not cache.ping():
            raise RuntimeError("Redis unavailable")
    with httpx.Client(base_url=settings.openbao_addr, trust_env=False) as vault:
        vault.get("/v1/sys/health").raise_for_status()
        vault.get(
            "/v1/auth/token/lookup-self", headers={"X-Vault-Token": settings.resolved_openbao_token()}
        ).raise_for_status()
    with closing(
        boto3.client(
            "s3",
            endpoint_url=settings.s3_endpoint_url,
            aws_access_key_id=settings.s3_access_key,
            aws_secret_access_key=settings.s3_secret_key,
            region_name=settings.s3_region,
        )
    ) as storage:
        storage.head_bucket(Bucket=settings.s3_bucket)
    print("Redis, OpenBao, S3 ready")
    asyncio.run(check_temporal(settings.temporal_target))


async def check_temporal(target: str) -> None:
    async with asyncio.timeout(10):
        temporal = await Client.connect(target)
        if not await temporal.service_client.check_health():
            raise RuntimeError("Temporal unavailable")
    print("Temporal ready")


if __name__ == "__main__":
    main()
