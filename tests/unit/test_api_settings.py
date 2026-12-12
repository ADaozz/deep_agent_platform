import pytest
from pydantic import ValidationError

from apps.api.settings import PlatformSettings


def test_production_fails_closed_without_external_identity():
    with pytest.raises(ValidationError, match="JWKS"):
        PlatformSettings(_env_file=None, environment="production")
    with pytest.raises(ValidationError, match="asymmetric"):
        PlatformSettings(_env_file=None, environment="production", oidc_jwks_url="https://id.example/keys")
    settings = PlatformSettings(
        _env_file=None, environment="production", oidc_jwks_url="https://id.example/keys",
        oidc_algorithms="RS256", enable_dev_auth=True,
    )
    assert not settings.dev_token_enabled
