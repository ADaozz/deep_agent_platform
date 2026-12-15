from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

from packages.platform_core.application import knowledge_service as knowledge


def test_reuses_work_in_one_document_without_retaining_content_or_idle_locks(monkeypatch):
    item = SimpleNamespace(source="knowledge", filename="a.txt", sha256="v")
    files = SimpleNamespace(get_file=lambda *_: item, open_version=lambda *_: nullcontext((item, None)))
    stored = []
    service = knowledge.KnowledgeService(
        SimpleNamespace(store=lambda _, item, chunks: stored.extend(chunks)),
        files, lambda *_: ((f"行 {i}", "长段落") for i in range(1000)), {".txt"},
    )
    tokenize = Mock(wraps=knowledge.terms)
    monkeypatch.setattr(knowledge, "terms", tokenize)
    for fid in ("a", "b"):
        service.index_file(None, fid)
    assert len(stored) == 2000
    assert tokenize.call_count == 2
    with service._tenant_index_lock("one") as _:
        assert service._tenant_index_lock("one").locked()
        assert not service._tenant_index_lock("two").locked()
    assert not service._index_locks
