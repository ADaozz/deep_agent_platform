"""Application service for Global/Project Memory, Maintenance, Authorized Recall, and Revocation Propagation."""

from __future__ import annotations

import hashlib
import re
import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from packages.contracts.runtime import ContextArchiveRecord, MemoryPolicy
from packages.platform_core.adapters.postgres.archives import list_active_archives, revoke_archives
from packages.platform_core.adapters.postgres.db import PostgresDatabase
from packages.platform_core.adapters.postgres.memory import PostgresMemoryRepository
from packages.platform_core.application.knowledge_service import terms
from packages.platform_core.application.tenancy_service import TenancyService
from packages.platform_core.domain.audit import AuditEvent, AuditOutcome
from packages.platform_core.domain.conversations import Conversation
from packages.platform_core.domain.identity import AuthorizationError, ResourceNotFoundError
from packages.platform_core.domain.memory import (
    ArchiveSummaryEntry,
    MemoryItem,
    MemoryKind,
    MemoryRecallEntry,
    MemoryScope,
)
from packages.platform_core.domain.ports import AuditRepository
from packages.platform_core.domain.tenancy import ProjectRole, TenantContext

_TAGGED_ITEM_RE = re.compile(
    r"^(?:\[(?P<btag>[A-Za-z]{1,8}[-_]\d{1,6}(?:[-_][A-Za-z0-9]{1,8})?)\]\s*[:：\-—]?\s*"
    r"|(?P<ptag>(?:C|DEC|PREF|FACT|RULE|MEM|CON)[-_]\d{1,6}(?:[-_][A-Za-z0-9]{1,8})?)\s*[:：]\s*)"
    r"(?P<body>.+)$",
    re.IGNORECASE,
)
_DENY_RE = re.compile(
    r"(?:取消|作废|废弃|删除|忘掉|忘记|不再适用|否认|撤销|revoke|forget|cancel|retract|no longer)\s*"
    r"(?:之前的|原|约束|规则|偏好|决策|记忆)?\s*"
    r"(?:\[(?P<btag>[A-Za-z0-9_-]{2,40})\]|(?P<ptag>(?:C|DEC|PREF|FACT|RULE|MEM|CON)[-_]\d{1,6}(?:[-_][A-Za-z0-9]{1,8})?))",
    re.IGNORECASE,
)
_EXPLICIT_PREF_RE = re.compile(
    r"^(?:请?记住|以后默认|长期偏好|个人偏好|我的偏好|remember|preference)\s*[:：]?\s*(?P<body>.{4,320})$",
    re.IGNORECASE,
)
_EXPLICIT_CONSTRAINT_RE = re.compile(
    r"^(?:约束|强制约束|规则|constraint|must rule)\s*[:：]\s*(?P<body>.{4,320})$",
    re.IGNORECASE,
)
_EXPLICIT_DECISION_RE = re.compile(
    r"^(?:决策|最终决策|决定|decision)\s*[:：]\s*(?P<body>.{4,320})$",
    re.IGNORECASE,
)
_CODE_TOKEN_RE = re.compile(r"\b[A-Z]{1,8}[-_]\d{1,6}(?:[-_][A-Z0-9]{1,8})?\b")


def _infer_kind_from_tag(tag: str) -> MemoryKind:
    upper = tag.upper()
    if upper.startswith(("PREF",)):
        return MemoryKind.PREFERENCE
    if upper.startswith(("DEC",)):
        return MemoryKind.DECISION
    if upper.startswith(("FACT",)):
        return MemoryKind.FACT
    return MemoryKind.CONSTRAINT


def _stable_key(prefix: str, text_value: str) -> str:
    norm = " ".join(text_value.strip().casefold().split())
    digest = hashlib.sha256(norm.encode("utf-8")).hexdigest()[:12]
    return f"{prefix}_{digest}"


def extract_memory_operations(text_value: str) -> tuple[list[tuple[MemoryKind, str, str]], list[str]]:
    """Deterministically extract chronological (kind, memory_key, content) upserts and denied keys (latest wins)."""
    upserts_by_key: dict[str, tuple[MemoryKind, str, str]] = {}
    denials_set: dict[str, None] = {}

    for raw_line in text_value.splitlines():
        line = raw_line.strip().lstrip("-*• ").strip()
        if len(line) < 4:
            continue

        deny_match = _DENY_RE.search(line)
        if deny_match:
            tag = (deny_match.group("btag") or deny_match.group("ptag") or "").strip().upper()
            if tag:
                upserts_by_key.pop(tag, None)
                denials_set[tag] = None
            continue

        tag_match = _TAGGED_ITEM_RE.search(line)
        if tag_match:
            tag = (tag_match.group("btag") or tag_match.group("ptag") or "").strip().upper()
            body = (tag_match.group("body") or "").strip()
            if tag and body:
                kind = _infer_kind_from_tag(tag)
                denials_set.pop(tag, None)
                upserts_by_key[tag] = (kind, tag, f"{tag}: {body}" if tag not in body.upper() else body)
            continue

        for regex, kind, prefix in (
            (_EXPLICIT_PREF_RE, MemoryKind.PREFERENCE, "PREF"),
            (_EXPLICIT_CONSTRAINT_RE, MemoryKind.CONSTRAINT, "CON"),
            (_EXPLICIT_DECISION_RE, MemoryKind.DECISION, "DEC"),
        ):
            m = regex.match(line)
            if m:
                body = m.group("body").strip()
                key = _stable_key(prefix, body)
                denials_set.pop(key, None)
                upserts_by_key[key] = (kind, key, body)
                break

    return list(upserts_by_key.values()), list(denials_set.keys())


def _score_candidate(query: str, query_terms: set[str], code_tokens: set[str], *, key: str, body: str, exact: bool) -> float:
    haystack = f"{key}\n{body}"
    hay_fold = haystack.casefold()
    q_fold = query.strip().casefold()
    if not q_fold:
        return 0.0

    if exact:
        return 10.0 if q_fold in hay_fold else 0.0

    score = 0.0
    if q_fold in hay_fold:
        score += 4.0

    for code in code_tokens:
        if code.casefold() in hay_fold:
            score += 5.0

    if query_terms:
        doc_terms = terms(haystack)
        overlap = query_terms & doc_terms
        if overlap:
            coverage = len(overlap) / max(len(query_terms), 1)
            score += coverage * 3.0 + min(len(overlap), 6) * 0.25

    return score


class MemoryService:
    """Manages versioned Global/Project Memory, Compaction Archive recall, and revocation propagation."""

    def __init__(
        self,
        *,
        db: PostgresDatabase,
        repo: PostgresMemoryRepository,
        tenancy: TenancyService | None = None,
        audits: AuditRepository | None = None,
    ) -> None:
        self._db = db
        self._repo = repo
        self._tenancy = tenancy
        self._audits = audits

    def _audit(
        self,
        ctx: TenantContext,
        *,
        action: str,
        resource_id: str,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        if self._audits is None:
            return
        self._audits.append(
            ctx,
            AuditEvent(
                audit_id=f"aud_{uuid.uuid4().hex[:20]}",
                tenant_id=ctx.tenant_id,
                principal_id=ctx.principal_id,
                action=action,
                resource_type="memory",
                resource_id=resource_id,
                outcome=AuditOutcome.ALLOW,
                metadata=metadata or {},
            ),
        )

    def _authorize_project(self, ctx: TenantContext, project_id: str, *, write: bool = False) -> bool:
        if self._tenancy is None:
            return True
        role = ProjectRole.EDITOR if write else ProjectRole.VIEWER
        try:
            self._tenancy.require_project_access(ctx, project_id, minimum_role=role)
            return True
        except (AuthorizationError, ResourceNotFoundError):
            return False

    def upsert_memory(
        self,
        ctx: TenantContext,
        *,
        scope: MemoryScope,
        kind: MemoryKind,
        memory_key: str,
        content: str,
        project_id: str | None = None,
        confidence: float = 1.0,
        source_conversation_id: str | None = None,
        source_branch_id: str | None = None,
        source_run_id: str | None = None,
        source_archive_id: str | None = None,
        source_file_ids: Sequence[str] = (),
        expires_at: datetime | None = None,
    ) -> tuple[MemoryItem, str]:
        if scope is MemoryScope.PROJECT:
            if not project_id:
                raise ValueError("Project memory requires project_id")
            if self._tenancy is not None:
                self._tenancy.require_project_access(ctx, project_id, minimum_role=ProjectRole.EDITOR)
        item, outcome = self._repo.upsert_memory(
            ctx,
            scope=scope,
            kind=kind,
            memory_key=memory_key,
            content=content,
            project_id=project_id,
            confidence=confidence,
            source_conversation_id=source_conversation_id,
            source_branch_id=source_branch_id,
            source_run_id=source_run_id,
            source_archive_id=source_archive_id,
            source_file_ids=source_file_ids,
            expires_at=expires_at,
        )
        self._audit(
            ctx,
            action=f"memory.{outcome}",
            resource_id=item.memory_id,
            metadata={"scope": item.scope.value, "kind": item.kind.value, "version": item.version},
        )
        return item, outcome

    def list_memories(
        self,
        ctx: TenantContext,
        *,
        scope: MemoryScope | None = None,
        project_id: str | None = None,
        query: str = "",
        include_inactive: bool = False,
        limit: int = 100,
    ) -> list[MemoryItem]:
        if project_id is not None and not self._authorize_project(ctx, project_id, write=False):
            return []
        items = self._repo.list_memories(
            ctx,
            scope=scope,
            project_id=project_id,
            include_inactive=include_inactive,
            limit=limit,
        )
        # Re-verify live project authorization on returned project-scoped items.
        authorized: list[MemoryItem] = []
        proj_cache: dict[str, bool] = {}
        for item in items:
            if item.scope is MemoryScope.PROJECT and item.project_id:
                allowed = proj_cache.get(item.project_id)
                if allowed is None:
                    allowed = self._authorize_project(ctx, item.project_id, write=False)
                    proj_cache[item.project_id] = allowed
                if not allowed:
                    continue
            if query.strip():
                qf = query.strip().casefold()
                if qf not in item.content.casefold() and qf not in item.memory_key.casefold():
                    continue
            authorized.append(item)
        return authorized

    def edit_memory(
        self,
        ctx: TenantContext,
        memory_id: str,
        *,
        content: str,
        kind: MemoryKind | None = None,
        expires_at: datetime | None = None,
        update_expires: bool = False,
    ) -> MemoryItem:
        current = self._repo.get_memory(ctx, memory_id)
        if current is None:
            raise ResourceNotFoundError(f"Memory '{memory_id}' not found")
        if current.scope is MemoryScope.PROJECT and current.project_id and self._tenancy is not None:
            self._tenancy.require_project_access(ctx, current.project_id, minimum_role=ProjectRole.EDITOR)
        updated = self._repo.edit_memory(
            ctx,
            memory_id,
            content=content,
            kind=kind,
            expires_at=expires_at,
            update_expires=update_expires,
        )
        self._audit(ctx, action="memory.edit", resource_id=updated.memory_id, metadata={"version": updated.version})
        return updated

    def delete_memory(self, ctx: TenantContext, memory_id: str) -> bool:
        current = self._repo.get_memory(ctx, memory_id)
        if current is None:
            return False
        if current.scope is MemoryScope.PROJECT and current.project_id and self._tenancy is not None:
            self._tenancy.require_project_access(ctx, current.project_id, minimum_role=ProjectRole.EDITOR)
        deleted = self._repo.delete_memory(ctx, memory_id)
        if deleted:
            self._audit(ctx, action="memory.delete", resource_id=memory_id)
        return deleted

    def deny_memory_key(
        self,
        ctx: TenantContext,
        *,
        scope: MemoryScope,
        memory_key: str,
        project_id: str | None = None,
    ) -> int:
        if scope is MemoryScope.PROJECT and project_id and self._tenancy is not None:
            self._tenancy.require_project_access(ctx, project_id, minimum_role=ProjectRole.EDITOR)
        count = self._repo.deny_by_key(ctx, scope=scope, memory_key=memory_key, project_id=project_id)
        if count:
            self._audit(ctx, action="memory.deny", resource_id=memory_key, metadata={"count": count})
        return count

    def sweep_expired(self, ctx: TenantContext) -> int:
        return self._repo.sweep_expired(ctx)

    def propagate_revocation(
        self,
        ctx: TenantContext,
        *,
        resource_type: str,
        resource_id: str,
    ) -> dict[str, int]:
        """Propagate resource deletion or revocation to derived memories and compaction archives."""
        revoked_memories = self._repo.propagate_revocation(
            ctx, resource_type=resource_type, resource_id=resource_id
        )
        revoked_archives = 0
        if resource_type == "conversation":
            revoked_archives = revoke_archives(self._db, ctx, conversation_id=resource_id)
        elif resource_type == "branch":
            revoked_archives = revoke_archives(self._db, ctx, branch_id=resource_id)
        elif resource_type == "archive":
            revoked_archives = revoke_archives(self._db, ctx, archive_id=resource_id)
        self._audit(
            ctx,
            action="memory.revoke_propagation",
            resource_id=resource_id,
            metadata={
                "resource_type": resource_type,
                "revoked_memories": revoked_memories,
                "revoked_archives": revoked_archives,
            },
        )
        return {"revoked_memories": revoked_memories, "revoked_archives": revoked_archives}

    def extract_from_turn(
        self,
        ctx: TenantContext,
        *,
        conversation: Conversation,
        branch_id: str,
        run_id: str,
        user_prompt: str,
        source_file_ids: Sequence[str] = (),
    ) -> list[MemoryItem]:
        """Extract durable memories & denials from a completed turn when memory_policy.global_write is enabled."""
        policy = conversation.memory_policy
        if not policy.global_write:
            return []
        upserts, denials = extract_memory_operations(user_prompt)
        if not upserts and not denials:
            return []

        use_project = bool(
            conversation.project_id
            and policy.project_memory
            and self._authorize_project(ctx, conversation.project_id, write=True)
        )
        for denied_key in denials:
            self._repo.deny_by_key(ctx, scope=MemoryScope.GLOBAL, memory_key=denied_key)
            if use_project and conversation.project_id:
                self._repo.deny_by_key(
                    ctx,
                    scope=MemoryScope.PROJECT,
                    memory_key=denied_key,
                    project_id=conversation.project_id,
                )

        saved: list[MemoryItem] = []
        for kind, key, content in upserts:
            target_scope = (
                MemoryScope.PROJECT
                if (use_project and kind in {MemoryKind.CONSTRAINT, MemoryKind.DECISION})
                else MemoryScope.GLOBAL
            )
            target_project = conversation.project_id if target_scope is MemoryScope.PROJECT else None
            item, _ = self._repo.upsert_memory(
                ctx,
                scope=target_scope,
                kind=kind,
                memory_key=key,
                content=content,
                project_id=target_project,
                source_conversation_id=conversation.conversation_id,
                source_branch_id=branch_id,
                source_run_id=run_id,
                source_file_ids=source_file_ids,
            )
            saved.append(item)
        return saved

    def extract_from_archive(
        self,
        ctx: TenantContext,
        *,
        record: ContextArchiveRecord,
        policy: MemoryPolicy,
        project_id: str | None = None,
    ) -> list[MemoryItem]:
        """Distill structured constraints & decisions from a committed compaction archive."""
        if not policy.global_write:
            return []
        corpus = "\n".join([*record.constraints, *record.decisions, record.summary or ""])
        upserts, denials = extract_memory_operations(corpus)
        use_project = bool(
            project_id and policy.project_memory and self._authorize_project(ctx, project_id, write=True)
        )
        for denied_key in denials:
            self._repo.deny_by_key(ctx, scope=MemoryScope.GLOBAL, memory_key=denied_key)
            if use_project and project_id:
                self._repo.deny_by_key(ctx, scope=MemoryScope.PROJECT, memory_key=denied_key, project_id=project_id)

        saved: list[MemoryItem] = []
        for kind, key, content in upserts:
            target_scope = (
                MemoryScope.PROJECT
                if (use_project and kind in {MemoryKind.CONSTRAINT, MemoryKind.DECISION})
                else MemoryScope.GLOBAL
            )
            target_project = project_id if target_scope is MemoryScope.PROJECT else None
            item, _ = self._repo.upsert_memory(
                ctx,
                scope=target_scope,
                kind=kind,
                memory_key=key,
                content=content,
                project_id=target_project,
                source_conversation_id=record.conversation_id,
                source_branch_id=record.branch_id,
                source_archive_id=record.archive_id,
            )
            saved.append(item)
        return saved

    def list_archives(
        self,
        ctx: TenantContext,
        *,
        policy: MemoryPolicy,
        branch_id: str | None = None,
        project_id: str | None = None,
        limit: int = 80,
    ) -> list[ArchiveSummaryEntry]:
        if not policy.archive_recall:
            return []
        allowed_projects: tuple[str, ...] = ()
        if project_id and policy.project_memory and self._authorize_project(ctx, project_id, write=False):
            allowed_projects = (project_id,)
        return list_active_archives(
            self._db,
            ctx,
            branch_id=branch_id,
            include_cross_session=bool(policy.allows_cross_session_recall),
            allowed_project_ids=allowed_projects,
            limit=limit,
        )

    def recall(
        self,
        ctx: TenantContext,
        *,
        query: str,
        policy: MemoryPolicy,
        branch_id: str | None = None,
        project_id: str | None = None,
        include_archives: bool = True,
        exact: bool = False,
        limit: int = 8,
    ) -> list[MemoryRecallEntry]:
        """Search authorized long-term memories and compaction archives without leaking revoked/expired/isolated data."""
        clean_query = query.strip()
        if not clean_query:
            return []

        q_terms = terms(clean_query)
        code_tokens = set(_CODE_TOKEN_RE.findall(clean_query.upper()))

        allowed_projects: tuple[str, ...] = ()
        if project_id and policy.project_memory and self._authorize_project(ctx, project_id, write=False):
            allowed_projects = (project_id,)

        scored_memories: list[tuple[float, MemoryItem]] = []
        active_memory_keys: set[str] = set()
        if policy.global_read or allowed_projects:
            # Project-only conversations still respect global_read=False by excluding scope='global'.
            candidates = self._repo.list_active_candidates(
                ctx,
                include_global=bool(policy.global_read),
                allowed_project_ids=allowed_projects if (policy.global_read or policy.project_memory) else (),
            )
            for item in candidates:
                active_memory_keys.add(item.memory_key.upper())
                score = _score_candidate(
                    clean_query,
                    q_terms,
                    code_tokens,
                    key=item.memory_key,
                    body=item.content,
                    exact=exact,
                )
                if score > 0:
                    key_exact_boost = 1.0 if item.memory_key.casefold() == clean_query.casefold() else 0.35
                    scored_memories.append((score + key_exact_boost + min(item.version, 20) * 0.02, item))

        tombstoned_keys = self._repo.list_tombstoned_keys(ctx)
        # Prevent stale zombie recall from historical archives if the query directly targets a deleted/revoked key.
        query_targets_tombstone = (
            clean_query.upper() in tombstoned_keys
            or (bool(code_tokens) and code_tokens.issubset(tombstoned_keys))
        )

        scored_archives: list[tuple[float, ArchiveSummaryEntry, str]] = []
        if include_archives and policy.archive_recall and not query_targets_tombstone:
            archives = list_active_archives(
                self._db,
                ctx,
                branch_id=branch_id,
                include_cross_session=bool(policy.allows_cross_session_recall),
                allowed_project_ids=allowed_projects,
            )
            for arch in archives:
                filtered_constraints = [
                    c for c in arch.constraints if not any(tk in c.upper() for tk in tombstoned_keys)
                ]
                filtered_decisions = [
                    d for d in arch.decisions if not any(tk in d.upper() for tk in tombstoned_keys)
                ]
                body_parts = [
                    *(f"约束: {c}" for c in filtered_constraints),
                    *(f"决策: {d}" for d in filtered_decisions),
                    arch.summary_text,
                ]
                combined = "\n".join(part for part in body_parts if part.strip())
                if not combined:
                    continue
                score = _score_candidate(
                    clean_query,
                    q_terms,
                    code_tokens,
                    key=arch.archive_id,
                    body=combined,
                    exact=exact,
                )
                if score > 0:
                    # Prefer current-branch archives slightly among archives, while keeping active versioned memories above stale snapshots.
                    if branch_id and arch.branch_id == branch_id:
                        score += 0.15
                    scored_archives.append((score, arch, combined))

        # Merge and format top hits with distinct M1.. and A1.. keys.
        combined_ranked: list[tuple[float, str, Any]] = [
            *((score, "memory", item) for score, item in scored_memories),
            *((score, "archive", (arch, text_body)) for score, arch, text_body in scored_archives),
        ]
        combined_ranked.sort(key=lambda entry: -entry[0])

        results: list[MemoryRecallEntry] = []
        m_idx = 0
        a_idx = 0
        for score, kind, payload in combined_ranked[:limit]:
            if kind == "memory":
                item = payload
                m_idx += 1
                results.append(
                    MemoryRecallEntry(
                        key=f"M{m_idx}",
                        source_type="memory",
                        record_id=item.memory_id,
                        scope=item.scope.value,
                        kind=item.kind.value,
                        memory_key=item.memory_key,
                        content=item.content,
                        version=item.version,
                        score=round(score, 4),
                        conversation_id=item.source_conversation_id,
                        branch_id=item.source_branch_id,
                        project_id=item.project_id,
                        source_file_ids=item.source_file_ids,
                        updated_at=item.updated_at,
                    )
                )
            else:
                arch, text_body = payload
                a_idx += 1
                results.append(
                    MemoryRecallEntry(
                        key=f"A{a_idx}",
                        source_type="archive",
                        record_id=arch.archive_id,
                        scope="branch_archive" if (branch_id and arch.branch_id == branch_id) else "archive",
                        kind="compaction_archive",
                        memory_key=arch.checkpoint_ref,
                        content=text_body[:1500],
                        version=1,
                        score=round(score, 4),
                        conversation_id=arch.conversation_id,
                        branch_id=arch.branch_id,
                        project_id=arch.project_id,
                        checkpoint_ref=arch.checkpoint_ref,
                        updated_at=arch.created_at,
                    )
                )
        return results
