"""Application orchestration & real-time notification fan-out for the global Attention Center."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import structlog

from packages.platform_core.application.audit import audit
from packages.platform_core.domain.attention import (
    ActivityOverview,
    AttentionRepository,
    BlockingAttentionItem,
)
from packages.platform_core.domain.ports import AuditRepository, RunEventBusPort
from packages.platform_core.domain.tenancy import TenantContext

logger = structlog.get_logger(__name__)


def serialize_blocking_item(item: BlockingAttentionItem, *, viewer_principal_id: str | None = None) -> dict[str, Any]:
    meta = dict(item.metadata) if item.metadata else {}
    legacy_item_id = str(meta.get("legacy_item_id") or item.id)
    subject = str(meta.get("legacy_subject") or item.title or "")

    # Preserve legacy /api/v1/attention keys for backward compatibility alongside rich Attention Center fields.
    if item.type == "execution_failed":
        summary = "任务未完成，需要核对后重试"
    elif item.type == "connector_auth":
        summary = f"授权已失效：请重新连接 {subject or item.title}"
    elif item.workflow_id:
        summary = ("流程等待确认：" if item.type == "human_approval" else "流程需要补充信息：") + (subject or item.title)
    else:
        summary = f"需要补充信息：{subject}" if subject else item.description or "需要你补充信息以继续任务"

    payload: dict[str, Any] = {
        "id": item.id,
        "item_id": legacy_item_id,
        "dedup_key": item.dedup_key,
        "kind": item.legacy_kind,
        "type": item.type,
        "reason_code": item.reason_code,
        "title": item.title,
        "description": item.description,
        "summary": summary,
        "severity": item.severity,
        "status": item.status,
        "version": item.version,
        "dismissible": item.dismissible,
        "tenant_id": item.tenant_id,
        "org_id": item.org_id,
        "org_name": item.org_name,
        "is_personal": item.is_personal,
        "project_id": item.project_id,
        "project_name": item.project_name,
        "group_id": item.group_id,
        "group_name": item.group_name,
        "agent_id": item.agent_id,
        "agent_name": item.agent_name,
        "session_id": item.session_id,
        "session_title": item.session_title,
        "branch_id": item.branch_id,
        "branch_name": item.branch_name,
        "run_id": item.run_id,
        "workflow_id": item.workflow_id,
        "workflow_name": item.workflow_name,
        "workflow_run_id": item.workflow_run_id,
        "node_id": item.node_id,
        "node_title": item.node_title,
        "interaction_id": item.interaction_id,
        "installation_id": item.installation_id,
        "assignee_id": item.assignee_id or viewer_principal_id,
        "assignee_name": item.assignee_name,
        "visibility_scope": item.visibility_scope,
        "created_at": item.created_at.isoformat(),
        "updated_at": item.updated_at.isoformat(),
        "resolved_at": item.resolved_at.isoformat() if item.resolved_at else None,
    }
    if item.session_id:
        payload["conversation_id"] = item.session_id
    if item.session_title or item.workflow_id:
        payload["conversation_title"] = item.session_title or item.workflow_name or item.title
    return payload


def serialize_activity_overview(overview: ActivityOverview) -> dict[str, Any]:
    return {
        "window_hours": overview.window_hours,
        "active_group_count": overview.active_group_count,
        "session_run_count": overview.session_run_count,
        "workflow_run_count": overview.workflow_run_count,
        "new_deliverable_count": overview.new_deliverable_count,
        "generated_at": (overview.generated_at or datetime.now(UTC)).isoformat(),
        "groups": [
            {
                "group_id": g.group_id,
                "group_name": g.group_name,
                "org_id": g.org_id,
                "org_name": g.org_name,
                "project_id": g.project_id,
                "project_name": g.project_name,
                "session_run_count": g.session_run_count,
                "workflow_run_count": g.workflow_run_count,
                "active_agent_count": g.active_agent_count,
                "new_file_count": g.new_file_count,
                "recent_deliverables": [
                    {
                        "artifact_id": d.artifact_id,
                        "filename": d.filename,
                        "content_type": d.content_type,
                        "created_at": d.created_at.isoformat(),
                    }
                    for d in g.recent_deliverables
                ],
                "latest_sender_name": g.latest_sender_name,
                "latest_message_excerpt": g.latest_message_excerpt,
                "last_activity_at": g.last_activity_at.isoformat() if g.last_activity_at else None,
            }
            for g in overview.groups
        ],
        "recent_items": [
            {
                "kind": item.kind,
                "id": item.id,
                "title": item.title,
                "org_name": item.org_name,
                "project_id": item.project_id,
                "project_name": item.project_name,
                "status": item.status,
                "updated_at": item.updated_at.isoformat(),
                "conversation_id": item.conversation_id,
                "branch_id": item.branch_id,
                "workflow_id": item.workflow_id,
                "workflow_run_id": item.workflow_run_id,
            }
            for item in overview.recent_items
        ],
    }


class AttentionService:
    """Coordinates persistent blocking attention items, activity queries, and real-time SSE fan-out."""

    def __init__(
        self,
        *,
        repo: AttentionRepository,
        event_bus: RunEventBusPort | None = None,
        audits: AuditRepository | None = None,
    ) -> None:
        self._repo = repo
        self._bus = event_bus
        self._audits = audits

    def list_items(self, ctx: TenantContext) -> list[BlockingAttentionItem]:
        items, _ = self._repo.sync_and_list_open(ctx, record_events=False)
        return items

    def count(self, ctx: TenantContext) -> int:
        return self._repo.count_open(ctx)

    def activity_overview(self, ctx: TenantContext, *, window_hours: int = 24) -> ActivityOverview:
        return self._repo.activity_overview(ctx, window_hours=window_hours)

    def dismiss(self, ctx: TenantContext, item_id_or_key: str) -> bool:
        dismissed = self._repo.dismiss_item(ctx, item_id_or_key)
        if dismissed:
            if self._audits is not None:
                audit(self._audits, ctx, "attention.dismiss", "attention_item", item_id_or_key)
            self._publish(
                ctx.tenant_id,
                principal_id=ctx.principal_id,
                event_type="attention.resolved",
                payload={"item_id": item_id_or_key, "reason": "dismissed"},
            )
        return dismissed

    def transfer(self, ctx: TenantContext, item_id: str, new_assignee_id: str) -> BlockingAttentionItem:
        updated = self._repo.transfer_assignee(ctx, item_id, new_assignee_id)
        if self._audits is not None:
            audit(
                self._audits,
                ctx,
                "attention.transfer",
                "attention_item",
                item_id,
                metadata={"assignee_id": new_assignee_id},
            )
        serialized = serialize_blocking_item(updated)
        for target in sorted({ctx.principal_id, new_assignee_id, *updated.eligible_principal_ids}):
            self._publish(
                ctx.tenant_id,
                principal_id=target,
                event_type="attention.transferred",
                payload={"item": serialized},
            )
        return updated

    def notify_blocking_change(self, ctx: TenantContext, *, broadcast_tenant: bool = False) -> None:
        """Best-effort sync & real-time push triggered after blocking/resolution state transitions."""
        try:
            _, events = self._repo.sync_and_list_open(ctx, record_events=True)
            if events:
                self._fanout_delta_events(ctx, events)
            elif broadcast_tenant:
                self._publish(
                    ctx.tenant_id,
                    principal_id=None,
                    event_type="attention.reconcile",
                    payload={},
                )
        except Exception as exc:  # noqa: BLE001 - never fail primary workflow/agent/connector mutation
            logger.debug("attention.notify_blocking_failed", tenant_id=ctx.tenant_id, error=type(exc).__name__)

    def notify_activity_changed(self, ctx: TenantContext) -> None:
        """Broadcast lightweight cache invalidation for Dashboard Overview; never rings the bell."""
        self._publish(
            ctx.tenant_id,
            principal_id=None,
            event_type="activity.invalidated",
            payload={"timestamp": datetime.now(UTC).isoformat()},
        )

    def _fanout_delta_events(
        self,
        ctx: TenantContext,
        events: list[dict[str, Any]],
    ) -> None:
        if self._bus is None or not events:
            return
        for ev in events:
            item: BlockingAttentionItem = ev["item"]
            ev_type = str(ev["event_type"])
            if item.group_id and item.session_id:
                # SSE reloads the current authorized snapshot. Keep session metadata off the bus.
                if (item.tenant_id == ctx.tenant_id and item.visibility_scope == "assignee"
                        and item.assignee_id == ctx.principal_id):
                    self._publish(ctx.tenant_id, principal_id=ctx.principal_id, event_type=ev_type, payload={})
                continue
            payload = {"item": serialize_blocking_item(item, viewer_principal_id=ctx.principal_id)}
            if item.visibility_scope in {"group", "workflow_reviewers"}:
                self._publish(ctx.tenant_id, principal_id=None, event_type=ev_type, payload=payload)
            else:
                targets = set(item.eligible_principal_ids or ())
                if item.assignee_id:
                    targets.add(item.assignee_id)
                if not targets:
                    targets.add(ctx.principal_id)
                for target in targets:
                    self._publish(ctx.tenant_id, principal_id=target, event_type=ev_type, payload=payload)

    def _publish(
        self,
        tenant_id: str,
        *,
        principal_id: str | None,
        event_type: str,
        payload: dict[str, Any],
    ) -> None:
        if self._bus is None:
            return
        body = json.dumps(
            {
                "event_type": event_type,
                "tenant_id": tenant_id,
                "timestamp": datetime.now(UTC).isoformat(),
                **payload,
            },
            ensure_ascii=False,
        )
        try:
            self._bus.publish_attention_event(tenant_id, body, principal_id=principal_id)
        except ConnectionError:
            logger.debug("attention.pubsub_unavailable", tenant_id=tenant_id, event_type=event_type)
