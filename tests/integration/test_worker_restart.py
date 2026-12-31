"""A committed workflow must survive the process which accepted it."""
import multiprocessing
import uuid

import pytest
from fastapi.testclient import TestClient

from apps.api.composition import build_container
from apps.api.main import create_app
from tests.integration.test_phase2_human_input import HumanInputModelFactory, _wait_for_status
from tests.integration.worker_process import isolated_worker


def _accept(settings, pipe, wait_until_running=False):
    container = build_container(settings, model_factory=HumanInputModelFactory())
    tag = uuid.uuid4().hex[:10]
    with TestClient(create_app(container)) as api:
        token = api.post("/api/v1/auth/dev-token", json={
            "email": f"restart.{tag}@example.com", "display_name": "Restart",
        }).json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}
        tenant = api.post("/api/v1/tenants", headers=headers, json={
            "name": f"Restart {tag}", "slug": f"restart-{tag}",
        }).json()
        headers["X-Tenant-Id"] = tenant["tenant_id"]
        conversation = api.post("/api/v1/conversations", headers=headers, json={
            "workspace_id": tenant["personal_workspace_id"], "permission_mode": "allow",
        }).json()
        branch = conversation["default_branch_id"]
        run = api.post(f"/api/v1/branches/{branch}/runs", headers=headers, json={"prompt": "需要凭据"})
        assert run.status_code == 202
        if wait_until_running:
            state = _wait_for_status(api, headers, run.json()["run_id"], {"RUNNING", "FAILED", "WAITING_INPUT"})
            assert state["status"] == "RUNNING"
        pipe.send((headers, run.json()["run_id"]))
        if wait_until_running:
            pipe.recv()
    container.close()


@pytest.mark.integration
def test_api_exit_before_worker_start():
    from apps.api.settings import PlatformSettings

    settings = PlatformSettings(agent_queue="restart-" + uuid.uuid4().hex)
    context = multiprocessing.get_context("spawn")
    reader, writer = context.Pipe(duplex=False)
    api = context.Process(target=_accept, args=(settings, writer))
    api.start()
    api.join(40)
    if api.is_alive():
        api.terminate()
        api.join()
        pytest.fail("API failed to exit")
    assert api.exitcode == 0
    headers, run_id = reader.recv()
    container = build_container(settings, model_factory=HumanInputModelFactory())
    try:
        with TestClient(create_app(container)) as new_api:
            url = f"/api/v1/runs/{run_id}"
            assert new_api.get(url, headers=headers).json()["status"] == "QUEUED"
            with isolated_worker(HumanInputModelFactory(), settings):
                run = _wait_for_status(new_api, headers, run_id, {"WAITING_INPUT", "FAILED"})
                assert run["status"] == "WAITING_INPUT"
                cancel = new_api.post(url + "/commands", headers=headers, json={
                    "command_type": "cancel", "idempotency_key": "stop",
                })
                assert cancel.status_code == 202
                assert new_api.get(url, headers=headers).json()["status"] == "CANCELLED"
    finally:
        container.close()


@pytest.mark.integration
def test_worker_loss_blocks_branch_without_replaying_turn(monkeypatch):
    from apps.api.settings import PlatformSettings
    from tests.integration.worker_process import _run

    settings = PlatformSettings(agent_queue="crash-" + uuid.uuid4().hex)
    context = multiprocessing.get_context("spawn")
    reader, writer = context.Pipe(duplex=False)
    _accept(settings, writer)
    headers, run_id = reader.recv()
    container = build_container(settings, model_factory=HumanInputModelFactory())
    monkeypatch.setenv("DAP_TEST_SLOW_TURN", "1")
    first = context.Process(target=_run, args=(settings, HumanInputModelFactory()))
    first.start()
    monkeypatch.delenv("DAP_TEST_SLOW_TURN")
    try:
        with TestClient(create_app(container)) as api:
            running = _wait_for_status(api, headers, run_id, {"RUNNING", "FAILED", "WAITING_INPUT"})
            assert running["status"] == "RUNNING"
            first.kill()
            first.join(10)
            with isolated_worker(HumanInputModelFactory(), settings):
                # The last heartbeat may leave a 60s lease, followed by a 60s reconciliation interval.
                interrupted = _wait_for_status(
                    api, headers, run_id, {"CLEANUP_PENDING", "FAILED", "WAITING_INPUT"}, timeout=130,
                )
                assert interrupted["status"] == "CLEANUP_PENDING"
                branch = running["branch_id"]
                competing = api.post(f"/api/v1/branches/{branch}/runs", headers=headers, json={"prompt": "重复"})
                assert competing.status_code == 409
    finally:
        if first.is_alive():
            first.terminate()
            first.join()
        container.close()


@pytest.mark.integration
def test_worker_rejects_changed_skill_after_dispatch(tmp_path):
    from apps.api.settings import PlatformSettings

    directory = tmp_path / "skills" / "example"
    directory.mkdir(parents=True)
    manifest = directory / "SKILL.md"
    manifest.write_text("---\nname: example\ndescription: test\n---\nfirst")
    settings = PlatformSettings(agent_queue="pins-" + uuid.uuid4().hex, builtin_skills_dir=str(directory.parent))
    reader, writer = multiprocessing.Pipe(duplex=False)
    with reader, writer:
        _accept(settings, writer)
        headers, run_id = reader.recv()
    manifest.write_text("---\nname: example\ndescription: test\n---\nsecond")
    container = build_container(settings, model_factory=HumanInputModelFactory())
    try:
        with TestClient(create_app(container)) as api, isolated_worker(HumanInputModelFactory(), settings):
            run = _wait_for_status(api, headers, run_id, {"FAILED", "WAITING_INPUT"})
            assert run["status"] == "FAILED"
            assert "skill_versions" not in run
            events = api.get(f"/api/v1/runs/{run_id}/events", headers=headers).text
            assert "RunCompleted" in events
            assert str(directory) not in events
    finally:
        container.close()

@pytest.mark.integration
def test_api_killed_during_turn_keeps_worker_and_pending_input(monkeypatch):
    from apps.api.settings import PlatformSettings

    settings = PlatformSettings(agent_queue="live-" + uuid.uuid4().hex)
    context = multiprocessing.get_context("spawn")
    reader, writer = context.Pipe()
    monkeypatch.setenv("DAP_TEST_SLOW_TURN", "1")
    with isolated_worker(HumanInputModelFactory(), settings), reader, writer:
        api = context.Process(target=_accept, args=(settings, writer, True))
        api.start()
        try:
            assert reader.poll(40), "API did not observe a running Worker"
            headers, run_id = reader.recv()
        finally:
            if api.is_alive():
                api.kill()
            api.join(10)
        container = build_container(settings, model_factory=HumanInputModelFactory())
        try:
            with TestClient(create_app(container)) as replacement:
                state = _wait_for_status(replacement, headers, run_id, {"WAITING_INPUT", "FAILED"})
                assert state["status"] == "WAITING_INPUT"
                url = f"/api/v1/runs/{run_id}"
                events = replacement.get(url + "/events", headers=headers).text
                assert events.count('"event_type": "HumanInputRequired"') == 1
                response = replacement.post(url + "/commands", headers=headers, json={
                    "command_type": "cancel", "idempotency_key": "stop-live",
                })
                assert response.status_code == 202
        finally:
            container.close()
