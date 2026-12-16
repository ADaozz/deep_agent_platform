"""Block 2 hardening tests: cold retrieval, cross-document diversity, memory truncation & revocation."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

from packages.contracts.runtime import MemoryPolicy
from packages.platform_core.adapters.models.retrieval import QwenRetrieval
from packages.platform_core.application.memory_service import MemoryService
from packages.platform_core.application.rag import HybridQA
from packages.platform_core.domain.tenancy import TenantContext, TenantRole


def _ctx(principal: str = "usr_alice") -> TenantContext:
    return TenantContext(
        tenant_id="ten_1",
        principal_id=principal,
        role=TenantRole.MEMBER,
    )


def test_hybrid_qa_cold_query_stays_nonblocking_and_diversifies_docs() -> None:
    """When >16 chunks are missing, HybridQA avoids blocking embed and returns diverse multi-doc results."""
    missing_rows = [
        SimpleNamespace(
            tenant_id="ten_1",
            principal_id="usr_alice",
            file_id="f_a" if i < 10 else "f_b",
            version_id="v1",
            ordinal=i,
            filename="doc_a.md" if i < 10 else "doc_b.md",
            location=f"p{i}",
            body=f"content {i}",
        )
        for i in range(17)
    ]
    candidates = [
        {"file_id": "f_a", "version_id": "v1", "filename": "doc_a.md", "location": f"p{i}", "text": f"a{i}", "source_id": f"a/{i}"}
        for i in range(8)
    ] + [
        {"file_id": "f_b", "version_id": "v1", "filename": "doc_b.md", "location": f"p{i}", "text": f"b{i}", "source_id": f"b/{i}"}
        for i in range(4)
    ]

    index = MagicMock()
    index.missing.return_value = missing_rows
    index.unembedded_candidates.return_value = candidates

    inference = MagicMock()
    inference.embed.side_effect = lambda texts, query=False: [[0.1] * 4 for _ in texts]
    # Score f_a slightly higher than f_b to ensure diversity cap (<=4 per file first) brings f_b into top 10.
    inference.rank.side_effect = lambda q, passages: [1.0 - idx * 0.01 for idx in range(len(passages))]

    qa = HybridQA(index, inference, MagicMock(), "m1", "gen1", lambda p, t: _ctx(p))
    hits = qa.retrieve(_ctx(), "base", "budget report")

    # Does not stall cold queries with synchronous projection when >16 chunks are unembedded.
    assert index.project.call_count == 0
    assert len(hits) == 10
    # First 8 slots include at most 4 from f_a plus all 4 from f_b before backfilling remaining f_a slots.
    file_ids_top8 = [h["file_id"] for h in hits[:8]]
    assert file_ids_top8.count("f_a") == 4
    assert file_ids_top8.count("f_b") == 4


def test_hybrid_qa_viewer_project_failure_falls_back_to_unembedded_candidates() -> None:
    """Read-only viewers without search_index INSERT still get reranked lexical candidates."""
    missing_rows = [
        SimpleNamespace(
            tenant_id="ten_1",
            principal_id="usr_owner",
            file_id="f_1",
            version_id="v1",
            ordinal=0,
            filename="shared.md",
            location="p1",
            body="quarterly target",
        )
    ]
    index = MagicMock()
    index.missing.return_value = missing_rows
    index.project.side_effect = PermissionError("new row violates row-level security policy")
    index.unembedded_candidates.return_value = [
        {"file_id": "f_1", "version_id": "v1", "filename": "shared.md", "location": "p1", "text": "quarterly target", "source_id": "f_1/0"}
    ]
    inference = MagicMock()
    inference.embed.return_value = [[0.2] * 4]
    inference.rank.return_value = [0.9]

    qa = HybridQA(index, inference, MagicMock(), "m1", "gen1", lambda p, t: _ctx(p))
    hits = qa.retrieve(_ctx("usr_viewer"), "spc_1", "quarterly target")
    assert len(hits) == 1
    assert hits[0]["file_id"] == "f_1"


def test_retrieval_inference_truncates_and_batches_at_16() -> None:
    """QwenRetrieval uses persistent pooled client, batch size 16, and 2048-char truncation."""
    client = MagicMock()
    seen_payloads: list[dict] = []

    def fake_post(url: str, *, json: dict):
        seen_payloads.append(json)
        resp = MagicMock()
        resp.status_code = 200
        vec = [1.0] + [0.0] * 1023
        resp.json.return_value = [vec for _ in json["texts"]]
        return resp

    client.post.side_effect = fake_post
    inf = QwenRetrieval(28999)
    inf._client = client
    long_texts = ["x" * 3000 for _ in range(20)]
    out = inf.embed(long_texts)

    assert len(out) == 20
    assert [len(p["texts"]) for p in seen_payloads] == [16, 4]
    assert all(len(t) == 2048 for p in seen_payloads for t in p["texts"])


def test_memory_recall_queries_tombstones_once_and_truncates_embedding_input() -> None:
    """MemoryService.recall() passes tombstones to search_conversations (single DB read) & truncates embed text."""
    repo = MagicMock()
    repo.list_tombstoned_records.return_value = ({"SECRET_KEY"}, {"secret_token_999"})
    repo.search_active_hybrid.return_value = []
    repo.search_conversations.return_value = [
        {
            "node_id": "n1",
            "conversation_id": "c_old",
            "branch_id": "b1",
            "role": "assistant",
            "content": "clean answer about roadmap",
            "conversation_title": "Roadmap",
            "project_id": None,
            "created_at": datetime.now(UTC),
        }
    ]
    archives = MagicMock()
    archives.list_active.return_value = []

    embed_calls: list[tuple[list[str], bool]] = []

    def fake_embedder(texts: list[str], is_query: bool = False) -> list[list[float]]:
        embed_calls.append((texts, is_query))
        return [[0.1] * 1024 for _ in texts]

    svc = MemoryService(repo=repo, archives=archives, embedder=fake_embedder)
    hits = svc.recall(
        _ctx(),
        query="roadmap " + ("z" * 3000),
        policy=MemoryPolicy(global_read=True, global_write=True, archive_recall=True),
        include_conversations=True,
    )

    assert repo.list_tombstoned_records.call_count == 1
    assert len(embed_calls) == 1
    assert len(embed_calls[0][0][0]) <= 2048
    assert len(hits) == 1
    assert hits[0].source_type == "conversation"


def test_propagate_member_revocation_revokes_both_memories_and_archives() -> None:
    """Removing a member from a project or org revokes BOTH their memories and context archives."""
    repo = MagicMock()
    repo.revoke_for_member.return_value = 3
    archives = MagicMock()
    archives.revoke.return_value = 2
    archives.revoke_all_for_principal.return_value = 4

    svc = MemoryService(repo=repo, archives=archives)
    removed_proj = svc.propagate_member_revocation(
        _ctx("usr_admin"), target_principal_id="usr_bob", project_id="prj_1"
    )
    assert removed_proj == {"revoked_memories": 3, "revoked_archives": 2}
    archives.revoke.assert_called_once()

    removed_org = svc.propagate_member_revocation(
        _ctx("usr_admin"), target_principal_id="usr_bob", project_id=None
    )
    assert removed_org == {"revoked_memories": 3, "revoked_archives": 4}
    archives.revoke_all_for_principal.assert_called_once()
