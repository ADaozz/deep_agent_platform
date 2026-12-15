"""Actions requiring a specific workspace user's attention."""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol

from packages.platform_core.domain.tenancy import TenantContext


@dataclass(frozen=True)
class AttentionItem:
    item_id: str
    tenant_id: str
    principal_id: str
    kind: Literal["run_failed", "human_input", "approval", "connector_auth"]
    subject: str
    updated_at: datetime
    target: dict[str, str]

    @property
    def dismissible(self) -> bool:
        return self.kind == "run_failed"


class AttentionInbox(Protocol):
    def pending(self, ctx: TenantContext) -> list[AttentionItem]: ...
    def dismiss_failure(self, ctx: TenantContext, run_id: str) -> bool: ...
