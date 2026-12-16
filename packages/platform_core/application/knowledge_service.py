"""Extractive answers. Hashed lexical vectors select candidates, exact terms verify them."""

import hashlib
import re
import subprocess
import threading
from functools import lru_cache
from pathlib import Path
from time import monotonic
from weakref import WeakValueDictionary

from packages.platform_core.domain.identity import AuthorizationError, ResourceNotFoundError
from packages.platform_core.domain.rbac import AuthorizationResolver
from packages.platform_core.domain.scope import OrgPermission
from packages.platform_core.domain.tenancy import ProjectRole


def terms(value):
    words = set()
    # A term set ignores frequency. Expand each distinct CJK token only once.
    for token in set(re.findall(r"[a-z0-9]+|[\u3400-\u9fff]+", value.casefold())):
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


def _bucket(word):
    return int.from_bytes(hashlib.blake2s(word.encode(), digest_size=4).digest()) % 384


def vector(words, bucket=_bucket):
    result = [0] * 384
    for word in words:
        result[bucket(word)] += 1
    return result


class KnowledgeService:
    def __init__(self, index, files, parse, formats, qa=None, tenancy=None, quota_check=None):
        self.qa = qa
        self.index = index
        self.files = files
        self.parse = parse
        self.formats = formats
        self.tenancy = tenancy
        self._quota_check = quota_check
        self._index_locks_guard = threading.Lock()
        self._index_locks = WeakValueDictionary()

    def _tenant_index_lock(self, tenant_id: str) -> threading.Lock:
        with self._index_locks_guard:
            return self._index_locks.setdefault(tenant_id, threading.Lock())

    def _authorize_write(self, ctx, visibility, project_id=None, owner=None):
        if visibility == "tenant":
            AuthorizationResolver.require_org_permission(ctx, OrgPermission.MANAGE_PUBLIC_KNOWLEDGE)
        elif visibility == "project":
            if not project_id or not project_id.strip():
                raise ValueError("Project knowledge space requires project_id")
            return self.tenancy.require_project_access(ctx, project_id.strip(), minimum_role=ProjectRole.PROJECT_ADMIN)
        elif visibility != "personal":
            raise ValueError("visibility must be 'personal', 'project', or 'tenant'")
        elif owner is not None and owner != ctx.principal_id:
            raise AuthorizationError("Only the owner can modify a personal knowledge space")

    def _writable_space(self, ctx, space):
        row = self.index.require_space(ctx, space)
        return self._authorize_write(ctx, row["visibility"], row["project_id"], row["principal_id"])

    def create_space(
        self,
        ctx,
        name: str,
        *,
        visibility: str = "personal",
        project_id: str | None = None,
    ) -> dict[str, object]:
        visibility = (visibility or "").strip().lower()
        self._authorize_write(ctx, visibility, project_id)
        if self._quota_check is not None:
            self._quota_check(ctx, "knowledge_spaces")
        return self.index.create(ctx, name, visibility=visibility, project_id=project_id)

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

    def remove(self, ctx, space, file_id):
        self._writable_space(ctx, space)
        return self.index.remove(ctx, space, file_id)

    def include(self, ctx, space, file_id):
        self._writable_space(ctx, space)
        item = self.files.get_file(ctx, file_id)
        if item.owner_principal_id != ctx.principal_id or item.source not in {"upload", "knowledge"}:
            raise ResourceNotFoundError("File not found")
        self.index.include(ctx, space, file_id)

    def upload(self, ctx, space, workspace_id, filename, data):
        project = self._writable_space(ctx, space)
        if Path(filename).suffix.lower() not in self.formats:
            raise ValueError("Unsupported document")
        item = self.files.upload_file(
            ctx, workspace_id=workspace_id, filename=filename, data=data, source="knowledge",
            authorized_project_write=project is not None and project.workspace_id == workspace_id,
        )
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
        def chunks():
            # Both caches belong to this stream only. Repeated text still emits one row per location.
            bucket = lru_cache(maxsize=8192)(_bucket)

            @lru_cache(maxsize=256)
            def embed(body):
                return vector(terms(body), bucket)

            with self.files.open_version(ctx, file_id) as (live, stream):
                if live.sha256 != item.sha256:
                    raise ValueError("Version mismatch")
                for location, body in self.parse(item.filename, stream):
                    yield location, body, embed(body)

        try:
            return self.index.store(ctx, item, chunks())
        except (ValueError, subprocess.SubprocessError, ResourceNotFoundError):
            self.index.progress(ctx, item, "unreadable", 0)
            return False

    def is_supported_filename(self, filename: str) -> bool:
        return Path(filename).suffix.lower() in self.formats

    def list_documents(self, ctx, space) -> tuple[list[dict[str, object]], list[str]]:
        """List space documents and identify legacy 'unsupported' items whose format is now supported."""
        docs = self.index.documents(ctx, space)
        requeue_ids: list[str] = []
        for doc in docs:
            if not doc.get("indexed") and doc.get("state") == "unsupported" and self.is_supported_filename(str(doc.get("filename") or "")):
                doc["state"] = "pending"
                requeue_ids.append(str(doc["file_id"]))
        return docs, requeue_ids

    def index_documents(self, ctx, space):
        def pending():
            docs, _ = self.list_documents(ctx, space)
            return [doc for doc in docs if not doc["indexed"] and doc["state"] != "ready"]

        # A scoped read must not queue behind another user's unrelated parser.
        # Only pending work needs serialization and a fresh visibility/state check.
        unavailable = {"unsupported", "unreadable"}
        docs = pending()
        if all(doc["state"] in unavailable for doc in docs):
            return [doc["filename"] for doc in docs]
        with self._tenant_index_lock(ctx.tenant_id):
            deadline = monotonic() + 30
            return [
                doc["filename"] for doc in pending()
                if doc["state"] in unavailable
                or monotonic() >= deadline
                or not self.index_file(ctx, doc["file_id"])
            ]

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
