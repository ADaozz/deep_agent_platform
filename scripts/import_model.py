"""Explicit operator migration of one personal model to an existing platform Vault."""

import argparse
import json
import re
import uuid
from pathlib import Path

import yaml

from apps.api.settings import PlatformSettings
from packages.platform_core.adapters.models.catalog_factory import PlatformModel
from packages.platform_core.adapters.openbao.vault import OpenBaoVaultAdapter


def context_tokens(value: object) -> int:
    """Accept a token count or the operator configuration's decimal K/M notation."""
    match = re.fullmatch(r"([0-9]+)([km]?)", str(value).strip().lower())
    if not match:
        raise ValueError("context_window must be a non-negative integer or a count such as 128k or 1m")
    return int(match[1]) * {"": 1, "k": 1_000, "m": 1_000_000}[match[2]]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("config", "provider", "model", "tenant", "principal"):
        parser.add_argument("--" + arg, required=True)
    args = parser.parse_args()
    config = yaml.safe_load(Path(args.config).read_text())
    provider = config["llm"]["models"][args.provider]
    item = provider["models"][args.model]
    credential = uuid.uuid4().hex
    profile = PlatformModel(
        id=f"{args.provider}/{args.model}",
        model=args.model,
        source=args.provider,
        trust_env=config.get("trust_env", False),
        credential=credential,
        tenant_id=args.tenant,
        principal_id=args.principal,
        base_url=provider["base_url"],
        api=provider["api"],
        context_window=context_tokens(item.get("context_window", 0)),
        input=item.get("input", ["text"]),
        reasoning_efforts=item.get("reasoning_efforts", []),
        max_retries=provider.get("max_retries", 2),
        stream_chunk_timeout=provider.get("stream_chunk_timeout", 120),
    )
    settings = PlatformSettings()
    if any(m.id == profile.id for m in settings.models):
        raise ValueError("Model ID already configured")
    key = provider["api_key"]
    if not isinstance(key, str) or not key.strip():
        raise ValueError("Missing API key")
    vault = OpenBaoVaultAdapter(addr=settings.openbao_addr, token=settings.resolved_openbao_token())
    try:
        vault.put_secret("platform/models/" + credential, {"api_key": key, "headers": provider.get("headers", {})})
    finally:
        vault.close()
    print(json.dumps([m.model_dump() for m in (*settings.models, profile)]))


if __name__ == "__main__":
    main()
