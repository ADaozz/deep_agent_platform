"""Local development login."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import jwt
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from apps.api.dependencies import ContainerDep

router = APIRouter()


class DevTokenRequest(BaseModel):
    email: str = Field(default="dev@deep-agent.local", min_length=3)
    display_name: str = Field(default="Developer", min_length=1)


@router.post("/auth/dev-token")
def issue_dev_token(body: DevTokenRequest, container: ContainerDep) -> dict[str, str]:
    """Dev-only OIDC-compatible JWT issuer (disabled whenever external OIDC JWKS is configured)."""
    cfg = container.settings
    secret = cfg.resolved_oidc_hmac_secret()
    if not cfg.dev_token_enabled or not secret:
        raise HTTPException(status_code=403, detail="Dev token endpoint is disabled in OIDC JWKS mode")
    now = datetime.now(UTC)
    sub = f"dev:{body.email.strip().lower()}"
    token = jwt.encode(
        {
            "sub": sub,
            "email": body.email.strip().lower(),
            "name": body.display_name.strip(),
            "iss": cfg.oidc_issuer,
            "aud": cfg.oidc_audience,
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(hours=24)).timestamp()),
        },
        secret,
        algorithm="HS256",
    )
    return {"access_token": token, "token_type": "bearer"}
