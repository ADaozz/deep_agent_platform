"""REST API router for Sprint F4 Dots-style Group Collaboration."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from apps.api.dependencies import ContainerDep, TenantCtxDep
from packages.platform_core.domain.groups import GroupAgentRecord, GroupMemberRecord, GroupRecord, GroupTaskRecord

router = APIRouter(prefix="/api/v1/groups", tags=["groups"])


def _group_dto(g: GroupRecord) -> dict[str, Any]:
    return {
        "group_id": g.group_id,
        "tenant_id": g.tenant_id,
        "workspace_id": g.workspace_id,
        "scope": g.scope,
        "project_id": g.project_id,
        "conversation_id": g.conversation_id,
        "default_branch_id": g.default_branch_id,
        "name": g.name,
        "description": g.description,
        "default_agent_id": g.default_agent_id,
        "knowledge_space_ids": g.knowledge_space_ids,
        "connector_ids": g.connector_ids,
        "max_collab_rounds": g.max_collab_rounds,
        "max_concurrency": g.max_concurrency,
        "max_delegation_depth": g.max_delegation_depth,
        "token_budget": g.token_budget,
        "archived": g.archived,
        "created_by": g.created_by,
        "created_at": g.created_at.isoformat(),
        "updated_at": g.updated_at.isoformat(),
    }


def _member_dto(m: GroupMemberRecord) -> dict[str, Any]:
    return {
        "group_id": m.group_id,
        "principal_id": m.principal_id,
        "role": m.role,
        "display_name": m.display_name,
        "email": m.email,
        "joined_at": m.joined_at.isoformat(),
    }


def _agent_dto(a: GroupAgentRecord) -> dict[str, Any]:
    return {
        "agent_id": a.agent_id,
        "group_id": a.group_id,
        "name": a.name,
        "avatar": a.avatar,
        "role_description": a.role_description,
        "model_id": a.model_id,
        "skill_ids": a.skill_ids,
        "connector_ids": a.connector_ids,
        "knowledge_space_ids": a.knowledge_space_ids,
        "max_tokens": a.max_tokens,
        "is_default": a.is_default,
        "enabled": a.enabled,
        "created_at": a.created_at.isoformat(),
        "updated_at": a.updated_at.isoformat(),
    }


def _task_dto(t: GroupTaskRecord) -> dict[str, Any]:
    return {
        "task_id": t.task_id,
        "group_id": t.group_id,
        "trigger_message_id": t.trigger_message_id,
        "initiator_principal_id": t.initiator_principal_id,
        "owner_agent_id": t.owner_agent_id,
        "parent_task_id": t.parent_task_id,
        "status": t.status,
        "round_count": t.round_count,
        "delegation_depth": t.delegation_depth,
        "max_rounds": t.max_rounds,
        "max_depth": t.max_depth,
        "run_id": t.run_id,
        "error_message": t.error_message,
        "created_at": t.created_at.isoformat(),
        "updated_at": t.updated_at.isoformat(),
    }


class CreateGroupBody(BaseModel):
    name: str
    workspace_id: str | None = None
    scope: str | None = None
    project_id: str | None = None
    description: str = ""
    member_principal_ids: list[str] = Field(default_factory=list)
    knowledge_space_ids: list[str] = Field(default_factory=list)
    connector_ids: list[str] = Field(default_factory=list)
    max_collab_rounds: int = 4
    max_concurrency: int = 2
    max_delegation_depth: int = 2
    token_budget: int = 120000


class UpdateGroupBody(BaseModel):
    name: str | None = None
    description: str | None = None
    default_agent_id: str | None = None
    knowledge_space_ids: list[str] | None = None
    connector_ids: list[str] | None = None
    max_collab_rounds: int | None = None
    max_concurrency: int | None = None
    max_delegation_depth: int | None = None
    token_budget: int | None = None
    archived: bool | None = None


class InviteMemberBody(BaseModel):
    principal_id: str
    role: str = "member"


class CreateGroupAgentBody(BaseModel):
    name: str
    avatar: str = "bot"
    role_description: str = ""
    model_id: str = "default"
    skill_ids: list[str] = Field(default_factory=list)
    connector_ids: list[str] = Field(default_factory=list)
    knowledge_space_ids: list[str] = Field(default_factory=list)
    max_tokens: int = 60000
    is_default: bool = False


class UpdateGroupAgentBody(BaseModel):
    name: str | None = None
    avatar: str | None = None
    role_description: str | None = None
    model_id: str | None = None
    skill_ids: list[str] | None = None
    connector_ids: list[str] | None = None
    knowledge_space_ids: list[str] | None = None
    max_tokens: int | None = None
    is_default: bool | None = None
    enabled: bool | None = None


class PostGroupMessageBody(BaseModel):
    content: str = ""
    reply_to_node_id: str | None = None
    attachment_ids: list[str] = Field(default_factory=list)
    trigger_agents: bool = True


class DelegateGroupBody(BaseModel):
    target_agent_id: str
    instruction: str
    parent_task_id: str | None = None


class ReactionBody(BaseModel):
    emoji: str
    action: Literal["add", "remove", "toggle"] = "toggle"


@router.get("/presets")
def list_group_presets(ctx: TenantCtxDep, container: ContainerDep) -> dict[str, Any]:
    del ctx
    return container.group_service.list_presets()


@router.get("")
def list_groups(
    ctx: TenantCtxDep,
    container: ContainerDep,
    include_archived: bool = False,
    project_id: str | None = None,
    scope: str | None = None,
) -> list[dict[str, Any]]:
    items = container.group_service.list_group_summaries(
        ctx, include_archived=include_archived, project_id=project_id, scope=scope
    )
    return [
        {
            **_group_dto(item["group"]),
            "project_name": item.get("project_name"),
            "linked_project_ids": item.get("linked_project_ids", []),
            "linked_project_names": item.get("linked_project_names", []),
            "execution_source_summary": item.get("execution_source_summary"),
            "agent_count": item["agent_count"],
            "member_count": item["member_count"],
            "last_message_preview": item["last_message_preview"],
            "last_message_sender": item["last_message_sender"],
            "last_activity_at": item["last_activity_at"],
            "running_agent_count": item["running_agent_count"],
            "waiting_action_count": item["waiting_action_count"],
        }
        for item in items
    ]


@router.post("", status_code=201)
def create_group(body: CreateGroupBody, ctx: TenantCtxDep, container: ContainerDep) -> dict[str, Any]:
    g = container.group_service.create_group(
        ctx,
        name=body.name,
        workspace_id=body.workspace_id,
        scope=body.scope,
        project_id=body.project_id,
        description=body.description,
        member_principal_ids=body.member_principal_ids,
        knowledge_space_ids=body.knowledge_space_ids,
        connector_ids=body.connector_ids,
        max_collab_rounds=body.max_collab_rounds,
        max_concurrency=body.max_concurrency,
        max_delegation_depth=body.max_delegation_depth,
        token_budget=body.token_budget,
    )
    return _group_dto(g)


@router.get("/{group_id}")
def get_group(group_id: str, ctx: TenantCtxDep, container: ContainerDep) -> dict[str, Any]:
    detail = container.group_service.get_group_detail(ctx, group_id)
    return {
        "group": _group_dto(detail["group"]),
        "members": [_member_dto(m) for m in detail["members"]],
        "agents": [_agent_dto(a) for a in detail["agents"]],
    }


@router.patch("/{group_id}")
def update_group(group_id: str, body: UpdateGroupBody, ctx: TenantCtxDep, container: ContainerDep) -> dict[str, Any]:
    g = container.group_service.update_group(ctx, group_id, **body.model_dump(exclude_unset=True))
    return _group_dto(g)


@router.post("/{group_id}/members", status_code=201)
def invite_member(group_id: str, body: InviteMemberBody, ctx: TenantCtxDep, container: ContainerDep) -> dict[str, Any]:
    m = container.group_service.invite_member(ctx, group_id, principal_id=body.principal_id, role=body.role)
    return _member_dto(m)


@router.delete("/{group_id}/members/{principal_id}", status_code=204)
def remove_member(group_id: str, principal_id: str, ctx: TenantCtxDep, container: ContainerDep) -> Response:
    if not container.group_service.remove_member(ctx, group_id, principal_id):
        raise HTTPException(status_code=404, detail="Member not found")
    return Response(status_code=204)


@router.post("/{group_id}/agents", status_code=201)
def add_agent(group_id: str, body: CreateGroupAgentBody, ctx: TenantCtxDep, container: ContainerDep) -> dict[str, Any]:
    a = container.group_service.add_agent(ctx, group_id, **body.model_dump())
    return _agent_dto(a)


@router.post("/{group_id}/presets/{team_id}", status_code=201)
def apply_team_preset(group_id: str, team_id: str, ctx: TenantCtxDep, container: ContainerDep) -> list[dict[str, Any]]:
    agents = container.group_service.apply_team_preset(ctx, group_id, team_id)
    return [_agent_dto(a) for a in agents]


@router.patch("/{group_id}/agents/{agent_id}")
def update_agent(
    group_id: str,
    agent_id: str,
    body: UpdateGroupAgentBody,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    a = container.group_service.update_agent(ctx, group_id, agent_id, **body.model_dump(exclude_unset=True))
    return _agent_dto(a)


@router.delete("/{group_id}/agents/{agent_id}", status_code=204)
def remove_agent(group_id: str, agent_id: str, ctx: TenantCtxDep, container: ContainerDep) -> Response:
    if not container.group_service.remove_agent(ctx, group_id, agent_id):
        raise HTTPException(status_code=404, detail="Agent not found")
    return Response(status_code=204)


@router.get("/{group_id}/messages")
def list_group_messages(group_id: str, ctx: TenantCtxDep, container: ContainerDep, limit: int = 200) -> list[dict[str, Any]]:
    return container.group_service.list_messages(ctx, group_id, limit=min(500, max(1, limit)))


@router.post("/{group_id}/messages", status_code=201)
def post_group_message(
    group_id: str,
    body: PostGroupMessageBody,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    return container.group_service.post_message(
        ctx,
        group_id,
        content=body.content,
        reply_to_node_id=body.reply_to_node_id,
        attachment_ids=body.attachment_ids,
        trigger_agents=body.trigger_agents,
    )


@router.post("/{group_id}/delegate", status_code=201)
def delegate_group_task(
    group_id: str,
    body: DelegateGroupBody,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    return container.group_service.delegate_to_agent(
        ctx,
        group_id,
        target_agent_id=body.target_agent_id,
        instruction=body.instruction,
        parent_task_id=body.parent_task_id,
    )


@router.post("/{group_id}/messages/{node_id}/reactions")
def set_message_reaction(
    group_id: str,
    node_id: str,
    body: ReactionBody,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    return container.group_service.set_reaction(
        ctx,
        group_id,
        node_id=node_id,
        emoji=body.emoji,
        action=body.action,
    )


@router.delete("/{group_id}/messages/{node_id}/reactions")
def remove_message_reaction(
    group_id: str,
    node_id: str,
    emoji: str,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    return container.group_service.set_reaction(
        ctx,
        group_id,
        node_id=node_id,
        emoji=emoji,
        action="remove",
    )


@router.get("/{group_id}/events")
def stream_group_events(group_id: str, ctx: TenantCtxDep, container: ContainerDep) -> StreamingResponse:
    container.group_service.get_group_detail(ctx, group_id)

    def _event_gen():
        yield "event: connected\ndata: {\"ok\": true}\n\n"
        for raw in container.event_bus.subscribe_run(ctx.tenant_id, f"group:{group_id}", poll_timeout=15.0):
            if raw is None:
                yield ": keepalive\n\n"
                continue
            yield f"data: {raw}\n\n"

    return StreamingResponse(
        _event_gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/{group_id}/tasks")
def list_group_tasks(
    group_id: str,
    response: Response,
    ctx: TenantCtxDep,
    container: ContainerDep,
    limit: int = 30,
    offset: int = 0,
) -> list[dict[str, Any]]:
    items, has_more = container.group_service.list_tasks_enriched(
        ctx, group_id, limit=min(100, max(1, limit)), offset=max(0, offset)
    )
    response.headers["X-Has-More"] = "true" if has_more else "false"
    return items


@router.get("/{group_id}/tasks/{task_id}/trace")
def get_group_task_trace(
    group_id: str,
    task_id: str,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    return container.group_service.get_task_trace(ctx, group_id, task_id)


@router.post("/{group_id}/tasks/stop")
def stop_group_tasks(group_id: str, ctx: TenantCtxDep, container: ContainerDep) -> list[dict[str, Any]]:
    return [_task_dto(t) for t in container.group_service.stop_active_tasks(ctx, group_id)]
