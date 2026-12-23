"""Local email + password registration, login, rotating refresh cookies, rate limiting, and JWT revocation."""

from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from fastapi import APIRouter, Cookie, HTTPException, Request, Response
from pydantic import BaseModel, Field

from apps.api.dependencies import AuthenticatedSessionDep, ContainerDep
from apps.api.views import public_fields
from packages.platform_core.domain.identity import AuthenticationError, Principal

router = APIRouter()

_ACCESS_TOKEN_TTL_MINUTES = 60
_REFRESH_TOKEN_TTL_SECONDS = 7 * 24 * 3600
_REFRESH_COOKIE_NAME = "dap_refresh_token"
_LOGIN_WINDOW_SECONDS = 300
_LOGIN_MAX_ATTEMPTS_PER_ACCOUNT = 10
_LOGIN_MAX_ATTEMPTS_PER_IP = 60
_REGISTER_WINDOW_SECONDS = 600
_REGISTER_MAX_ATTEMPTS_PER_IP = 30


class RegisterRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=8, max_length=128)
    display_name: str = Field(min_length=1, max_length=80)


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=128)


class RefreshRequest(BaseModel):
    refresh_token: str | None = Field(default=None, min_length=16, max_length=256)


class LogoutRequest(BaseModel):
    refresh_token: str | None = Field(default=None, min_length=16, max_length=256)


def _client_ip(request: Request) -> str:
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def _hash_refresh_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _cookie_secure(request: Request, container: ContainerDep) -> bool:
    return container.settings.environment == "production" or request.url.scheme == "https"


def _set_refresh_cookie(request: Request, response: Response, container: ContainerDep, refresh_token: str) -> None:
    response.set_cookie(
        key=_REFRESH_COOKIE_NAME,
        value=refresh_token,
        max_age=_REFRESH_TOKEN_TTL_SECONDS,
        httponly=True,
        samesite="lax",
        secure=_cookie_secure(request, container),
        path="/api/v1/auth",
    )


def _clear_refresh_cookie(request: Request, response: Response, container: ContainerDep) -> None:
    response.delete_cookie(
        key=_REFRESH_COOKIE_NAME,
        httponly=True,
        samesite="lax",
        secure=_cookie_secure(request, container),
        path="/api/v1/auth",
    )


def _issue_access_token(container: ContainerDep, principal: Principal) -> str:
    cfg = container.settings
    secret = cfg.resolved_oidc_hmac_secret()
    if not secret:
        raise HTTPException(status_code=503, detail="Local password login is disabled in external OIDC JWKS mode")
    now = datetime.now(UTC)
    return jwt.encode(
        {
            "jti": f"tok_{uuid.uuid4().hex}",
            "sub": principal.oidc_subject,
            "email": principal.email,
            "name": principal.display_name,
            "iss": cfg.oidc_issuer,
            "aud": cfg.oidc_audience,
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(minutes=_ACCESS_TOKEN_TTL_MINUTES)).timestamp()),
        },
        secret,
        algorithm="HS256",
    )


def _issue_refresh_token(container: ContainerDep, principal: Principal) -> str:
    raw = f"rt_{secrets.token_urlsafe(36)}"
    digest = _hash_refresh_token(raw)
    container.redis.set_value(
        f"auth:refresh:{digest}",
        principal.principal_id,
        ttl_seconds=_REFRESH_TOKEN_TTL_SECONDS,
    )
    return raw


def _ensure_personal_space(container: ContainerDep, principal: Principal) -> None:
    if container.identity_service.list_spaces(principal):
        return
    slug = f"ws-{principal.principal_id[-8:].lower()}"
    container.tenancy_service.create_tenant(
        principal,
        name=f"{principal.display_name} 的个人空间",
        slug=slug,
    )


def _enforce_rate_limit(container: ContainerDep, key: str, *, limit: int, window_seconds: int, detail: str) -> None:
    count = container.redis.increment_with_ttl(key, ttl_seconds=window_seconds)
    if count > limit:
        raise HTTPException(status_code=429, detail=detail)


@router.post("/auth/register", status_code=201)
def register(body: RegisterRequest, request: Request, response: Response, container: ContainerDep) -> dict[str, Any]:
    ip = _client_ip(request)
    _enforce_rate_limit(
        container,
        f"auth:rl:reg:{ip}",
        limit=_REGISTER_MAX_ATTEMPTS_PER_IP,
        window_seconds=_REGISTER_WINDOW_SECONDS,
        detail="注册请求过于频繁，请稍后再试",
    )
    principal = container.identity_service.register_local(
        email=body.email,
        password=body.password,
        display_name=body.display_name,
    )
    _ensure_personal_space(container, principal)
    access_token = _issue_access_token(container, principal)
    refresh_token = _issue_refresh_token(container, principal)
    _set_refresh_cookie(request, response, container, refresh_token)
    return {
        "access_token": access_token,
        "token_type": "bearer",
        "expires_in": _ACCESS_TOKEN_TTL_MINUTES * 60,
        "principal": public_fields(principal, "principal_id email display_name"),
    }


@router.post("/auth/login")
def login(body: LoginRequest, request: Request, response: Response, container: ContainerDep) -> dict[str, Any]:
    ip = _client_ip(request)
    clean_email = body.email.strip().lower()
    acct_key = f"auth:rl:login:acct:{ip}:{hashlib.sha256(clean_email.encode('utf-8')).hexdigest()[:16]}"
    ip_key = f"auth:rl:login:ip:{ip}"
    _enforce_rate_limit(
        container,
        ip_key,
        limit=_LOGIN_MAX_ATTEMPTS_PER_IP,
        window_seconds=_LOGIN_WINDOW_SECONDS,
        detail="登录尝试过于频繁，请 5 分钟后再试",
    )
    # Check per-account failed attempt threshold before verifying password
    current_acct = container.redis.get_value(acct_key)
    if current_acct and int(current_acct) >= _LOGIN_MAX_ATTEMPTS_PER_ACCOUNT:
        raise HTTPException(status_code=429, detail="登录失败次数过多，请 5 分钟后再试")

    try:
        principal = container.identity_service.authenticate_local(
            email=body.email,
            password=body.password,
        )
    except AuthenticationError:
        container.redis.increment_with_ttl(acct_key, ttl_seconds=_LOGIN_WINDOW_SECONDS)
        raise

    container.redis.delete_value(acct_key)
    _ensure_personal_space(container, principal)
    access_token = _issue_access_token(container, principal)
    refresh_token = _issue_refresh_token(container, principal)
    _set_refresh_cookie(request, response, container, refresh_token)
    return {
        "access_token": access_token,
        "token_type": "bearer",
        "expires_in": _ACCESS_TOKEN_TTL_MINUTES * 60,
        "principal": public_fields(principal, "principal_id email display_name"),
    }


@router.post("/auth/refresh")
def refresh(
    request: Request,
    response: Response,
    container: ContainerDep,
    body: RefreshRequest | None = None,
    dap_refresh_token: str | None = Cookie(default=None),
) -> dict[str, Any]:
    raw_rt = (dap_refresh_token or (body.refresh_token if body else None) or "").strip()
    if not raw_rt:
        _clear_refresh_cookie(request, response, container)
        raise AuthenticationError("Missing refresh token")

    digest = _hash_refresh_token(raw_rt)
    principal_id = container.redis.pop_value(f"auth:refresh:{digest}")
    if not principal_id:
        _clear_refresh_cookie(request, response, container)
        raise AuthenticationError("Invalid or expired refresh token")

    principal = container.identity_service.get_by_id(principal_id)
    if principal is None or not principal.is_active:
        _clear_refresh_cookie(request, response, container)
        raise AuthenticationError("Principal account is inactive")

    _ensure_personal_space(container, principal)
    access_token = _issue_access_token(container, principal)
    next_rt = _issue_refresh_token(container, principal)
    _set_refresh_cookie(request, response, container, next_rt)
    return {
        "access_token": access_token,
        "token_type": "bearer",
        "expires_in": _ACCESS_TOKEN_TTL_MINUTES * 60,
        "principal": public_fields(principal, "principal_id email display_name"),
    }


@router.post("/auth/logout", status_code=204)
def logout(
    auth_session: AuthenticatedSessionDep,
    request: Request,
    response: Response,
    container: ContainerDep,
    body: LogoutRequest | None = None,
    dap_refresh_token: str | None = Cookie(default=None),
) -> Response:
    _principal, claims = auth_session
    jti = claims.raw_claims.get("jti")
    exp = claims.raw_claims.get("exp")
    if isinstance(jti, str) and jti:
        now_ts = int(datetime.now(UTC).timestamp())
        ttl = max(60, int(exp) - now_ts) if isinstance(exp, (int, float)) else _ACCESS_TOKEN_TTL_MINUTES * 60
        container.redis.set_value(f"auth:revoked:{jti}", "1", ttl_seconds=ttl)

    raw_rt = (dap_refresh_token or (body.refresh_token if body else None) or "").strip()
    if raw_rt:
        container.redis.delete_value(f"auth:refresh:{_hash_refresh_token(raw_rt)}")
    _clear_refresh_cookie(request, response, container)
    response.status_code = 204
    return response
