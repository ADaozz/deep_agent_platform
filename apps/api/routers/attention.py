"""User-facing attention summaries and navigation targets."""

from typing import Any

from fastapi import APIRouter, HTTPException, Response

from apps.api.dependencies import ContainerDep, TenantCtxDep
from packages.platform_core.domain.attention import AttentionItem
from packages.platform_core.domain.identity import ResourceNotFoundError

router = APIRouter()


def _present(item: AttentionItem) -> dict[str, Any]:
    target = item.target
    if item.kind == "run_failed":
        summary = "任务未完成，需要核对后重试"
    elif item.kind == "connector_auth":
        summary = f"授权已失效：请重新连接 {item.subject}"
    elif "workflow_id" in target:
        target = {**target, "conversation_title": item.subject}
        summary = ("流程等待确认：" if item.kind == "approval" else "流程需要补充信息：") + item.subject
    else:
        summary = f"需要补充信息：{item.subject}" if item.subject else "需要你补充信息以继续任务"
    return {
        **target, "item_id": item.item_id, "kind": item.kind, "tenant_id": item.tenant_id,
        "summary": summary, "dismissible": item.dismissible, "updated_at": item.updated_at.isoformat(),
    }


@router.get("/attention")
def list_attention_items(ctx: TenantCtxDep, container: ContainerDep) -> list[dict[str, Any]]:
    """Aggregate persisted L3 items genuinely requiring this user's action (RLS-isolated, deduplicated).

    Rules:
    - Auto-recoverable states (e.g. CLEANUP_PENDING) NEVER appear in attention.
    - Dismissed failed runs are filtered in SQL via `runtime.attention_dismissals` BEFORE LIMIT so counts never drift.
    - Expired/errored connectors are surfaced ONLY when referenced by an active/blocked/recent failed run.
    """
    return [_present(item) for item in container.attention.pending(ctx)]


@router.post("/attention/{item_id:path}/dismiss", status_code=204)
def dismiss_attention_item(item_id: str, ctx: TenantCtxDep, container: ContainerDep) -> Response:
    """Persistently dismiss a dismissible L3 attention item (such as an acknowledged failed run)."""
    if not item_id.startswith("run:"):
        raise HTTPException(status_code=400, detail="Only failed run notifications can be dismissed")
    if not container.attention.dismiss_failure(ctx, item_id.removeprefix("run:")):
        raise ResourceNotFoundError("Failed run not found")
    return Response(status_code=204)
