"""SSRF-safe external notification dispatcher for workflow human_review channels (Webhook / DingTalk / Feishu)."""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Mapping, Sequence
from typing import Any
from urllib.parse import urlparse

import httpx


def _validate_public_webhook_url(raw_url: str) -> str:
    url = (raw_url or "").strip()
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("Webhook 地址必须为有效的 http:// 或 https:// URL")
    host = parsed.hostname.strip().lower()
    if host in {"localhost", "localhost.localdomain", "metadata.google.internal"}:
        raise ValueError(f"Webhook 地址禁止访问本机或元数据域名: {host}")
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ValueError(f"无法解析 Webhook 主机名 {host}: {exc}") from exc
    for _fam, _type, _proto, _canon, sockaddr in infos:
        ip = ipaddress.ip_address(sockaddr[0])
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
        ):
            raise ValueError(f"Webhook 地址禁止访问内网或回环地址 ({ip})")
    return url


def build_webhook_payload(
    url: str,
    *,
    title: str,
    message: str,
    workflow_run_id: str,
    node_id: str,
    recipients: Sequence[str] = (),
    attachments: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    host = (urlparse(url).hostname or "").lower()
    att_lines = [
        f"- {a.get('filename') or a.get('file_id')}"
        for a in attachments
        if isinstance(a, Mapping) and (a.get("filename") or a.get("file_id"))
    ]
    full_md = message.strip()
    if att_lines:
        full_md = f"{full_md}\n\n**附件**\n" + "\n".join(att_lines)
    if "dingtalk.com" in host:
        at_mobiles = [r for r in recipients if r.isdigit() and len(r) >= 7]
        return {
            "msgtype": "markdown",
            "markdown": {"title": title[:120], "text": f"### {title}\n\n{full_md}"},
            "at": {"atMobiles": at_mobiles, "isAtAll": False},
        }
    if "feishu.cn" in host or "larksuite.com" in host:
        return {
            "msg_type": "text",
            "content": {"text": f"{title}\n\n{full_md}"},
        }
    return {
        "event": "workflow.human_review.requested",
        "workflow_run_id": workflow_run_id,
        "node_id": node_id,
        "title": title,
        "message": message,
        "recipients": list(recipients),
        "attachments": [dict(a) for a in attachments if isinstance(a, Mapping)],
    }


def dispatch_webhook_notification(
    raw_url: str,
    *,
    title: str,
    message: str,
    workflow_run_id: str,
    node_id: str,
    recipients: Sequence[str] = (),
    attachments: Sequence[Mapping[str, Any]] = (),
    timeout_seconds: float = 10.0,
) -> dict[str, Any]:
    url = _validate_public_webhook_url(raw_url)
    payload = build_webhook_payload(
        url,
        title=title,
        message=message,
        workflow_run_id=workflow_run_id,
        node_id=node_id,
        recipients=recipients,
        attachments=attachments,
    )
    with httpx.Client(timeout=timeout_seconds, trust_env=False, follow_redirects=False) as client:
        resp = client.post(url, json=payload)
        resp.raise_for_status()
        return {"status_code": resp.status_code, "body": resp.text[:300]}
