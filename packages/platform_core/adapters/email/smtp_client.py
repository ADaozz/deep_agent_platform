"""Native SMTP email adapter (isolated external I/O; zero DB/FastAPI imports)."""

from __future__ import annotations

import smtplib
import ssl
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from email.message import EmailMessage
from email.utils import make_msgid
from typing import Any
from urllib.parse import urlparse

from packages.platform_core.domain.network_policy import validate_outbound_smtp_url


def _parse_smtp_endpoint(endpoint_url: str) -> tuple[str, str, int]:
    validated = validate_outbound_smtp_url(endpoint_url, require_resolution=True)
    parsed = urlparse(validated)
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").strip()
    port = parsed.port or (465 if scheme == "smtps" else 587)
    return scheme, host, port


def _redact(text: str, secret: str) -> str:
    if secret and secret in text:
        return text.replace(secret, "***")
    return text


@contextmanager
def _open_smtp(
    scheme: str, host: str, port: int, *, username: str, password: str, timeout: float,
) -> Iterator[smtplib.SMTP]:
    ctx = ssl.create_default_context()
    server = (
        smtplib.SMTP_SSL(host, port, timeout=timeout, context=ctx)
        if scheme == "smtps" else smtplib.SMTP(host, port, timeout=timeout)
    )
    with server:
        if scheme == "smtp":
            server.ehlo()
            if not server.has_extn("starttls"):
                raise RuntimeError("SMTP 服务不支持 STARTTLS")
            server.starttls(context=ctx)
            server.ehlo()
        server.login(username, password)
        yield server


def verify_smtp_connection(
    endpoint_url: str,
    *,
    username: str,
    password: str,
    timeout: float = 15.0,
) -> dict[str, Any]:
    """Authenticate against the configured SMTP server and confirm live reachability."""
    clean_user = (username or "").strip()
    clean_pass = (password or "").strip()
    if not clean_user or not clean_pass:
        raise ValueError("SMTP 连接器缺少发件邮箱账号（username）或授权码（password）")
    scheme, host, port = _parse_smtp_endpoint(endpoint_url)
    try:
        with _open_smtp(scheme, host, port, username=clean_user, password=clean_pass, timeout=timeout) as server:
            code, _ = server.noop()
            return {"ok": code == 250, "host": host, "port": port, "scheme": scheme, "account": clean_user}
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(_redact(f"SMTP 连接认证失败 ({host}:{port}): {exc}", clean_pass)) from None


def send_smtp_email(
    endpoint_url: str,
    *,
    username: str,
    password: str,
    to: Sequence[str],
    subject: str,
    body: str,
    cc: Sequence[str] = (),
    html: str | None = None,
    timeout: float = 20.0,
) -> dict[str, Any]:
    """Send a UTF-8 email via SMTP_SSL or STARTTLS and return a structured delivery receipt."""
    clean_user = (username or "").strip()
    clean_pass = (password or "").strip()
    if not clean_user or not clean_pass:
        raise ValueError("SMTP 连接器缺少发件邮箱账号（username）或授权码（password）")
    recipients = [r.strip() for r in to if isinstance(r, str) and r.strip()]
    if not recipients:
        recipients = [clean_user]
    cc_list = [r.strip() for r in cc if isinstance(r, str) and r.strip()]

    scheme, host, port = _parse_smtp_endpoint(endpoint_url)
    msg = EmailMessage()
    msg_id = make_msgid(domain=clean_user.partition("@")[2] or None)
    msg["Message-ID"] = msg_id
    msg["From"] = clean_user
    msg["To"] = ", ".join(recipients)
    if cc_list:
        msg["Cc"] = ", ".join(cc_list)
    msg["Subject"] = (subject or "Deep Agent 通知").strip()
    msg.set_content(body or "")
    if html:
        msg.add_alternative(html, subtype="html")

    try:
        with _open_smtp(scheme, host, port, username=clean_user, password=clean_pass, timeout=timeout) as server:
            refused = server.send_message(msg, from_addr=clean_user, to_addrs=[*recipients, *cc_list])
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(_redact(f"SMTP 邮件发送失败 ({host}:{port}): {exc}", clean_pass)) from None

    if refused:
        raise RuntimeError(f"部分收件人被 SMTP 服务器拒收: {', '.join(refused.keys())}")
    return {
        "ok": True,
        "message_id": msg_id,
        "from": clean_user,
        "to": recipients,
        "cc": cc_list,
        "subject": msg["Subject"],
        "server": f"{scheme}://{host}:{port}",
    }
