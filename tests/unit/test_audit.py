"""Common application audit boundary for all resource services."""

from unittest.mock import Mock

import pytest

from packages.platform_core.domain.audit import AuditOutcome
from packages.platform_core.domain.tenancy import TenantContext, TenantRole


@pytest.mark.parametrize("outcome", list(AuditOutcome))
def test_audit_events_bind_the_actor_and_copy_the_selected_metadata(outcome):
    from packages.platform_core.application.audit import audit

    ctx = TenantContext("t", "p", TenantRole.MEMBER)
    repo = Mock()
    details = {"version": 3}
    audit(repo, ctx, "credential.use", "credential", "key", outcome=outcome, metadata=details)
    details.clear()
    repo.append.assert_called_once()
    actual_ctx, event = repo.append.call_args.args
    assert actual_ctx is ctx
    assert (event.tenant_id, event.principal_id) == ("t", "p")
    assert (event.outcome, event.action, event.resource_type, event.resource_id) == (
        outcome, "credential.use", "credential", "key",
    )
    assert event.metadata == {"version": 3}
    audit(repo, ctx, "file.create", "file", "f")
    other = repo.append.call_args.args[1]
    assert other.outcome == AuditOutcome.ALLOW and other.metadata == {}
    assert other.audit_id.startswith("aud_") and other.audit_id != event.audit_id
    repo.append.side_effect = OSError()
    with pytest.raises(OSError):
        audit(repo, ctx, "file.create", "file", "f")
