"""ContextArchiveSink hook bridging deep_agent_cli ContextArchive to Base / Context Archive."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from typing import Any

from agent.context.manager import ContextManager
from langchain_core.messages import AnyMessage

from packages.contracts.runtime import ContextArchiveRecord, ContextArchiveSink, RuntimeScope


def _build_archive_record(
    *,
    scope: RuntimeScope,
    messages: list[AnyMessage],
    session_id: str,
    offload_path: str | None,
    parent_archive_ids: tuple[str, ...],
) -> ContextArchiveRecord:
    node_ids = tuple(str(getattr(m, "id", "") or f"idx:{i}") for i, m in enumerate(messages))
    digest_input = f"{scope.tenant_id}:{scope.branch_id}:{session_id}:{','.join(node_ids)}:{offload_path or ''}"
    archive_id = f"arch_{hashlib.sha256(digest_input.encode('utf-8')).hexdigest()[:24]}"
    preview_parts = []
    for msg in messages[:6]:
        content = getattr(msg, "content", "")
        if isinstance(content, str) and content.strip():
            preview_parts.append(content.strip()[:160])
    summary = " | ".join(preview_parts) if preview_parts else f"Archived {len(messages)} messages"
    return ContextArchiveRecord(
        archive_id=archive_id,
        tenant_id=scope.tenant_id,
        principal_id=scope.principal_id,
        conversation_id=scope.conversation_id,
        branch_id=scope.branch_id,
        runtime_thread_id=scope.runtime_thread_id,
        source_node_ids=node_ids,
        checkpoint_ref=session_id,
        offload_path=offload_path,
        summary=summary,
        parent_archive_ids=parent_archive_ids,
        visibility_scope="private",
        raw_message_count=len(messages),
    )


def attach_context_archive_sink(
    context_manager: ContextManager,
    *,
    scope: RuntimeScope,
    sink: ContextArchiveSink,
) -> None:
    """Wrap ContextManager.archive offload methods to emit durable ContextArchiveRecords.

    Preserves deep_agent_cli's exact compaction algorithm and backend offload behavior while
    mirroring structured archive metadata (with chain lineage) to the platform sink.
    """
    archive = context_manager.archive
    if getattr(archive, "_platform_sink_attached", False):
        return

    original_offload = archive.offload_history
    original_aoffload = archive.aoffload_history
    emitted_ids: list[str] = []

    def _wrapped_offload(
        messages: list[AnyMessage],
        *,
        session_id: str,
        state_files: Mapping[str, Any] | None = None,
    ) -> tuple[list[AnyMessage], str | None, dict[str, Any]]:
        remaining, path, state_updates = original_offload(messages, session_id=session_id, state_files=state_files)
        if messages:
            record = _build_archive_record(
                scope=scope,
                messages=messages,
                session_id=session_id,
                offload_path=path,
                parent_archive_ids=tuple(emitted_ids[-1:]),
            )
            sink.write_archive(record)
            emitted_ids.append(record.archive_id)
        return remaining, path, state_updates

    async def _wrapped_aoffload(
        messages: list[AnyMessage],
        *,
        session_id: str,
        state_files: Mapping[str, Any] | None = None,
    ) -> tuple[list[AnyMessage], str | None, dict[str, Any]]:
        remaining, path, state_updates = await original_aoffload(
            messages, session_id=session_id, state_files=state_files
        )
        if messages:
            record = _build_archive_record(
                scope=scope,
                messages=messages,
                session_id=session_id,
                offload_path=path,
                parent_archive_ids=tuple(emitted_ids[-1:]),
            )
            sink.write_archive(record)
            emitted_ids.append(record.archive_id)
        return remaining, path, state_updates

    archive.offload_history = _wrapped_offload  # type: ignore[method-assign]
    archive.aoffload_history = _wrapped_aoffload  # type: ignore[method-assign]
    archive._platform_sink_attached = True  # type: ignore[attr-defined]
