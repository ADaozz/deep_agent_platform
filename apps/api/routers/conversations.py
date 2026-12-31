"""Conversation graph, branches and history."""

from __future__ import annotations

import logging
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Response
from pydantic import BaseModel, Field

from apps.api.dependencies import ContainerDep, TenantCtxDep
from apps.api.views import public_fields
from packages.contracts.runtime import MemoryPolicy
from packages.platform_core.domain.conversations import GraphNode

logger = logging.getLogger(__name__)
router = APIRouter()


class MemoryPolicyPayload(BaseModel):
    global_read: bool = True
    global_write: bool = True
    archive_recall: bool = True
    project_memory: bool = True

    def to_policy(self) -> MemoryPolicy:
        return MemoryPolicy(
            global_read=self.global_read,
            global_write=self.global_write,
            archive_recall=self.archive_recall,
            project_memory=self.project_memory,
            base_library_search=True,
        )


def _serialize_memory_policy(policy: MemoryPolicy) -> dict[str, bool]:
    return public_fields(policy, "global_read global_write archive_recall project_memory base_library_search")


class CreateConversationRequest(BaseModel):
    workspace_id: str = Field(min_length=1)
    title: str = "New Conversation"
    model_id: str = "default"
    permission_mode: str = "allow"
    project_id: str | None = None
    memory_policy: MemoryPolicyPayload | None = None


class UpdateConversationRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=120)
    project_id: str | None = None
    status: Literal["active", "archived"] | None = None


class CompareRequest(BaseModel):
    branches: list[str] = Field(min_length=1, max_length=16)


class ReferenceRequest(BaseModel):
    target_head: str = Field(min_length=1, max_length=128)
    sources: dict[str, str] = Field(min_length=1, max_length=16)


class PrepareConvergenceRequest(BaseModel):
    mode: str = Field(default="synthesis", pattern="^(reference|synthesis|adopt|apply)$")
    source_branch_ids: list[str] = Field(min_length=1, max_length=20)
    summary: str = Field(default="", max_length=8000)


class CommitConvergenceRequest(BaseModel):
    summary: str = Field(default="", max_length=8000)
    conflict_resolutions: dict[str, str] = Field(default_factory=dict)


class UpdateBranchRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    archived: bool | None = None


class ForkRequest(BaseModel):
    node_id: str = Field(min_length=1, max_length=128)
    name: str = Field(default="", max_length=80)


@router.post("/conversations", status_code=201)
def create_conversation(
    body: CreateConversationRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    conv, branch = container.agent_run_service.create_conversation(
        ctx,
        workspace_id=body.workspace_id,
        title=body.title,
        model_id=body.model_id,
        permission_mode=body.permission_mode,
        project_id=body.project_id,
        memory_policy=body.memory_policy.to_policy() if body.memory_policy else None,
    )
    return public_fields(
        conv,
        "conversation_id workspace_id project_id title default_branch_id model_id permission_mode "
        "created_at",
        memory_policy=_serialize_memory_policy(conv.memory_policy),
        branch=public_fields(branch, "branch_id name is_default"),
    )


class ControlTransferRequest(BaseModel):
    expected_version: int = Field(ge=1)


def _managed_meta(ctx: TenantCtxDep, container: ContainerDep, conv: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "manager_kind": conv.manager_kind,
        "manager_group_id": conv.manager_group_id,
        "manager_agent_id": conv.manager_agent_id,
        "control_owner": conv.control_owner,
        "control_principal_id": conv.control_principal_id,
        "control_version": conv.control_version,
        "trigger_source": conv.trigger_source,
        "session_status": conv.session_status,
        "last_summary": conv.last_summary,
        "task_id": conv.execution_policy.get("task_id"),
        "source_message_id": conv.execution_policy.get("source_message_id"),
        "coordinator_agent_id": conv.execution_policy.get("coordinator_agent_id"),
    }
    if conv.manager_kind == "group_agent" and conv.manager_group_id:
        base.update(container.group_service.sessions.position(ctx, conv.conversation_id))
        try:
            group = container.group_service._repo.get_group(ctx, conv.manager_group_id)
            agent = (
                container.group_service._repo.get_agent(ctx, conv.manager_agent_id)
                if conv.manager_agent_id
                else None
            )
            coordinator_id = base["coordinator_agent_id"]
            coordinator = (container.group_service._repo.get_agent(ctx, coordinator_id)
                           if coordinator_id and coordinator_id != conv.manager_agent_id else agent)
            base["coordinator_name"] = coordinator.name if coordinator else None
            base["group_name"] = group.name if group else None
            base["agent_name"] = agent.name if agent else None
            base["agent_avatar"] = agent.avatar if agent else None
        except Exception as exc:  # noqa: BLE001
            logger.debug("managed_meta lookup skipped: %s", type(exc).__name__)
    return base


@router.get("/conversations")
def list_conversations(
    ctx: TenantCtxDep,
    container: ContainerDep,
    workspace_id: str | None = None,
    limit: Annotated[int, Query(ge=0, le=2147483647)] = 50,
    include_internal: bool = False,
    include_archived: bool = False,
    include_managed: bool = False,
) -> list[dict[str, Any]]:
    convs = container.agent_run_service.list_conversations(
        ctx,
        workspace_id=workspace_id,
        limit=limit,
        include_archived=include_archived,
        include_internal=include_internal,
        include_managed=include_managed,
    )
    group_cache: dict[str, Any] = {}
    agent_cache: dict[str, Any] = {}
    results: list[dict[str, Any]] = []
    for c in convs:
        extra: dict[str, Any] = {"memory_policy": _serialize_memory_policy(c.memory_policy)}
        if c.manager_kind == "group_agent" and c.manager_group_id:
            try:
                if c.manager_group_id not in group_cache:
                    group_cache[c.manager_group_id] = container.group_service._repo.get_group(ctx, c.manager_group_id)
                grp = group_cache[c.manager_group_id]
                ag = None
                if c.manager_agent_id:
                    if c.manager_agent_id not in agent_cache:
                        agent_cache[c.manager_agent_id] = container.group_service._repo.get_agent(ctx, c.manager_agent_id)
                    ag = agent_cache[c.manager_agent_id]
                extra["group_name"] = grp.name if grp else None
                extra["agent_name"] = ag.name if ag else None
                extra["agent_avatar"] = ag.avatar if ag else None
            except Exception as exc:  # noqa: BLE001
                logger.debug("managed_list_meta lookup skipped: %s", type(exc).__name__)
        results.append(
            public_fields(
                c,
                "conversation_id workspace_id project_id title status default_branch_id model_id "
                "permission_mode has_messages manager_kind manager_group_id manager_agent_id "
                "control_owner control_principal_id control_version session_status last_summary updated_at",
                **extra,
            )
        )
    return results


@router.get("/conversations/{conversation_id}")
def get_conversation(conversation_id: str, ctx: TenantCtxDep, container: ContainerDep) -> dict[str, Any]:
    conv, branches = container.agent_run_service.get_conversation(ctx, conversation_id)
    return public_fields(
        conv, "conversation_id workspace_id project_id title status default_branch_id model_id permission_mode",
        memory_policy=_serialize_memory_policy(conv.memory_policy),
        **_managed_meta(ctx, container, conv),
        branches=[
            public_fields(b, "branch_id name head_node_id fork_from_node_id parent_branch_id is_default archived")
            for b in branches
        ],
    )


@router.post("/conversations/{conversation_id}/takeover")
def takeover_conversation(
    conversation_id: str,
    ctx: TenantCtxDep,
    container: ContainerDep,
    body: ControlTransferRequest,
) -> dict[str, Any]:
    conv = container.agent_run_service.takeover_conversation(
        ctx, conversation_id, expected_version=body.expected_version,
    )
    return public_fields(
        conv,
        "conversation_id workspace_id project_id title status default_branch_id model_id permission_mode updated_at",
        memory_policy=_serialize_memory_policy(conv.memory_policy),
        **_managed_meta(ctx, container, conv),
    )


@router.post("/conversations/{conversation_id}/redelegate")
def redelegate_conversation(
    conversation_id: str,
    ctx: TenantCtxDep,
    container: ContainerDep,
    body: ControlTransferRequest,
) -> dict[str, Any]:
    conv = container.agent_run_service.redelegate_conversation(
        ctx, conversation_id, expected_version=body.expected_version,
    )
    return public_fields(
        conv,
        "conversation_id workspace_id project_id title status default_branch_id model_id permission_mode updated_at",
        memory_policy=_serialize_memory_policy(conv.memory_policy),
        **_managed_meta(ctx, container, conv),
    )


@router.patch("/conversations/{conversation_id}")
def update_conversation(
    conversation_id: str,
    body: UpdateConversationRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    update_project_id = "project_id" in body.model_fields_set
    conv = container.agent_run_service.update_conversation(
        ctx, conversation_id, update_project_id=update_project_id, **body.model_dump(),
    )
    return public_fields(
        conv,
        "conversation_id workspace_id project_id title status default_branch_id model_id permission_mode "
        "updated_at",
        memory_policy=_serialize_memory_policy(conv.memory_policy),
    )


@router.delete("/conversations/{conversation_id}", status_code=204)
def delete_conversation(
    conversation_id: str,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> Response:
    container.agent_run_service.delete_conversation(ctx, conversation_id)
    container.memory_service.propagate_revocation(ctx, resource_type="conversation", resource_id=conversation_id)
    return Response(status_code=204)


@router.patch("/conversations/{conversation_id}/memory-policy")
def update_conversation_memory_policy(
    conversation_id: str,
    body: MemoryPolicyPayload,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    conv = container.agent_run_service.update_conversation_memory_policy(ctx, conversation_id, body.to_policy())
    return {
        "conversation_id": conv.conversation_id,
        "memory_policy": _serialize_memory_policy(conv.memory_policy),
    }


@router.get("/conversations/{conversation_id}/graph")
def graph_nodes(conversation_id: str, ctx: TenantCtxDep, container: ContainerDep) -> list[GraphNode]:
    return container.agent_run_service.graph_nodes(ctx, conversation_id)


@router.post("/branches/{branch_id}/references/prepare")
def compare_branches(
    branch_id: str, body: CompareRequest, ctx: TenantCtxDep, container: ContainerDep,
) -> dict[str, Any]:
    return container.agent_run_service.compare_branches(ctx, branch_id, body.branches)


@router.post("/branches/{branch_id}/references/commit")
def commit_reference(
    branch_id: str, body: ReferenceRequest, ctx: TenantCtxDep, container: ContainerDep,
) -> dict[str, str]:
    node = container.agent_run_service.commit_reference(ctx, branch_id, body.target_head, body.sources)
    return {"node_id": node.node_id}


@router.post("/branches/{branch_id}/converge/prepare", status_code=201)
def prepare_branch_convergence(
    branch_id: str,
    body: PrepareConvergenceRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    return container.agent_run_service.prepare_convergence(ctx, target_branch_id=branch_id, **body.model_dump())


@router.post("/branches/{branch_id}/converge/{convergence_id}/commit")
def commit_branch_convergence(
    branch_id: str,
    convergence_id: str,
    body: CommitConvergenceRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    return container.agent_run_service.commit_convergence(
        ctx, target_branch_id=branch_id, convergence_id=convergence_id, **body.model_dump(),
    )


@router.get("/branches/{branch_id}/convergences")
def list_branch_convergences_endpoint(
    branch_id: str,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> list[dict[str, Any]]:
    return container.agent_run_service.list_convergences(ctx, branch_id)


@router.patch("/branches/{branch_id}")
def update_branch(
    branch_id: str, body: UpdateBranchRequest, ctx: TenantCtxDep, container: ContainerDep,
) -> dict[str, Any]:
    branch = container.agent_run_service.update_branch(ctx, branch_id, **body.model_dump())
    return {"branch_id": branch.branch_id, "name": branch.name, "archived": branch.archived}


@router.post("/branches/{branch_id}/forks", status_code=201)
def fork_branch(branch_id: str, body: ForkRequest, ctx: TenantCtxDep, container: ContainerDep) -> dict[str, str]:
    branch = container.agent_run_service.fork_branch(ctx, branch_id, body.node_id, body.name)
    return {"branch_id": branch.branch_id, "name": branch.name}


@router.get("/branches/{branch_id}/messages")
def list_branch_messages(branch_id: str, ctx: TenantCtxDep, container: ContainerDep) -> list[dict[str, Any]]:
    messages = container.agent_run_service.list_messages(ctx, branch_id)
    if not messages:
        return []
    ids = list(dict.fromkeys(m.run_id for m in messages if m.run_id))
    metrics = container.runs.message_metrics(ctx, messages[0].conversation_id, ids)
    return [
        public_fields(
            m, "node_id branch_id role content run_id created_at", references=m.source_heads,
            attachments=[public_fields(a, "file_id filename content_type size_bytes") for a in m.attachments],
        ) | metrics.get(m.run_id, {})
        for m in messages
    ]
