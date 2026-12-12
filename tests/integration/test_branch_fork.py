"""Exercise forks through FastAPI, PostgreSQL and a separate Temporal worker."""
import uuid
from pathlib import Path
from threading import Barrier

import pytest
from fastapi.testclient import TestClient

from apps.api.composition import build_container
from apps.api.main import create_app
from packages.contracts.runtime import RuntimeModel
from packages.platform_core.adapters.postgres.phase2_repositories import PostgresConversationRepository
from packages.platform_core.domain.conversations import MessageNode
from tests.integration.test_phase0_spikes import EchoHistoryChatModel
from tests.integration.test_phase2_human_input import HumanInputModelFactory, _wait_for_status
from tests.integration.worker_process import isolated_worker

_overlap = Barrier(3, timeout=15)


class ParallelHistoryModel(EchoHistoryChatModel):
    def _generate(self, messages, **kwargs):
        prompt = str(messages[-1].content).splitlines()[0]
        if prompt in {"trunk", "alpha", "beta"}:
            _overlap.wait()
        return super()._generate(messages, **kwargs)


class HistoryFactory(HumanInputModelFactory):
    def build_model(self, model_id, **kwargs):
        return RuntimeModel(ParallelHistoryModel())


@pytest.mark.integration
def test_history_fork_and_parallel_runs():
    with isolated_worker(HistoryFactory()) as settings:
        container = build_container(settings, model_factory=HistoryFactory())
        try:
            with TestClient(create_app(container)) as client:
                exercise_forks(client, Path(settings.runtime_data_dir), container)
        finally:
            container.close()


def exercise_forks(client, runtime, container):
    tag = uuid.uuid4().hex[:10]
    base = "/api/v1"
    token = client.post(base + "/auth/dev-token", json={"email": f"fork.{tag}@example.com"}).json()
    client.headers["Authorization"] = "Bearer " + token["access_token"]
    tenant = client.post(base + "/tenants", json={"name": tag, "slug": "fork-" + tag}).json()
    client.headers["X-Tenant-Id"] = tenant["tenant_id"]
    conv = client.post(base + "/conversations", json={"workspace_id": tenant["personal_workspace_id"]}).json()
    main = conv["default_branch_id"]

    def path(branch):
        return base + "/branches/" + branch

    def start(branch, prompt, data=None):
        attachments = []
        if data:
            upload = client.post(base + "/files/uploads", data={"workspace_id": tenant["personal_workspace_id"]},
                                 files={"file": ("plan.txt", data, "text/plain")})
            assert upload.status_code == 201
            attachments.append(upload.json()["file_id"])
        response = client.post(path(branch) + "/runs", json={"prompt": prompt, "attachment_ids": attachments})
        assert response.status_code == 202, response.text
        return response.json()["run_id"]

    def result(run):
        item = _wait_for_status(client, {}, run, {"COMPLETED", "FAILED"})
        assert item["status"] == "COMPLETED", item
        return item["output_text"]

    def messages(branch):
        return client.get(path(branch) + "/messages").json()

    def fork(branch, msg):
        response = client.post(path(branch) + "/forks", json={"node_id": msg["node_id"], "name": "方案"})
        assert response.status_code == 201, response.text
        return response.json()["branch_id"]

    result(start(main, "first", b"previous"))
    result(start(main, "future", b"later"))
    history = messages(main)
    a = fork(main, history[0])
    b = fork(main, history[1])
    root = runtime / "workspaces" / tenant["tenant_id"]
    assert (root / main / "files/plan.txt").read_bytes() == b"later"
    assert (root / a / "files/plan.txt").read_bytes() == b"previous"
    assert (root / b / "files/plan.txt").read_bytes() == b"previous"
    assert messages(a) == history[:1]
    assert messages(b) == history[:2]
    assert client.post(path(a) + "/forks", json={"node_id": history[-1]["node_id"]}).status_code == 404
    runs = [start(main, "trunk"), start(a, "alpha", b"isolated")]
    assert client.patch(path(a), json={"archived": True}).status_code == 409
    runs.append(start(b, "beta"))
    trunk, left, right = map(result, runs)
    assert [part.split("\n")[0] for part in trunk.split("history=")[1].split(" -> ")] == ["first", "future", "trunk"]
    assert "first -> alpha" in left and "future" not in left
    assert "first -> beta" in right and "alpha" not in right and "future" not in right
    nested = fork(a, messages(a)[-1])
    assert (root / nested / "files/plan.txt").read_bytes() == b"isolated"
    assert (root / b / "files/plan.txt").read_bytes() == b"previous"
    assert "first -> alpha -> nested" in result(start(nested, "nested"))
    assert "first -> beta -> next" in result(start(b, "next"))
    assert client.patch(path(main), json={"archived": True}).status_code == 409
    assert client.patch(path(a), json={"name": "方案甲"}).json()["name"] == "方案甲"
    assert client.patch(path(a), json={"archived": True}).json()["archived"]
    assert client.post(path(a) + "/runs", json={"prompt": "blocked"}).status_code == 409
    assert messages(a)[-1]["role"] == "assistant"
    assert not client.patch(path(a), json={"archived": False}).json()["archived"]
    assert "restored" in result(start(a, "restored"))

    reference = path(main) + "/references"
    sources = {"branches": [a, b]}
    preview = client.post(reference + "/prepare", json=sources)
    assert preview.status_code == 200, preview.text
    plan = preview.json()
    assert plan["conflicts"] == ["files/plan.txt"]
    assert len(plan["sources"]) == 2
    result(start(main, "changed"))
    assert client.post(reference + "/commit", json=plan["revision"]).status_code == 409
    plan = client.post(reference + "/prepare", json=sources).json()
    result(start(b, "source moved"))
    assert client.post(reference + "/commit", json=plan["revision"]).status_code == 409
    plan = client.post(reference + "/prepare", json=sources).json()
    commit = client.post(reference + "/commit", json=plan["revision"])
    assert commit.status_code == 200, commit.text
    assert client.post(reference + "/commit", json=plan["revision"]).json() == commit.json()
    assert messages(main)[-1]["references"] == plan["revision"]["sources"]
    assert (root / main / "files/plan.txt").read_bytes() == b"later"
    assert "continued" in result(start(main, "continued"))
    assert client.post(reference + "/prepare", json={"branches": [main]}).status_code == 422
    other = client.post(base + "/conversations", json={"workspace_id": tenant["personal_workspace_id"]}).json()
    assert client.post(reference + "/prepare", json={"branches": [other["default_branch_id"]]}).status_code == 404
    newer = fork(main, history[1])
    url = path(newer) + "/references"
    prepared = client.post(url + "/prepare", json={"branches": [b]}).json()
    assert client.post(url + "/commit", json=prepared["revision"]).status_code == 200
    assert "first -> after-reference" in result(start(newer, "after-reference"))

    graph = client.get(base + "/conversations/" + conv["conversation_id"] + "/graph")
    assert graph.status_code == 200
    nodes = {m["node_id"]: m for m in graph.json()}
    assert nodes[commit.json()["node_id"]]["references"] == plan["revision"]["sources"]
    assert all(len(m["preview"]) <= 96 and "file_snapshot" not in m for m in nodes.values())
    assert all(m["parent_node_id"] is None or m["parent_node_id"] in nodes for m in nodes.values())
    assert len(nodes) == len(graph.json())

    # Persist the long history directly through the RLS repository. Only the new turn runs the model.
    identity = container.identity_service
    ctx = identity.resolve_tenant_context(identity.authenticate(token["access_token"]), tenant["tenant_id"])
    repo = PostgresConversationRepository(container.db)
    parent = None
    long_branch = other["default_branch_id"]
    for index in range(210):
        node = repo.append_message(ctx, MessageNode(
            node_id=f"msg_{tag}_{index}", conversation_id=other["conversation_id"],
            tenant_id=ctx.tenant_id, branch_id=long_branch, parent_node_id=parent,
            role="assistant" if index % 2 else "user", content=f"turn-{index:03d}",
        ))
        parent = node.node_id
    history = messages(long_branch)
    assert len(history) == 210
    assert len(messages(fork(long_branch, history[9]))) == 10
    late = fork(long_branch, history[203])
    assert len(messages(late)) == 204
    output = result(start(late, "late-fork"))
    assert "turn-000" in output and "turn-202" in output and "turn-204" not in output
