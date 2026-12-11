"""OIDC / JWT bearer token verifier implementing TokenVerifierPort."""

from __future__ import annotations

from typing import Any

import jwt
from jwt import PyJWKClient

from packages.platform_core.domain.identity import AuthClaims, AuthenticationError


class OIDCTokenVerifier:
    """Verifies OIDC JWTs via JWKS (Keycloak / OIDC IdP) or explicit signing key (local/CI)."""

    def __init__(
        self,
        *,
        issuer: str,
        audience: str | None = None,
        jwks_url: str | None = None,
        hmac_secret: str | None = None,
        public_key_pem: str | None = None,
        algorithms: tuple[str, ...] = ("RS256",),
    ) -> None:
        if not jwks_url and not hmac_secret and not public_key_pem:
            raise ValueError("OIDCTokenVerifier requires jwks_url, public_key_pem, or hmac_secret")
        self._issuer = issuer
        self._audience = audience
        self._jwks_client = PyJWKClient(jwks_url) if jwks_url else None
        self._hmac_secret = hmac_secret
        self._public_key_pem = public_key_pem
        self._algorithms = list(algorithms)

    def _resolve_key(self, token: str) -> Any:
        if self._jwks_client is not None:
            return self._jwks_client.get_signing_key_from_jwt(token).key
        if self._public_key_pem is not None:
            return self._public_key_pem
        return self._hmac_secret

    def verify_bearer_token(self, token: str) -> AuthClaims:
        try:
            key = self._resolve_key(token)
            options = {"verify_aud": self._audience is not None}
            decoded: dict[str, Any] = jwt.decode(
                token,
                key=key,
                algorithms=self._algorithms,
                issuer=self._issuer,
                audience=self._audience,
                options=options,
            )
        except jwt.PyJWTError as exc:
            raise AuthenticationError(f"Invalid OIDC token: {exc}") from exc

        subject = str(decoded.get("sub") or "").strip()
        if not subject:
            raise AuthenticationError("OIDC token missing required 'sub' claim")
        email = str(decoded.get("email") or f"{subject}@local.invalid").strip()
        display_name = str(decoded.get("name") or decoded.get("preferred_username") or email).strip()
        return AuthClaims(
            subject=subject,
            email=email,
            display_name=display_name,
            issuer=str(decoded.get("iss") or self._issuer),
            audience=str(decoded.get("aud")) if decoded.get("aud") else None,
            raw_claims=decoded,
        )
