"""Authoritative catalog of real, protocol-backed connector templates.

Only services directly supported by the platform's live transports (SMTP, Streamable HTTP MCP,
and sandboxed Stdio MCP) are listed here. Never add placeholder or mock marketplace entries.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class ConnectorCatalogTemplate:
    template_id: str
    slug: str
    display_name: str
    description: str
    category: str
    category_label: str
    brand_key: str
    source_badge: str
    transport: str
    endpoint_url: str
    auth_type: str
    endpoint_editable: bool = False
    endpoint_label: str = "服务地址"
    endpoint_placeholder: str = ""
    account_label: str = "账户备注"
    account_placeholder: str = ""
    credential_label: str = "访问令牌"
    credential_placeholder: str = ""
    requires_policy_note: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


CONNECTOR_CATALOG_TEMPLATES: tuple[ConnectorCatalogTemplate, ...] = (
    ConnectorCatalogTemplate(
        template_id="tpl_mail_163",
        slug="mail_163",
        display_name="网易邮箱 163",
        description="使用 163 SMTP 授权码发送提醒、审批通知与业务邮件",
        category="email",
        category_label="邮箱与通知",
        brand_key="netease_mail",
        source_badge="SMTP",
        transport="smtp",
        endpoint_url="smtps://smtp.163.com:465",
        auth_type="api_key",
        endpoint_editable=False,
        endpoint_label="SMTP 服务器",
        endpoint_placeholder="smtps://smtp.163.com:465",
        account_label="发件邮箱",
        account_placeholder="name@163.com",
        credential_label="SMTP 授权码",
        credential_placeholder="输入 163 邮箱授权码",
    ),
    ConnectorCatalogTemplate(
        template_id="tpl_mail_126",
        slug="mail_126",
        display_name="网易邮箱 126",
        description="使用 126 SMTP 授权码发送提醒、汇总与业务邮件",
        category="email",
        category_label="邮箱与通知",
        brand_key="netease_126",
        source_badge="SMTP",
        transport="smtp",
        endpoint_url="smtps://smtp.126.com:465",
        auth_type="api_key",
        endpoint_editable=False,
        endpoint_label="SMTP 服务器",
        endpoint_placeholder="smtps://smtp.126.com:465",
        account_label="发件邮箱",
        account_placeholder="name@126.com",
        credential_label="SMTP 授权码",
        credential_placeholder="输入 126 邮箱授权码",
    ),
    ConnectorCatalogTemplate(
        template_id="tpl_mail_qq",
        slug="mail_qq",
        display_name="QQ 邮箱",
        description="使用 QQ 邮箱 SMTP 授权码发送通知与报告邮件",
        category="email",
        category_label="邮箱与通知",
        brand_key="qq_mail",
        source_badge="SMTP",
        transport="smtp",
        endpoint_url="smtps://smtp.qq.com:465",
        auth_type="api_key",
        endpoint_editable=False,
        endpoint_label="SMTP 服务器",
        endpoint_placeholder="smtps://smtp.qq.com:465",
        account_label="发件邮箱",
        account_placeholder="123456@qq.com",
        credential_label="SMTP 授权码",
        credential_placeholder="输入 QQ 邮箱授权码",
    ),
    ConnectorCatalogTemplate(
        template_id="tpl_mail_smtp",
        slug="custom_smtp",
        display_name="自定义 SMTP 邮箱",
        description="连接企业邮箱、Gmail 或任意支持 SMTPS / STARTTLS 的邮件服务",
        category="email",
        category_label="邮箱与通知",
        brand_key="smtp",
        source_badge="协议",
        transport="smtp",
        endpoint_url="",
        auth_type="api_key",
        endpoint_editable=True,
        endpoint_label="SMTP 服务器",
        endpoint_placeholder="smtps://smtp.example.com:465",
        account_label="发件邮箱",
        account_placeholder="alice@company.com",
        credential_label="SMTP 授权码 / 密码",
        credential_placeholder="加密存入凭证保险库",
    ),
    ConnectorCatalogTemplate(
        template_id="tpl_parallel_web",
        slug="parallel_web",
        display_name="Parallel 联网检索",
        description="接入 Parallel 官方远程 MCP 服务，按需执行实时网页检索与摘要",
        category="search",
        category_label="联网与检索",
        brand_key="parallel",
        source_badge="MCP",
        transport="streamable_http",
        endpoint_url="https://mcp.parallel.ai/mcp",
        auth_type="bearer",
        endpoint_editable=True,
        endpoint_label="MCP 服务地址",
        endpoint_placeholder="https://mcp.parallel.ai/mcp",
        account_label="连接备注",
        account_placeholder="如：Parallel 生产密钥",
        credential_label="API Key / Bearer Token",
        credential_placeholder="输入 Parallel 访问密钥",
    ),
    ConnectorCatalogTemplate(
        template_id="tpl_http_mcp",
        slug="custom_http_mcp",
        display_name="远程 HTTP MCP",
        description="连接任意支持 Streamable HTTP 协议的外部 MCP 服务并自动发现工具",
        category="mcp",
        category_label="通用协议接入",
        brand_key="mcp_http",
        source_badge="MCP",
        transport="streamable_http",
        endpoint_url="",
        auth_type="bearer",
        endpoint_editable=True,
        endpoint_label="服务地址",
        endpoint_placeholder="https://mcp.example.com/mcp",
        account_label="账户备注",
        account_placeholder="如：个人账户 / 服务身份",
        credential_label="访问令牌 / API Key",
        credential_placeholder="加密存入凭证保险库",
    ),
    ConnectorCatalogTemplate(
        template_id="tpl_stdio_mcp",
        slug="custom_stdio_mcp",
        display_name="本地 Stdio MCP",
        description="在隔离 Worker 沙箱内通过标准输入输出运行本地 MCP 工具",
        category="mcp",
        category_label="通用协议接入",
        brand_key="mcp_stdio",
        source_badge="沙箱",
        transport="stdio",
        endpoint_url="",
        auth_type="none",
        endpoint_editable=True,
        endpoint_label="可执行命令",
        endpoint_placeholder="例如：mcp-server-filesystem",
        requires_policy_note="需组织安全策略允许 Stdio MCP，且仅在隔离 Worker 沙箱中执行",
    ),
)


def list_connector_catalog() -> list[dict[str, Any]]:
    return [tpl.to_dict() for tpl in CONNECTOR_CATALOG_TEMPLATES]
