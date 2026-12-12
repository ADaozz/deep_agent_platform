"""Project committed Core summarization events, never temporary offload writes."""

from __future__ import annotations

import hashlib
from dataclasses import replace
from datetime import datetime
from typing import Any

from agent.context.manager import SUMMARIZATION_EVENT_KEY

from packages.contracts.runtime import ContextArchiveRecord, ContextArchiveSink, RuntimeScope


def sync_archives(graph: Any, saver: Any, scope: RuntimeScope, sink: ContextArchiveSink) -> None:
    """Walk the current root checkpoint lineage, newest first.

    LangGraph persists a summary channel across turns. Only its first checkpoint
    is evidence of a compaction. Follow parent_config, never sibling snapshots.
    Sink writes are idempotent so a failed projection can retry without invoking
    a model or tool. The checkpoint remains authoritative.
    """
    config = {"configurable": {"thread_id": scope.runtime_thread_id, "checkpoint_ns": ""}}
    pending: list[ContextArchiveRecord] = []
    parents: tuple[str, ...] = ()
    current = saver.get_tuple(config)
    while current is not None:
        checkpoint = current.checkpoint
        values = checkpoint["channel_values"]
        event = values.get(SUMMARIZATION_EVENT_KEY)
        if not event:
            break
        previous = saver.get_tuple(current.parent_config) if current.parent_config else None
        if current.parent_config and previous is None:
            raise RuntimeError("Missing parent checkpoint during archive projection")
        version = checkpoint["channel_versions"][SUMMARIZATION_EVENT_KEY]
        if previous and previous.checkpoint["channel_versions"].get(SUMMARIZATION_EVENT_KEY) == version:
            current = previous
            continue
        ref = checkpoint["id"]
        identity = (scope.tenant_id, scope.principal_id, scope.conversation_id, scope.branch_id,
                    scope.runtime_thread_id, ref)
        archive_id = "arch_" + hashlib.sha256("\0".join(identity).encode()).hexdigest()
        if sink.has_archive(scope, archive_id):
            parents = (archive_id,)
            break
        cutoff = event["cutoff_index"]
        messages = graph.get_state(current.config).values["messages"][:cutoff]
        if len(messages) != cutoff or not messages or any(not m.id for m in messages):
            raise ValueError("Compaction evidence is incomplete")
        pending.append(ContextArchiveRecord(
            archive_id=archive_id,
            tenant_id=scope.tenant_id,
            principal_id=scope.principal_id,
            conversation_id=scope.conversation_id,
            branch_id=scope.branch_id,
            runtime_thread_id=scope.runtime_thread_id,
            source_message_ids=tuple(m.id for m in messages),
            checkpoint_ref=ref,
            summary=event["summary_message"].text,
            raw_message_count=cutoff,
            created_at=datetime.fromisoformat(checkpoint["ts"]),
        ))
        current = previous
    for record in reversed(pending):
        sink.write_archive(replace(record, parent_archive_ids=parents))
        parents = (record.archive_id,)
