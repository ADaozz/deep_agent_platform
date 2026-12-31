"""Project trusted assignment references into the current reader's group message."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from packages.platform_core.application.agent_groups import CoordinatorReceipt
from packages.platform_core.application.audit import audit
from packages.platform_core.domain.audit import AuditOutcome
from packages.platform_core.domain.conversations import RunConflictError
from packages.platform_core.domain.group_execution import TERMINAL, reference_id
from packages.platform_core.domain.groups import GroupMessageMeta, GroupRecord, GroupTaskRecord
from packages.platform_core.domain.identity import ResourceNotFoundError
from packages.platform_core.domain.tenancy import TenantContext

if TYPE_CHECKING:
    from packages.platform_core.application.group_service import GroupService

Block = dict[str, Any]


def session_descriptors(tasks: list[GroupTaskRecord]) -> list[Block]:
    items = [{"type": "execution_session", "block_id": reference_id("block", t.task_id), "task_id": t.task_id}
             for t in tasks]
    if len(items) <= 1:
        return items
    return [{"type": "task_group", "block_id": reference_id("block", tasks[0].parent_task_id), "items": items}]


def result_descriptors(tasks: list[GroupTaskRecord]) -> list[Block]:
    refs: dict[tuple[str, str], Block] = {}
    for task in tasks:
        for key, ref in task.payload.get("resources", {}).items():
            if task.status in {"FAILED", "CANCELLED"} and ref.get("action") == "located":
                continue
            refs[ref["type"], ref["id"]] = {"type": ref["type"], "block_id": key, "task_id": task.task_id}
    return list(refs.values())[:20]


_RESULT_LABELS = {
    ("workflow", "created"): "已创建工作流草稿并通过校验",
    ("workflow", "updated"): "已更新工作流草稿并通过校验",
    ("workflow", "validated"): "工作流草稿校验通过",
    ("file", "created"): "已生成文件",
    ("group", "created"): "已创建群聊",
    ("group", "updated"): "已更新群资料",
    ("project", "created"): "已创建项目",
    ("project", "updated"): "已更新项目信息",
    ("knowledge_space", "created"): "已创建资料空间",
}


def projected_summary(content: str, blocks: list[Block]) -> str:
    """Specialize only the initiating reader's report, after live resource checks."""
    details = dict.fromkeys(
        label for block in blocks
        if (label := _RESULT_LABELS.get((block["type"], block.get("operation"))))
    )
    if not details:
        return content
    return content + "、".join(details) + "。"


def _check(ok: bool) -> None:
    if not ok:
        raise ResourceNotFoundError("Resource unavailable")


def _duration(start, end) -> int:
    return max(0, int(((end or datetime.now(UTC)) - start).total_seconds() * 1000))


class GroupBlocks:
    def __init__(self, groups: GroupService):
        self.groups = groups
        self.sessions = groups._agent_runs

    def locators(
        self, ctx: TenantContext, group: GroupRecord, task: GroupTaskRecord, receipts: Sequence[CoordinatorReceipt],
    ) -> list[Block]:
        """Keep bound identifiers only. Re-evaluate access before publication and on each projection."""
        _check(task.payload.get("kind") == "coordinator" and task.group_id == group.group_id
               and task.tenant_id == ctx.tenant_id and task.initiator_principal_id == ctx.principal_id)
        refs: dict[str, Block] = {}
        for receipt in receipts:
            if not receipt.ok:
                continue
            for ref in receipt.resources:
                if len(refs) >= 20:
                    return list(refs.values())
                target = {key: ref[key] for key in ("type", "id", "workflow_id", "branch_id") if key in ref}
                key = reference_id("block", task.task_id, target["type"], target["id"])
                if key in refs:
                    continue
                try:
                    self.resource(ctx, group, task, target)
                except (PermissionError, LookupError, RunConflictError, ValueError, TypeError):
                    continue
                refs[key] = {"type": target["type"], "block_id": key, "task_id": task.task_id, "locator": target}
        return list(refs.values())

    def resolve(self, ctx: TenantContext, group_id: str, node_id: str, block_id: str) -> Block:
        try:
            group, _ = self.groups.require_group_member(ctx, group_id)
            meta = self.groups._repo.list_message_meta(ctx, group_id, node_ids=[node_id]).get(node_id)
            if meta:
                for block in self.project(ctx, group, meta):
                    for item in block.get("items", [block]):
                        if item.get("resource") and item["block_id"] == block_id:
                            return item
            raise ResourceNotFoundError("资源不可用")
        except (PermissionError, ResourceNotFoundError):
            audit(self.groups._audits, ctx, "group.block", "group", group_id, outcome=AuditOutcome.DENY)
            raise

    def project(self, ctx: TenantContext, group: GroupRecord, meta: GroupMessageMeta) -> list[Block]:
        if meta.schema_version != 1 or meta.sender_kind != "agent" or group.group_id != meta.group_id:
            return []
        blocks = []
        pending: list[Block] = []
        for raw in meta.blocks[:20]:
            if not isinstance(raw, dict) or not isinstance(raw.get("block_id"), str):
                continue
            if raw.get("type") == "task_group" and isinstance(raw.get("items"), list):
                items = [b for entry in raw["items"][:12] if isinstance(entry, dict)
                         and entry.get("type") == "execution_session"
                         and (b := self._item(ctx, group, meta, entry, pending))]
                if items:
                    blocks.append({"type": "task_group", "block_id": raw["block_id"],
                                   "title": f"{len(items)} 项任务", "items": items})
            elif item := self._item(ctx, group, meta, raw, pending):
                blocks.append(item)
        return (blocks + pending)[:20]

    def _item(
        self, ctx: TenantContext, group: GroupRecord, meta: GroupMessageMeta, raw: Block, pending: list[Block],
    ) -> Block | None:
        key, kind, tid = raw.get("block_id"), raw.get("type"), raw.get("task_id")
        if not all(isinstance(v, str) and v for v in (key, kind, tid)):
            return None
        task = self.groups._repo.get_task(ctx, tid)
        if not task or task.initiator_principal_id != ctx.principal_id:
            return None
        try:
            _check(not group.archived and group.group_id == task.group_id and task.tenant_id == ctx.tenant_id
                   and meta.tenant_id == ctx.tenant_id and meta.reply_to_node_id == task.trigger_message_id)
            if group.project_id:
                project = self.groups._tenancy.get_project(ctx, group.project_id)
                _check(not project.archived and group.workspace_id == project.workspace_id)
            if task.payload.get("kind") == "coordinator":
                ref = raw["locator"]
                _check(not meta.report_for and task.owner_agent_id == meta.sender_id and ref["type"] == kind
                       and key == reference_id("block", task.task_id, kind, ref["id"]))
                block = self.resource(ctx, group, task, ref)
            else:
                _check(task.payload["kind"] == "execution" and task.payload["coordinator_agent_id"] == meta.sender_id
                       and (not meta.report_for or meta.report_for == task.parent_task_id))
                if kind == "execution_session":
                    _check(not meta.report_for and key == reference_id("block", task.task_id))
                    block = self._session(ctx, group, task, pending)
                else:
                    ref = task.payload["resources"][key]
                    _check(ref["type"] == kind and key == reference_id("block", task.run_id, kind, ref["id"]))
                    block = self.resource(ctx, group, task, ref)
                    if key in task.payload.get("result", {}).get("verification", []) and block.get("status") != "changed":
                        block["operation"] = ref.get("action")
            return {**block, "block_id": key, "task_id": tid}
        except (PermissionError, LookupError, RunConflictError, ValueError, TypeError):
            return {"type": "error", "block_id": key, "title": "资源不可用"}

    def _session(
        self, ctx: TenantContext, group: GroupRecord, task: GroupTaskRecord, pending: list[Block] | None = None,
    ) -> Block:
        conv, branches = self.sessions.get_conversation(ctx, task.managed_conversation_id)
        _check(conv.status == "active" and conv.manager_group_id == group.group_id
               and conv.manager_agent_id == task.owner_agent_id and conv.owner_principal_id == ctx.principal_id
               and any(b.branch_id == task.managed_branch_id and not b.archived for b in branches))
        agent = self.groups._repo.get_agent(ctx, task.owner_agent_id)
        status = task.status.lower()
        outcome = task.payload.get("result", {}).get("status")
        if outcome in {"analysis_ready", "unverified", "partial_success"}:
            status = outcome
        if task.status not in TERMINAL:
            if task.run_id:
                run = self.sessions.get_run(ctx, task.run_id)
                status = run.status.value.lower()
                if status == "waiting_input" and (run.pending_interaction or {}).get("kind") == "connector_auth":
                    status = "waiting_authorization"
                    if pending is not None and self.groups._attention_notifier:
                        item = next((i for i in self.groups._attention_notifier.list_items(ctx)
                                     if i.tenant_id == ctx.tenant_id and i.project_id == group.project_id
                                     and i.group_id == group.group_id and i.session_id == conv.conversation_id
                                     and i.run_id == task.run_id and i.type == "connector_auth"
                                     and i.assignee_id == ctx.principal_id), None)
                        if item:
                            pending.append({
                                "type": "attention", "title": "重新授权连接器", "task_id": task.task_id,
                                "block_id": reference_id("block", task.run_id, "attention", item.id),
                                "resource": {"type": "attention", "id": item.id, "workspace_id": group.workspace_id,
                                             "project_id": group.project_id},
                            })
                elif status == "completed":
                    status = "waiting_external"
                    for key, ref in task.payload.get("resources", {}).items():
                        if (ref["type"] != "workflow_run" or ref.get("action") == "located"
                                or key != reference_id("block", task.run_id, "workflow_run", ref["id"])):
                            continue
                        try:
                            external = self.resource(ctx, group, task, ref)
                        except (PermissionError, LookupError):
                            continue
                        if external["status"] in {"waiting_approval", "waiting_input"}:
                            status = external["status"]
                            if pending is not None:
                                pending.append({**external, "block_id": key, "task_id": task.task_id})
            elif task.payload.get("depends_on"):
                status = "waiting_dependency"
        return {
            "type": "execution_session", "title": conv.title, "agent_name": agent.name if agent else "执行者",
            "status": status, "duration_ms": _duration(task.created_at, task.updated_at if task.status in TERMINAL else None),
            "resource": {"type": "conversation", "id": conv.conversation_id, "branch_id": task.managed_branch_id,
                         "workspace_id": group.workspace_id, "project_id": group.project_id},
        }

    def resource(self, ctx: TenantContext, group: GroupRecord, task: GroupTaskRecord, ref: Block) -> Block:
        kind, rid = ref["type"], ref["id"]
        target = {"type": kind, "id": rid, "workspace_id": group.workspace_id, "project_id": group.project_id}
        block: Block = {"type": kind, "resource": target}
        lookup = task.payload.get("kind") == "coordinator"
        if lookup:
            _check(kind in {"workflow", "workflow_run", "knowledge_space", "conversation", "attention", "group",
                            "project", "manual_action"})
        if kind == "manual_action" and lookup:
            catalog = self.groups.discover_platform_capabilities(ctx, group.group_id, task.owner_agent_id, query=rid)
            item = next((row for row in catalog if row["id"] == rid and row["mode"] == "manual"), None)
            _check(item is not None)
            target.update(group_id=group.group_id, destination=item["destination"])
            block.update(title=item["name"], reason=item["manual_reason"])
        elif kind in {"workflow", "workflow_run"}:
            service = self.sessions._workflow_service
            wid = ref["workflow_id"] if kind == "workflow_run" else rid
            workflow = service.get_workflow(ctx, wid)
            _check(not workflow.archived and workflow.workspace_id == group.workspace_id
                   and workflow.project_id == group.project_id and workflow.tenant_id == ctx.tenant_id
                   and workflow.visibility == ("project" if group.project_id else "tenant"))
            block["title"] = workflow.name
            if kind == "workflow":
                block["status"] = ref.get("status", "published" if workflow.published_version_id else "draft")
                if lookup and workflow.published_version_id:
                    target["version_id"] = workflow.published_version_id
                if ref.get("updated_at") and ref["updated_at"] != workflow.updated_at.isoformat():
                    block["status"] = "changed"
            else:
                run = service.get_run(ctx, rid)
                _check(run.workflow_id == wid and run.workspace_id == group.workspace_id
                       and run.tenant_id == ctx.tenant_id and run.principal_id == ctx.principal_id)
                target.update(workflow_id=wid, version_id=run.version_id)
                node_id = ref.get("node_id")
                if node_id or run.status.value in {"WAITING_APPROVAL", "WAITING_INPUT", "RUNNING", "FAILED"}:
                    run, nodes = service.get_run_detail(ctx, rid)
                    active = next((n for n in nodes if n.workflow_run_id == rid and n.tenant_id == ctx.tenant_id
                                   and n.status == run.status and (not node_id or n.node_id == node_id)), None)
                    if node_id:
                        _check(active is not None)
                    if active:
                        spec = next((n for n in run.dsl_snapshot["nodes"] if n["id"] == active.node_id), None)
                        _check(bool(spec) and spec["type"] == active.node_type)
                        target["node_id"] = active.node_id
                        block["node_name"] = (spec.get("title") or active.node_type)[:100]
                block.update(status=run.status.value.lower(),
                             duration_ms=_duration(run.started_at or run.created_at, run.completed_at))
        elif kind in {"file", "artifact"}:
            if kind == "artifact":
                artifact, versions = self.sessions._artifacts.get_artifact(ctx, rid)
                _check(artifact.run_id == task.run_id and artifact.conversation_id == task.managed_conversation_id)
                version = next((v for v in versions if v.version_id == ref.get("version_id")), None)
                _check(version is not None)
                rid = version.file_id
                target.update(type="file", id=rid)
                block["type"] = "file"
            item = self.sessions._files.get_file(ctx, rid)
            _check(item.tenant_id == ctx.tenant_id and item.workspace_id == group.workspace_id and item.status == "ready"
                   and (item.project_id == group.project_id or
                        (not item.project_id and item.owner_principal_id == ctx.principal_id and item.source == "artifact")))
            block.update(title=item.filename, content_type=item.content_type, size_bytes=item.size_bytes)
        elif kind == "knowledge_space":
            role = self.groups._repo.get_agent(ctx, task.owner_agent_id)
            if ref.get("action") != "created":
                _check(bool(role) and rid in self.groups.resolve_group_agent_resources(ctx, group, role)[0])
            space = next((s for s in self.groups._knowledge.list_spaces(ctx) if s["space_id"] == rid), None)
            _check(bool(space) and (
                (space["visibility"] == "tenant" and not space.get("project_id"))
                or (group.project_id and space["visibility"] == "project" and space.get("project_id") == group.project_id)
            ))
            target["project_id"] = space.get("project_id")
            block["title"] = space["name"]
        elif kind == "group":
            if rid == group.group_id:
                target_group = group
            else:
                _check(not lookup and ref.get("action") == "created")
                target_group, _ = self.groups.require_group_member(ctx, rid)
                _check(not target_group.archived and target_group.created_by == ctx.principal_id
                       and target_group.tenant_id == group.tenant_id and target_group.scope == group.scope
                       and target_group.workspace_id == group.workspace_id and target_group.project_id == group.project_id)
            block["title"] = target_group.name
            if ref.get("updated_at") and target_group.updated_at.isoformat() != ref["updated_at"]:
                block["status"] = "changed"
        elif kind == "project":
            _check(rid == group.project_id or (
                not lookup and group.scope == "organization" and not group.project_id and ref.get("action") == "created"
            ))
            project = self.groups._tenancy.get_project(ctx, rid)
            _check(not project.archived and project.workspace_id == group.workspace_id and project.tenant_id == ctx.tenant_id)
            target["project_id"] = rid
            block["title"] = project.name
        elif kind == "conversation" and lookup:
            conv, branches = self.sessions.get_conversation(ctx, rid)
            bid = ref.get("branch_id", conv.default_branch_id)
            _check(conv.status == "active" and conv.manager_kind == "group_agent"
                   and conv.owner_principal_id == ctx.principal_id and conv.manager_group_id == group.group_id
                   and conv.execution_policy.get("coordinator_agent_id") == task.owner_agent_id
                   and conv.workspace_id == group.workspace_id and conv.project_id == group.project_id
                   and bid == conv.default_branch_id and any(b.branch_id == bid and not b.archived for b in branches))
            target["branch_id"] = bid
            block.update(title=conv.title, status=conv.session_status)
        elif kind == "conversation" and rid == task.managed_conversation_id:
            session = self._session(ctx, group, task)
            block.update(title=session["title"], resource=session["resource"])
        elif kind in {"attention", "approval"}:
            item = next((i for i in self.groups._attention_notifier.list_items(ctx)
                         if i.id == rid and i.tenant_id == ctx.tenant_id and i.project_id == group.project_id
                         and ((i.group_id == group.group_id and (lookup or i.run_id == task.run_id))
                              or (lookup and i.group_id is None and group.project_id and i.workflow_id
                                  and i.visibility_scope in {"workflow_reviewers", "project"}))), None)
            _check(item is not None)
            block["title"] = item.title
        else:
            raise ResourceNotFoundError("Unknown resource")
        return block
