"""Extractive answers. Hashed lexical vectors select candidates, exact terms verify them."""

import hashlib
import re
import subprocess
import threading
from pathlib import Path
from time import monotonic

from packages.platform_core.domain.identity import AuthorizationError, ResourceNotFoundError
from packages.platform_core.domain.tenancy import ProjectRole


def terms(value):
    words = set()
    for token in re.findall(r"[a-z0-9]+|[\u3400-\u9fff]+", value.casefold()):
        if token.isascii():
            words.add(token)
        else:
            words.update(token[i : i + 2] for i in range(len(token) - 1))
    return words - {
        "多少",
        "是多",
        "是哪",
        "哪一",
        "一天",
        "什么",
        "如何",
        "请问",
        "的是",
        "the",
        "is",
        "of",
        "what",
        "how",
        "many",
    }


def question_terms(question: str) -> set[str]:
    # Strip question scaffolding before generating bigrams across word boundaries.
    content = re.sub(r"请问|是多少元|是多少|是哪一天|是什么|什么时候|多少|如何|的|是", " ", question)
    return terms(content)


def supported(query: set[str], evidence: set[str]) -> bool:
    # Allow intervening words, but never drop an unmatched subject to answer
    # a question just because it shares a common attribute with a different one.
    matches = query & evidence

    def units(tokens):
        return {unit for token in tokens for unit in ([token] if token.isascii() else token)}

    return bool(matches) and units(matches) == units(query)


def vector(words):
    result = [0] * 384
    for word in words:
        result[int.from_bytes(hashlib.blake2s(word.encode(), digest_size=4).digest()) % 384] += 1
    return result


class KnowledgeService:
    def __init__(self, index, files, parse, formats, qa=None, tenancy=None):
        self.qa = qa
        self.index = index
        self.files = files
        self.parse = parse
        self.formats = formats
        self.tenancy = tenancy
        self._index_locks_guard = threading.Lock()
        self._index_locks: dict[str, threading.Lock] = {}

    def _tenant_index_lock(self, tenant_id: str) -> threading.Lock:
        with self._index_locks_guard:
            lock = self._index_locks.get(tenant_id)
            if lock is None:
                lock = threading.Lock()
                self._index_locks[tenant_id] = lock
            return lock

    def create_space(
        self,
        ctx,
        name: str,
        *,
        visibility: str = "personal",
        project_id: str | None = None,
    ) -> dict[str, object]:
        from packages.platform_core.domain.rbac import AuthorizationResolver
        from packages.platform_core.domain.scope import OrgPermission, ProjectPermission

        vis = (visibility or "").strip().lower()
        if vis not in {"personal", "project", "tenant"}:
            raise ValueError("visibility must be 'personal', 'project', or 'tenant'")
        if vis == "tenant":
            AuthorizationResolver.require_org_permission(ctx, OrgPermission.MANAGE_PUBLIC_KNOWLEDGE)
        elif vis == "project":
            if not project_id or not project_id.strip():
                raise ValueError("Project knowledge space requires project_id")
            if self.tenancy is not None:
                proj = self.tenancy.get_project(ctx, project_id.strip())
                pm = self.tenancy.get_project_member(ctx, proj.project_id, ctx.principal_id)
                AuthorizationResolver.require_project_permission(
                    ctx,
                    project_tenant_id=proj.tenant_id,
                    membership=pm,
                    permission=ProjectPermission.MANAGE_RESOURCES,
                )
        return self.index.create(ctx, name, visibility=vis, project_id=project_id)

    def bind_project_space(self, ctx, project_id: str, space_id: str) -> dict[str, str]:
        if self.tenancy is not None:
            self.tenancy.require_project_access(ctx, project_id, minimum_role=ProjectRole.PROJECT_ADMIN)
        return self.index.bind_project_space(ctx, project_id, space_id)

    def unbind_project_space(self, ctx, project_id: str, space_id: str) -> None:
        if self.tenancy is not None:
            self.tenancy.require_project_access(ctx, project_id, minimum_role=ProjectRole.PROJECT_ADMIN)
        self.index.unbind_project_space(ctx, project_id, space_id)

    def list_spaces(self, ctx, *, project_id: str | None = None) -> list[dict[str, str]]:
        if project_id and self.tenancy is not None:
            self.tenancy.require_project_access(ctx, project_id, minimum_role=ProjectRole.VIEWER)
        if project_id is not None:
            return self.index.spaces(ctx, project_id=project_id)
        return self.index.spaces(ctx)

    def project_spaces(self, ctx, project_id: str) -> list[dict[str, str]]:
        if self.tenancy is not None:
            self.tenancy.require_project_access(ctx, project_id, minimum_role=ProjectRole.VIEWER)
        return self.index.project_spaces(ctx, project_id)

    def bound_project_space_ids(self, ctx, project_id: str) -> tuple[str, ...]:
        if self.tenancy is not None:
            try:
                self.tenancy.require_project_access(ctx, project_id, minimum_role=ProjectRole.VIEWER)
            except (AuthorizationError, ResourceNotFoundError):
                return ()
        return self.index.project_space_ids(ctx, project_id)

    def include(self, ctx, space, file_id):
        item = self.files.get_file(ctx, file_id)
        if item.owner_principal_id != ctx.principal_id or item.source not in {"upload", "knowledge"}:
            raise ResourceNotFoundError("File not found")
        self.index.include(ctx, space, file_id)

    def upload(self, ctx, space, workspace_id, filename, data):
        import inspect

        self.index.require_space(ctx, space)
        if Path(filename).suffix.lower() not in self.formats:
            raise ValueError("Unsupported document")
        upload_kwargs = {
            "workspace_id": workspace_id,
            "filename": filename,
            "data": data,
            "source": "knowledge",
        }
        if self.tenancy is not None and "authorized_project_write" in inspect.signature(self.files.upload_file).parameters:
            sp_meta = next((s for s in self.index.spaces(ctx) if s.get("space_id") == space), None)
            if sp_meta and sp_meta.get("visibility") == "project" and sp_meta.get("project_id"):
                proj = self.tenancy.require_project_access(
                    ctx, str(sp_meta["project_id"]), minimum_role=ProjectRole.EDITOR
                )
                if proj.workspace_id == workspace_id:
                    upload_kwargs["authorized_project_write"] = True
        item = self.files.upload_file(ctx, **upload_kwargs)
        self.index.include(ctx, space, item.file_id)
        return {"file_id": item.file_id}

    def index_file(self, ctx, file_id):
        item = self.files.get_file(ctx, file_id)
        if item.source not in {"upload", "knowledge"}:
            raise ResourceNotFoundError("File not found")
        if item.source == "upload" and item.owner_principal_id != ctx.principal_id:
            raise ResourceNotFoundError("File not found")
        if Path(item.filename).suffix.lower() not in self.formats:
            self.index.progress(ctx, item, "unsupported", 0)
            return False
        try:

            def chunks():
                with self.files.open_version(ctx, file_id) as (live, stream):
                    if live.sha256 != item.sha256:
                        raise ValueError("Version mismatch")
                    for location, body in self.parse(item.filename, stream):
                        yield location, body, vector(terms(body))

            return self.index.store(ctx, item, chunks())
        except (ValueError, subprocess.SubprocessError, ResourceNotFoundError):
            self.index.progress(ctx, item, "unreadable", 0)
            return False

    def index_documents(self, ctx, space):
        with self._tenant_index_lock(ctx.tenant_id):
            skipped = []
            deadline = monotonic() + 30
            for doc in self.index.documents(ctx, space):
                if doc["indexed"]:
                    continue
                if (
                    monotonic() >= deadline
                    or doc["state"] in {"unreadable", "unsupported"}
                    or not self.index_file(ctx, doc["file_id"])
                ):
                    skipped.append(doc["filename"])
            return skipped

    def ask(self, ctx, space, question):
        skipped = self.index_documents(ctx, space)
        query = question_terms(question)
        if self.qa and self.qa.visible(ctx):
            return {**self.qa.ask(ctx, space, question), "skipped": skipped}
        ranked = []
        if query:
            for hit in self.index.nearest(ctx, space, vector(query)):
                evidence = terms(hit["text"])
                if supported(query, evidence):
                    ranked.append((len(query & evidence), hit))
        ranked.sort(key=lambda pair: -pair[0])
        hits = [hit for score, hit in ranked[:5] if score == ranked[0][0]]
        return {
            "answer": "\n".join(h["text"] for h in hits) or "未找到相关依据。",
            "citations": hits,
            "skipped": skipped,
        }
