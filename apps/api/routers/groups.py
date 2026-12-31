"""REST API router for Sprint F4 Dots-style Group Collaboration."""

from __future__ import annotations

from contextlib import aclosing
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, model_validator
from starlette.concurrency import run_in_threadpool

from apps.api.dependencies import ContainerDep, PrincipalDep, TenantCtxDep
from apps.api.views import public_fields
from packages.platform_core.domain.groups import (
    CustomRoleRecord,
    CustomTeamRecord,
    GroupAgentRecord,
    GroupInviteRecord,
    GroupMemberRecord,
    GroupRecord,
    GroupTaskRecord,
)
from packages.platform_core.domain.identity import AuthenticationError, AuthorizationError, ResourceNotFoundError

router = APIRouter(prefix="/api/v1/groups", tags=["groups"])


def _group_dto(g: GroupRecord) -> dict[str, Any]:
    return public_fields(
        g,
        "group_id tenant_id workspace_id scope project_id conversation_id default_branch_id name "
        "description default_agent_id knowledge_space_ids connector_ids max_collab_rounds max_concurrency "
        "max_delegation_depth token_budget archived created_by created_at updated_at",
    )


def _member_dto(m: GroupMemberRecord) -> dict[str, Any]:
    return public_fields(m, "group_id principal_id role display_name email joined_at")


def _agent_dto(a: GroupAgentRecord) -> dict[str, Any]:
    return public_fields(
        a,
        "agent_id group_id name avatar role_description model_id skill_ids connector_ids "
        "knowledge_space_ids max_tokens is_default enabled created_at updated_at",
    )


def _task_dto(t: GroupTaskRecord) -> dict[str, Any]:
    return public_fields(
        t,
        "task_id group_id trigger_message_id initiator_principal_id owner_agent_id parent_task_id status "
        "round_count delegation_depth max_rounds max_depth run_id error_message created_at updated_at",
    )


def _custom_role_dto(r: CustomRoleRecord) -> dict[str, Any]:
    return {
        **public_fields(r, "role_id name role_description model_id created_at updated_at"),
        "source": "custom",
    }


def _custom_team_dto(t: CustomTeamRecord) -> dict[str, Any]:
    members = list(t.member_roles or [])
    default_member = next((m for m in members if m.get("role_id") == t.default_role_id), members[0] if members else None)
    return {
        **public_fields(t, "team_id name goal member_roles default_role_id created_at updated_at"),
        "source": "custom",
        "role_ids": [str(m.get("role_id") or "") for m in members],
        "role_names": [str(m.get("name") or "") for m in members],
        "default_role_name": str(default_member.get("name") or "") if default_member else "",
    }


def _invite_dto(inv: GroupInviteRecord) -> dict[str, Any]:
    return public_fields(
        inv,
        "invite_id group_id token created_by expires_at max_uses use_count revoked_at created_at",
    )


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


class PostGroupMessageBody(BaseModel, extra="forbid"):
    content: str = ""
    reply_to_node_id: str | None = None
    attachment_ids: list[str] = Field(default_factory=list)
    trigger_agents: bool = True
    idempotency_key: str | None = Field(default=None, max_length=128)


class CreateManagedSessionBody(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    initial_instruction: str = ""
    model_id: str | None = None
    max_runs: int = Field(default=12, ge=1, le=50)
    idempotency_key: str | None = Field(default=None, max_length=128)


class SessionCommand(BaseModel, extra="forbid"):
    expected_version: int = Field(ge=1)
    expected_run_id: str | None = Field(min_length=1, max_length=128)
    idempotency_key: str = Field(min_length=1, max_length=128, pattern=r"^\S+$")


class InstructManagedSessionBody(SessionCommand):
    instruction: str = Field(min_length=1, max_length=16000)
    mode: Literal["auto", "steer", "follow_up"] = "auto"


class ControlManagedSessionBody(SessionCommand):
    action: Literal["pause", "resume", "cancel"]
    expected_task_id: str | None = Field(default=None, min_length=1, max_length=128)

    @model_validator(mode="after")
    def identify_assignment(self):
        if self.expected_run_id is None and not self.expected_task_id:
            raise ValueError("Queued control requires the displayed task ID")
        return self


class ReactionBody(BaseModel):
    emoji: str
    action: Literal["add", "remove", "toggle"] = "toggle"


class CreateCustomRoleBody(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    role_description: str = ""
    model_id: str = "default"


class UpdateCustomRoleBody(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=60)
    role_description: str | None = None
    model_id: str | None = None


class CustomTeamMemberBody(BaseModel):
    source: Literal["public", "custom"] = "public"
    role_id: str = ""
    name: str = ""
    role_description: str = ""
    model_id: str = "default"


class CreateCustomTeamBody(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    goal: str = ""
    member_roles: list[CustomTeamMemberBody] = Field(min_length=1, max_length=12)
    default_role_id: str = ""


class UpdateCustomTeamBody(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=60)
    goal: str | None = None
    member_roles: list[CustomTeamMemberBody] | None = Field(default=None, min_length=1, max_length=12)
    default_role_id: str | None = None


class CreateGroupInviteBody(BaseModel):
    expires_hours: int = Field(default=168, ge=1, le=720)
    max_uses: int | None = Field(default=None, ge=1, le=1000)
    regenerate: bool = False


@router.get("/presets")
def list_group_presets(ctx: TenantCtxDep, container: ContainerDep) -> dict[str, Any]:
    return container.group_service.list_presets(ctx)


@router.get("/custom-roles")
def list_custom_roles(ctx: TenantCtxDep, container: ContainerDep) -> list[dict[str, Any]]:
    return [_custom_role_dto(r) for r in container.group_service.list_custom_roles(ctx)]


@router.post("/custom-roles", status_code=201)
def create_custom_role(body: CreateCustomRoleBody, ctx: TenantCtxDep, container: ContainerDep) -> dict[str, Any]:
    rec = container.group_service.create_custom_role(ctx, **body.model_dump())
    return _custom_role_dto(rec)


@router.patch("/custom-roles/{role_id}")
def update_custom_role(
    role_id: str,
    body: UpdateCustomRoleBody,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    rec = container.group_service.update_custom_role(ctx, role_id, **body.model_dump(exclude_unset=True))
    return _custom_role_dto(rec)


@router.delete("/custom-roles/{role_id}")
def delete_custom_role(role_id: str, ctx: TenantCtxDep, container: ContainerDep) -> dict[str, Any]:
    if not container.group_service.delete_custom_role(ctx, role_id):
        raise HTTPException(status_code=404, detail="Custom role not found")
    return {"role_id": role_id, "deleted": True}


@router.get("/custom-teams")
def list_custom_teams(ctx: TenantCtxDep, container: ContainerDep) -> list[dict[str, Any]]:
    return container.group_service.list_custom_teams(ctx)


@router.post("/custom-teams", status_code=201)
def create_custom_team(body: CreateCustomTeamBody, ctx: TenantCtxDep, container: ContainerDep) -> dict[str, Any]:
    rec = container.group_service.create_custom_team(
        ctx,
        name=body.name,
        goal=body.goal,
        member_roles=[m.model_dump() for m in body.member_roles],
        default_role_id=body.default_role_id,
    )
    return _custom_team_dto(rec)


@router.patch("/custom-teams/{team_id}")
def update_custom_team(
    team_id: str,
    body: UpdateCustomTeamBody,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    raw = body.model_dump(exclude_unset=True)
    if "member_roles" in raw and body.member_roles is not None:
        raw["member_roles"] = [m.model_dump() for m in body.member_roles]
    rec = container.group_service.update_custom_team(ctx, team_id, **raw)
    return _custom_team_dto(rec)


@router.delete("/custom-teams/{team_id}")
def delete_custom_team(team_id: str, ctx: TenantCtxDep, container: ContainerDep) -> dict[str, Any]:
    if not container.group_service.delete_custom_team(ctx, team_id):
        raise HTTPException(status_code=404, detail="Custom team not found")
    return {"team_id": team_id, "deleted": True}


@router.get("/invites/{token}")
def preview_group_invite(token: str, principal: PrincipalDep, container: ContainerDep) -> dict[str, Any]:
    return container.group_service.preview_invite(principal, token)


@router.post("/invites/{token}/accept")
def accept_group_invite(token: str, principal: PrincipalDep, container: ContainerDep) -> dict[str, Any]:
    return container.group_service.accept_invite(principal, token)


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
        {**_group_dto(item["group"]), **{k: v for k, v in item.items() if k != "group"}}
        for item in items
    ]


@router.post("", status_code=201)
def create_group(body: CreateGroupBody, ctx: TenantCtxDep, container: ContainerDep) -> dict[str, Any]:
    g = container.group_service.create_group(ctx, **body.model_dump())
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


@router.delete("/{group_id}")
def dissolve_group(group_id: str, ctx: TenantCtxDep, container: ContainerDep) -> dict[str, Any]:
    if not container.group_service.dissolve_group(ctx, group_id):
        raise HTTPException(status_code=404, detail="Group not found")
    return {"group_id": group_id, "dissolved": True}


@router.post("/{group_id}/invites", status_code=201)
def create_group_invite(
    group_id: str,
    ctx: TenantCtxDep,
    container: ContainerDep,
    body: CreateGroupInviteBody | None = None,
) -> dict[str, Any]:
    params = body.model_dump() if body is not None else {}
    inv = container.group_service.create_invite(ctx, group_id, **params)
    return _invite_dto(inv)


@router.get("/{group_id}/invites")
def list_group_invites(group_id: str, ctx: TenantCtxDep, container: ContainerDep) -> list[dict[str, Any]]:
    return [_invite_dto(i) for i in container.group_service.list_invites(ctx, group_id)]


@router.delete("/{group_id}/invites/{invite_id}")
def revoke_group_invite(group_id: str, invite_id: str, ctx: TenantCtxDep, container: ContainerDep) -> dict[str, Any]:
    if not container.group_service.revoke_invite(ctx, group_id, invite_id):
        raise HTTPException(status_code=404, detail="Invite not found")
    return {"invite_id": invite_id, "revoked": True}


@router.post("/{group_id}/members", status_code=201)
def invite_member(group_id: str, body: InviteMemberBody, ctx: TenantCtxDep, container: ContainerDep) -> dict[str, Any]:
    m = container.group_service.invite_member(ctx, group_id, **body.model_dump())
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
    return container.group_service.post_message(ctx, group_id, **body.model_dump())


@router.get("/{group_id}/messages/{node_id}/blocks/{block_id}")
def resolve_group_block(
    group_id: str, node_id: str, block_id: str, ctx: TenantCtxDep, container: ContainerDep,
) -> dict[str, Any]:
    return container.group_service.blocks.resolve(ctx, group_id, node_id, block_id)


@router.post("/{group_id}/messages/{node_id}/reactions")
def set_message_reaction(
    group_id: str,
    node_id: str,
    body: ReactionBody,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    return container.group_service.set_reaction(ctx, group_id, node_id=node_id, **body.model_dump())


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
    require_member = container.group_service.require_group_member
    require_member(ctx, group_id)

    def reauthorize():
        current = container.identity_service.worker_context(ctx.principal_id, ctx.tenant_id)
        require_member(current, group_id)

    async def _event_gen():
        yield 'event: connected\ndata: {"ok": true}\n\n'
        events = container.event_bus.subscribe_run(ctx.tenant_id, f"group:{group_id}", poll_timeout=15.0)
        async with aclosing(events):
            async for raw in events:
                try:
                    await run_in_threadpool(reauthorize)
                except (AuthenticationError, AuthorizationError, ResourceNotFoundError):
                    return
                yield ": keepalive\n\n" if raw is None else f"data: {raw}\n\n"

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


@router.get("/{group_id}/sessions")
def list_group_managed_sessions(
    group_id: str,
    ctx: TenantCtxDep,
    container: ContainerDep,
    agent_id: str | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    return container.group_service.list_managed_sessions(
        ctx, group_id, agent_id=agent_id, limit=min(100, max(1, limit)),
    )


@router.post("/{group_id}/agents/{agent_id}/sessions", status_code=201)
def create_group_managed_session(
    group_id: str,
    agent_id: str,
    body: CreateManagedSessionBody,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    return container.group_service.create_managed_session(
        ctx,
        group_id,
        agent_id=agent_id,
        trigger_source="user",
        **body.model_dump(),
    )


@router.get("/{group_id}/sessions/{conversation_id}")
def inspect_group_managed_session(
    group_id: str,
    conversation_id: str,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    return container.group_service.inspect_managed_session(ctx, group_id, conversation_id)


@router.post("/{group_id}/sessions/{conversation_id}/instruct", status_code=202)
def instruct_group_managed_session(
    group_id: str,
    conversation_id: str,
    body: InstructManagedSessionBody,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    return container.group_service.instruct_managed_session(
        ctx,
        group_id,
        conversation_id,
        as_agent=False,
        **body.model_dump(),
    )


@router.post("/{group_id}/sessions/{conversation_id}/control", status_code=202)
def control_group_managed_session(
    group_id: str,
    conversation_id: str,
    body: ControlManagedSessionBody,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    return container.group_service.control_managed_session(
        ctx,
        group_id,
        conversation_id,
        as_agent=False,
        **body.model_dump(),
    )


@router.post("/{group_id}/tasks/stop")
def stop_group_tasks(group_id: str, ctx: TenantCtxDep, container: ContainerDep) -> list[dict[str, Any]]:
    return [_task_dto(t) for t in container.group_service.stop_active_tasks(ctx, group_id)]
