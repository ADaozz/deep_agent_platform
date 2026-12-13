"""Centralized SSRF and outbound URL security policy for Models, Connectors, OAuth, and Git Skills."""

from __future__ import annotations

import ipaddress
import os
import socket
from urllib.parse import urlparse

from packages.platform_core.domain.identity import AuthorizationError

_BLOCKED_HOSTNAMES = frozenset(
    {
        "metadata.google.internal",
        "metadata.goog",
        "metadata",
        "instance-data",
        "169.254.169.254",
        "100.100.100.200",
    }
)


def _is_prod_env() -> bool:
    return os.getenv("DAP_ENVIRONMENT", "development").strip().lower() in {"prod", "production"}


def _allow_loopback() -> bool:
    raw = os.getenv("DAP_ALLOW_LOOPBACK_URLS")
    if raw is not None:
        return raw.strip().lower() in {"1", "true", "yes"}
    return not _is_prod_env()


def _allow_private_lan() -> bool:
    raw = os.getenv("DAP_ALLOW_PRIVATE_URLS")
    if raw is not None:
        return raw.strip().lower() in {"1", "true", "yes"}
    return False


def _allow_local_git_file() -> bool:
    raw = os.getenv("DAP_ALLOW_LOCAL_GIT_FILE")
    if raw is not None:
        return raw.strip().lower() in {"1", "true", "yes"}
    return not _is_prod_env()


def _check_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address, *, allow_loopback: bool, allow_private: bool) -> None:
    if ip.is_link_local or ip.is_multicast or ip.is_unspecified or ip.is_reserved:
        raise AuthorizationError(f"Blocked outbound target IP (link-local/metadata/reserved): {ip}")
    if ip.is_loopback:
        if not allow_loopback:
            raise AuthorizationError("Outbound loopback URLs are forbidden in this environment")
        return
    if ip.is_private and not allow_private:
        raise AuthorizationError("Outbound private-network URLs are forbidden (SSRF protection)")


def validate_outbound_http_url(
    url: str,
    *,
    purpose: str = "endpoint",
    allow_query: bool = False,
    require_resolution: bool = False,
) -> str:
    """Validate an outbound http(s) URL against SSRF, cloud metadata, and private IP ranges."""
    clean = (url or "").strip()
    parsed = urlparse(clean)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError(f"{purpose} must be a valid http(s) URL")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError(f"{purpose} must not contain embedded credentials")
    if parsed.fragment:
        raise ValueError(f"{purpose} must not contain URL fragments")
    if not allow_query and parsed.query:
        raise ValueError(f"{purpose} must not contain query parameters")

    host = parsed.hostname.strip().lower().rstrip(".")
    if host in _BLOCKED_HOSTNAMES or host.endswith(".internal"):
        raise AuthorizationError(f"Blocked outbound hostname (SSRF protection): {host}")

    allow_lb = _allow_loopback()
    allow_priv = _allow_private_lan()

    # Check literal IP first.
    try:
        literal_ip = ipaddress.ip_address(host)
    except ValueError:
        literal_ip = None

    if literal_ip is not None:
        _check_ip(literal_ip, allow_loopback=allow_lb, allow_private=allow_priv)
        return clean

    if host == "localhost":
        if not allow_lb:
            raise AuthorizationError("Outbound localhost URLs are forbidden in this environment")
        return clean

    # Resolve DNS to verify none of the A/AAAA records point to metadata/private/loopback ranges.
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        if require_resolution:
            raise AuthorizationError(f"Outbound hostname could not be resolved safely: {host}") from exc
        # Unresolvable hostnames cannot reach internal services; allow creation for offline validation / later DNS.
        return clean

    resolved_any = False
    for _family, _type, _proto, _canon, sockaddr in infos:
        addr_str = sockaddr[0]
        try:
            resolved_ip = ipaddress.ip_address(addr_str)
        except ValueError:
            continue
        resolved_any = True
        _check_ip(resolved_ip, allow_loopback=allow_lb, allow_private=allow_priv)
    if require_resolution and not resolved_any:
        raise AuthorizationError(f"Outbound hostname resolved to no usable IP addresses: {host}")
    return clean


def validate_git_repo_url(url: str) -> str:
    """Validate a Git skill repository URL (forbids file:// in production and enforces HTTP SSRF checks)."""
    clean = (url or "").strip()
    parsed = urlparse(clean)
    if parsed.scheme == "file":
        if not _allow_local_git_file():
            raise AuthorizationError("Local file:// Git repositories are disabled in production")
        if not parsed.path or ".." in parsed.path.split("/"):
            raise ValueError("Invalid local file:// Git repository path")
        return clean
    return validate_outbound_http_url(clean, purpose="Git repository URL", allow_query=False)
