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
