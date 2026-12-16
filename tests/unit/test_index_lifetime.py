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


def test_ready_scope_is_not_queued_behind_another_document_in_the_tenant():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    tenant = SimpleNamespace(tenant_id="org")
    started, release = Event(), Event()
    states = {"slow": "pending", "ready": "ready"}

    def documents(ctx, space):
        return [{"file_id": space, "filename": space, "indexed": False, "state": states[space]}]

    def index(ctx, fid):
        started.set()
        assert release.wait(5)
        states[fid] = "ready"
        return True

    service = knowledge.KnowledgeService(SimpleNamespace(documents=documents), None, None, {".txt"})
    service.index_file = Mock(side_effect=index)
    with ThreadPoolExecutor(max_workers=3) as pool:
        def submit(space):
            return pool.submit(service.index_documents, tenant, space)

        first = submit("slow")
        assert started.wait(2)
        try:
            second = submit("slow")
            assert submit("ready").result(timeout=1) == []
        finally:
            release.set()
        assert first.result(timeout=2) == second.result(timeout=2) == []
    service.index_file.assert_called_once_with(tenant, "slow")
    assert not service._index_locks


def test_repeated_tokens_and_rare_characters_keep_exact_lexical_semantics():
    repeated = "降雨量和湿度。降雨量和湿度。TEST test HOW many The 123 123 \u3400我。请问"
    assert knowledge.terms(repeated) == {"降雨", "雨量", "量和", "和湿", "湿度", "test", "123", "\u3400我"}
    assert knowledge.terms("一 我 , THE what of") == set()
    assert knowledge.terms("whatfoo一二三\U0001f30a四五六 99") == {"whatfoo", "一二", "二三", "四五", "五六", "99"}
