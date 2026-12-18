import pytest

from packages.platform_core.application.rag import fuse, verified_answer


def test_reciprocal_rank_fusion_is_by_versioned_source():
    a, b, c = ({"source_id": key} for key in "abc")
    assert fuse([a, b], [c, b])[0] == b
    assert len(fuse([a, b], [b, c])) == 3


def test_untrusted_claims_need_exact_evidence_and_verification():
    hit = {"text": "杭州每晚 480 元。", "source_id": "f/v/1"}
    claim = {"text": "杭州住宿上限为 480 元。", "sources": [{"id": 1, "quote": "每晚 480 元"}]}
    assert verified_answer([claim], [hit], [True])["citations"] == [hit]
    assert not verified_answer([claim], [hit], [False])["citations"]
    for source in [{"id": 2, "quote": "每晚 480 元"}, {"id": 1, "quote": "每晚 500 元"}]:
        with pytest.raises(ValueError):
            verified_answer([dict(claim, sources=[source])], [hit], [True])


def test_revocation_during_generation_stops_review_and_delivery():
    from unittest.mock import Mock

    from packages.platform_core.application.rag import HybridQA
    from packages.platform_core.domain.identity import AuthorizationError
    from packages.platform_core.domain.tenancy import TenantContext, TenantRole

    ctx = TenantContext("t", "u", TenantRole.MEMBER)
    permissions = Mock(side_effect=[ctx, AuthorizationError("revoked")])
    index = Mock()
    index.missing.return_value = []
    hit = {
        "file_id": "f",
        "version_id": "v",
        "text": "上限为 480 元。",
        "location": "P1",
        "filename": "doc",
        "source_id": "1",
    }
    index.hybrid.return_value = ([hit], [])
    index.documents.return_value = [hit]
    inference = Mock()
    inference.embed.return_value = [[1]]
    inference.rank.return_value = [1]
    factory = Mock()
    factory.build_model.return_value.client.invoke.return_value.text = (
        '{"claims":[{"text":"480 元","sources":[{"id":1,"quote":"480 元"}]}]}'
    )
    qa = HybridQA(index, inference, factory, "model", "generation", permissions)
    with pytest.raises(AuthorizationError):
        qa.ask(ctx, "base", "上限")
    assert factory.build_model.call_count == 1


def test_retrieval_backfills_the_checked_snapshot_only_once():
    from types import SimpleNamespace
    from unittest.mock import Mock

    from packages.platform_core.application.rag import HybridQA

    first = SimpleNamespace(filename="x", location="a", body="甲")
    index = Mock()
    index.missing.return_value = [first]
    index.hybrid.return_value = [], []
    inference = Mock()
    inference.embed.return_value = [[1]]
    qa = HybridQA(index, inference, None, None, "v1", None)
    assert qa.retrieve("owner", "space", "q") == []
    index.missing.assert_called_once_with("owner", "space", "v1", limit=17)
    assert next(iter(index.project.call_args.args[-1]))[0] is first
    index.reset_mock()
    index.missing.return_value = [first] * 17
    index.unembedded_candidates.return_value = []
    assert qa.retrieve("owner", "space", "q") == []
    index.project.assert_not_called()
    index.unembedded_candidates.assert_called_once()


def test_rerank_skips_singleton_and_truncates_passages():
    from unittest.mock import Mock

    from packages.platform_core.application.rag import RERANK_PASSAGE_MAX_CHARS, HybridQA

    index = Mock()
    inference = Mock()
    inference.rank.return_value = [0.2, 0.9]
    qa = HybridQA(index, inference, Mock(), None, "v1", None)

    assert qa.visible("ctx") is False

    # Single candidate skips inference.rank completely.
    one = [{"file_id": "f1", "filename": "a.md", "location": "L1", "text": "单条命中", "source_id": "s1"}]
    assert qa._rerank("问题", one) == one
    inference.rank.assert_not_called()

    # Multi-candidate rerank truncates passages to RERANK_PASSAGE_MAX_CHARS.
    two = [
        {"file_id": "f1", "filename": "a.md", "location": "L1", "text": "甲" * 1200, "source_id": "s1"},
        {"file_id": "f2", "filename": "b.md", "location": "L2", "text": "乙" * 1200, "source_id": "s2"},
    ]
    ranked = qa._rerank("问题", two)
    assert [h["source_id"] for h in ranked] == ["s2", "s1"]
    sent_passages = inference.rank.call_args.args[1]
    assert all(len(p) == RERANK_PASSAGE_MAX_CHARS for p in sent_passages)


def test_retrieve_exact_code_fast_path_vs_compound_query():
    from types import SimpleNamespace
    from unittest.mock import Mock

    from packages.platform_core.application.agent_knowledge import _retrieve

    g600 = {
        "source_id": "f/v/1",
        "filename": "doc.md",
        "location": "第600章",
        "text": "[G-600-045] 计划生成3884条，最终有效唯一提交3836条，最终未恢复量按预期值减最终唯一提交量计算，不能作为完整率分子。",
    }
    end_marker = {
        "source_id": "f/v/2",
        "filename": "doc.md",
        "location": "归档结束",
        "text": "全文结束标识：ORCHID-END-6842。",
    }

    index = Mock()
    index.passages.return_value = [g600]
    qa = Mock()
    qa.retrieve.return_value = [end_marker]
    service = SimpleNamespace(index=index, qa=qa)

    # Pure needle question about G-600-045 is fully covered by exact hit -> skips HybridQA rerank!
    fast = _retrieve(service, "ctx", ("spc",), "G-600-045 的最终完整率与未恢复量是多少？请给出计算依据。", exact=False)
    assert fast == [g600]
    qa.retrieve.assert_not_called()

    # Compound question asking an uncovered second topic ("全文结束标识") still triggers HybridQA and merges!
    compound = _retrieve(
        service,
        "ctx",
        ("spc",),
        "G-600-045 的最终完整率与未恢复量是多少？另外这份档案的全文结束标识是什么？",
        exact=False,
    )
    assert [h["source_id"] for h in compound] == ["f/v/1", "f/v/2"]
    qa.retrieve.assert_called_once()

    # 1-hop code reference expansion: AX-019 -> REL-811 without calling reranker!
    ax1 = {"source_id": "f/v/10", "filename": "doc.md", "location": "第121章", "text": "[G-121-000] 事故 AX-019 预期12000。"}
    ax2 = {"source_id": "f/v/11", "filename": "doc.md", "location": "第290章", "text": "[G-290-000] AX-019 永久修复编号 REL-811。"}
    rel = {"source_id": "f/v/12", "filename": "doc.md", "location": "第410章", "text": "[G-410-000] REL-811 v8.4.2 2026-10-19。"}
    index2 = Mock()
    index2.passages.side_effect = lambda _c, _s, exact="": (
        [ax1, ax2] if exact == "AX-019" else [ax2, rel] if exact == "REL-811" else []
    )
    qa2 = Mock()
    svc2 = SimpleNamespace(index=index2, qa=qa2)
    chained = _retrieve(svc2, "ctx", ("spc",), "事故 AX-019 的完整率、根因和永久修复版本日期是什么？", exact=False)
    assert [h["source_id"] for h in chained] == ["f/v/10", "f/v/11", "f/v/12"]
    qa2.retrieve.assert_not_called()
