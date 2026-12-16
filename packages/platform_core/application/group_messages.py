"""Shared-branch messages and reactions after group membership has been established."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from packages.platform_core.application.file_service import LibraryFileService
from packages.platform_core.domain.conversations import FileAttachmentRef, MessageNode
from packages.platform_core.domain.groups import (
    GroupAgentRecord,
    GroupMemberRecord,
    GroupMessageMeta,
    GroupMessageReaction,
    GroupRecord,
    GroupRepositoryPort,
    GroupTaskRecord,
    ReactionAction,
    extract_mentions,
)
from packages.platform_core.domain.tenancy import TenantContext


def _reactions(items: Sequence[GroupMessageReaction], viewer: str) -> list[dict[str, Any]]:
    buckets: dict[str, dict[str, Any]] = {}
    for item in items:
        bucket = buckets.setdefault(item.emoji, {"emoji": item.emoji, "count": 0, "reacted_by_me": False, "reactors": []})
        bucket["count"] += 1
        bucket["reacted_by_me"] |= item.reactor_kind == "user" and item.reactor_id == viewer
        bucket["reactors"].append({"kind": item.reactor_kind, "id": item.reactor_id, "name": item.reactor_name})
    return list(buckets.values())


def _sender(sender: GroupAgentRecord | GroupMemberRecord):
    if isinstance(sender, GroupAgentRecord):
        return "agent", sender.agent_id, sender.name, sender.avatar
    return "user", sender.principal_id, sender.display_name or sender.email or sender.principal_id, ""


@dataclass(frozen=True)
class GroupMessages:
    repo: GroupRepositoryPort
    files: LibraryFileService
    publish: Callable[[str, str, str, dict[str, Any]], None]

    def list(self, ctx: TenantContext, group: GroupRecord, limit: int) -> list[dict[str, Any]]:
        messages = self.repo.list_messages(ctx, group.default_branch_id, limit=limit)
        if not messages:
            return []
        ids = [m.node_id for m in messages]
        senders = self.repo.list_message_meta(ctx, group.group_id, node_ids=ids)
        reactions = self.repo.list_reactions(ctx, group.group_id, node_ids=ids)
        result = []
        for node in messages:
            meta = senders.get(node.node_id)
            result.append({
                "node_id": node.node_id, "branch_id": node.branch_id, "role": node.role, "content": node.content,
                "run_id": node.run_id, "attachments": [vars(a) for a in node.attachments],
                "created_at": node.created_at.isoformat(),
                "sender_kind": meta.sender_kind if meta else ("assistant" if node.role == "assistant" else "user"),
                "sender_id": meta.sender_id if meta else "",
                "sender_name": meta.sender_name if meta else ("Agent" if node.role == "assistant" else "成员"),
                "sender_avatar": meta.sender_avatar if meta else "",
                "reply_to_node_id": meta.reply_to_node_id if meta else None,
                "mentions": meta.mentions if meta else [], "proactive": meta.proactive if meta else False,
                "reactions": _reactions(reactions.get(node.node_id, ()), ctx.principal_id),
            })
        return result

    def append(
        self, ctx: TenantContext, group: GroupRecord, sender: GroupAgentRecord | GroupMemberRecord, content: str, *,
        reply_to: str | None = None, attachment_ids: Sequence[str] = (), proactive: bool = False,
        run_id: str | None = None, task_id: str | None = None, node_id: str | None = None,
    ) -> tuple[MessageNode | None, GroupMessageMeta, GroupTaskRecord | None]:
        kind, sender_id, name, avatar = _sender(sender)
        attachments = [self.files.get_file(ctx, fid) for fid in attachment_ids]
        node = MessageNode(
            node_id=node_id or f"msg_{uuid4().hex[:20]}", conversation_id=group.conversation_id, branch_id=group.default_branch_id,
            tenant_id=ctx.tenant_id, role="assistant" if kind == "agent" else "user", content=content, run_id=run_id,
            attachments=tuple(FileAttachmentRef(f.file_id, f.filename, f.content_type, f.size_bytes) for f in attachments),
        )
        meta = GroupMessageMeta(
            node_id=node.node_id, tenant_id=ctx.tenant_id, group_id=group.group_id, sender_kind=kind,
            sender_id=sender_id, sender_name=name, sender_avatar=avatar, reply_to_node_id=reply_to,
            mentions=extract_mentions(content) if kind == "user" else [], proactive=proactive, created_at=node.created_at,
        )
        saved, task = self.repo.append_message(ctx, node, meta, task_id=task_id)
        if saved:
            self.publish(ctx.tenant_id, group.group_id, "message_created", {
                "node_id": saved.node_id, "sender_kind": kind, **({"proactive": True} if proactive else {}),
            })
        return saved, meta, task

    def react(
        self, ctx: TenantContext, group: GroupRecord, sender: GroupAgentRecord | GroupMemberRecord,
        node_id: str, emoji: str, action: ReactionAction,
    ) -> dict[str, Any]:
        emoji = emoji.strip()
        if not emoji or len(emoji) > 16:
            raise ValueError("Invalid reaction emoji")
        kind, sender_id, name, _ = _sender(sender)
        reaction = GroupMessageReaction(group.group_id, node_id, ctx.tenant_id, kind, sender_id, name, emoji, datetime.now(UTC))
        applied, rows = self.repo.change_reaction(ctx, reaction, action)
        result = {"node_id": node_id, "emoji": emoji, "action": applied}
        self.publish(ctx.tenant_id, group.group_id, "reaction_updated", {
            **result, "reactor_kind": kind, "reactor_id": sender_id, "reactor_name": name,
        })
        return {**result, "reactions": _reactions(rows, ctx.principal_id)}
