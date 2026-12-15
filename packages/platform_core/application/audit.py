"""Bind audit decisions to the authenticated principal."""

from collections.abc import Mapping
from typing import Any
from uuid import uuid4

from packages.platform_core.domain.audit import AuditEvent, AuditOutcome
from packages.platform_core.domain.ports import AuditRepository
from packages.platform_core.domain.tenancy import TenantContext


def audit(
    repository: AuditRepository | None,
    ctx: TenantContext,
    action: str,
    resource_type: str,
    resource_id: str,
    *,
    metadata: Mapping[str, Any] | None = None,
    outcome: AuditOutcome = AuditOutcome.ALLOW,
) -> None:
    if repository is None:
        return
    event = AuditEvent(
        audit_id=f"aud_{uuid4().hex[:20]}", tenant_id=ctx.tenant_id, principal_id=ctx.principal_id,
        action=action, resource_type=resource_type, resource_id=resource_id,
        outcome=outcome, metadata=dict(metadata or {}),
    )
    repository.append(ctx, event)
