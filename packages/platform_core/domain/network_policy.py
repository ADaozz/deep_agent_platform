"""Centralized SSRF and outbound URL security policy for Models, Connectors, OAuth, and Git Skills."""

from __future__ import annotations

import fnmatch
import ipaddress
import os
import socket
from collections.abc import Sequence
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


def host_matches_private_allowlist(
    host: str,
    resolved_ip: ipaddress.IPv4Address | ipaddress.IPv6Address | None,
    allowed_private_hosts: Sequence[str] | None,
) -> bool:
    """Extensible enterprise intranet allowlist check (hostname/glob or CIDR).

    Never overrides cloud metadata, link-local, multicast, unspecified, or reserved IP blocks.
    """
    if not allowed_private_hosts:
        return False
    clean_host = (host or "").strip().lower().rstrip(".")
    for raw in allowed_private_hosts:
        entry = str(raw or "").strip().lower()
        if not entry:
            continue
        if "/" in entry:
            if resolved_ip is None:
                continue
            try:
                net = ipaddress.ip_network(entry, strict=False)
                if resolved_ip in net:
                    return True
            except ValueError:
                continue
            continue
        try:
            entry_ip = ipaddress.ip_address(entry)
            if resolved_ip is not None and resolved_ip == entry_ip:
                return True
            continue
        except ValueError:
            pass
        entry_host = entry.lstrip(".").rstrip(".")
        if "*" in entry_host or "?" in entry_host:
            if fnmatch.fnmatch(clean_host, entry_host):
                return True
        elif clean_host == entry_host or clean_host.endswith(f".{entry_host}"):
            return True
    return False


def _check_ip(
    ip: ipaddress.IPv4Address | ipaddress.IPv6Address,
    *,
    allow_loopback: bool,
    allow_private: bool,
    host: str = "",
    allowed_private_hosts: Sequence[str] | None = None,
) -> None:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if ip.is_link_local or ip.is_multicast or ip.is_unspecified or ip.is_reserved:
        raise AuthorizationError(f"Blocked outbound target IP (link-local/metadata/reserved): {ip}")
    if ip.is_loopback:
        if not allow_loopback:
            raise AuthorizationError("Outbound loopback URLs are forbidden in this environment")
        return
    if ip.is_private:
        if allow_private or host_matches_private_allowlist(host, ip, allowed_private_hosts):
            return
        raise AuthorizationError("Outbound private-network URLs are forbidden (SSRF protection)")
    if not ip.is_global:
        raise AuthorizationError(f"Blocked non-public outbound target IP (SSRF protection): {ip}")


def validate_outbound_http_url(
    url: str,
    *,
    purpose: str = "endpoint",
    allow_query: bool = False,
    require_resolution: bool = False,
    allowed_private_hosts: Sequence[str] | None = None,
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
        _check_ip(
            literal_ip,
            allow_loopback=allow_lb,
            allow_private=allow_priv,
            host=host,
            allowed_private_hosts=allowed_private_hosts,
        )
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
        _check_ip(
            resolved_ip,
            allow_loopback=allow_lb,
            allow_private=allow_priv,
            host=host,
            allowed_private_hosts=allowed_private_hosts,
        )
    if require_resolution and not resolved_any:
        raise AuthorizationError(f"Outbound hostname resolved to no usable IP addresses: {host}")
    return clean


def validate_outbound_smtp_url(
    url: str,
    *,
    purpose: str = "SMTP endpoint",
    require_resolution: bool = False,
) -> str:
    """Validate an outbound smtp(s)://host[:port] URL against SSRF and private/metadata ranges."""
    clean = (url or "").strip()
    parsed = urlparse(clean)
    if parsed.scheme not in {"smtp", "smtps"} or not parsed.hostname:
        raise ValueError(f"{purpose} must be a valid smtp:// or smtps:// URL (e.g. smtps://smtp.163.com:465)")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError(f"{purpose} must not contain embedded credentials; store them in OpenBao instead")
    if parsed.query or parsed.fragment or (parsed.path and parsed.path != "/"):
        raise ValueError(f"{purpose} must only contain scheme, host, and optional port")
    port = parsed.port or (465 if parsed.scheme == "smtps" else 587)
    if port < 1 or port > 65535:
        raise ValueError(f"{purpose} port out of range: {port}")

    host = parsed.hostname.strip().lower().rstrip(".")
    if host in _BLOCKED_HOSTNAMES or host.endswith(".internal"):
        raise AuthorizationError(f"Blocked outbound SMTP hostname (SSRF protection): {host}")

    allow_lb = _allow_loopback()
    allow_priv = _allow_private_lan()
    try:
        literal_ip = ipaddress.ip_address(host)
    except ValueError:
        literal_ip = None

    if literal_ip is not None:
        _check_ip(literal_ip, allow_loopback=allow_lb, allow_private=allow_priv)
        return f"{parsed.scheme}://{host}:{port}"

    if host == "localhost":
        if not allow_lb:
            raise AuthorizationError("Outbound localhost SMTP URLs are forbidden in this environment")
        return f"{parsed.scheme}://{host}:{port}"

    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        if require_resolution:
            raise AuthorizationError(f"Outbound SMTP hostname could not be resolved safely: {host}") from exc
        return f"{parsed.scheme}://{host}:{port}"

    resolved_any = False
    for _family, _type, _proto, _canon, sockaddr in infos:
        try:
            resolved_ip = ipaddress.ip_address(sockaddr[0])
        except ValueError:
            continue
        resolved_any = True
        _check_ip(resolved_ip, allow_loopback=allow_lb, allow_private=allow_priv)
    if require_resolution and not resolved_any:
        raise AuthorizationError(f"Outbound SMTP hostname resolved to no usable IP addresses: {host}")
    return f"{parsed.scheme}://{host}:{port}"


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
