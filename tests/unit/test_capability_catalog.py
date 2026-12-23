"""Unit checks for real protocol-backed connector catalog templates."""

from __future__ import annotations

from packages.platform_core.domain.capability_catalog import (
    CONNECTOR_CATALOG_TEMPLATES,
    list_connector_catalog,
)
from packages.platform_core.domain.connectors import ConnectorAuthType, ConnectorTransport


def test_connector_catalog_templates_are_unique_and_protocol_valid() -> None:
    items = list_connector_catalog()
    assert len(items) == len(CONNECTOR_CATALOG_TEMPLATES)
    assert len({t["template_id"] for t in items}) == len(items)
    assert len({t["slug"] for t in items}) == len(items)

    valid_transports = {t.value for t in ConnectorTransport}
    valid_auth_types = {a.value for a in ConnectorAuthType}
    for tpl in items:
        assert tpl["transport"] in valid_transports
        assert tpl["auth_type"] in valid_auth_types
        assert tpl["display_name"].strip()
        assert tpl["description"].strip()
        assert tpl["category"].strip()
        assert tpl["category_label"].strip()
        if not tpl["endpoint_editable"]:
            assert tpl["endpoint_url"].strip()
        if tpl["transport"] == "smtp" and tpl["endpoint_url"]:
            assert tpl["endpoint_url"].startswith(("smtp://", "smtps://"))
        if tpl["transport"] == "streamable_http" and tpl["endpoint_url"]:
            assert tpl["endpoint_url"].startswith("https://")
