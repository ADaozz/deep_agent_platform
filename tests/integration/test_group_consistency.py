"""Cross-request group membership, message lineage, concurrent reactions and cancellation."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest

from packages.platform_core.domain.identity import ResourceNotFoundError
from tests.integration.test_workspace_lists import create_group, workspace

pytestmark = pytest.mark.integration


def test_reactions_reach_old_messages_and_simultaneous_toggles_are_serialized():
    with workspace() as (api, db, ctx, _):
        group = create_group(api, db, ctx, 1001)
        service = api.app.state.container.group_service
        other = create_group(api, db, ctx, 1)
        with pytest.raises(ResourceNotFoundError):
            service.set_reaction(ctx, group, node_id=f"{other}-1", emoji="👍")
        old = f"{group}-1"
        service.set_reaction(ctx, group, node_id=old, emoji="👍", action="add")
        barrier = Barrier(6)

        def toggle(_):
            barrier.wait(timeout=10)
            return service.set_reaction(ctx, group, node_id=old, emoji="👍")["action"]

        with ThreadPoolExecutor(max_workers=6) as pool:
            assert sorted(pool.map(toggle, range(6))) == ["add"] * 3 + ["remove"] * 3
        assert service.set_reaction(ctx, group, node_id=old, emoji="👍")["reactions"] == []


def test_cross_group_reply_refused_before_moving_branch_head():
    with workspace() as (api, db, ctx, _):
        group = create_group(api, db, ctx, 1)
        other = create_group(api, db, ctx, 1)
        service = api.app.state.container.group_service
        with pytest.raises(ResourceNotFoundError):
            service.post_message(ctx, group, content="reply", reply_to_node_id=f"{other}-1", trigger_agents=False)
        assert [row["node_id"] for row in service.list_messages(ctx, group)] == [f"{group}-1"]


def test_simultaneous_messages_form_one_visible_chain_with_committed_metadata():
    with workspace() as (api, db, ctx, _):
        group = create_group(api, db, ctx, 0)
        service = api.app.state.container.group_service
        barrier = Barrier(8)

        def post(i):
            barrier.wait(timeout=10)
            return service.post_message(ctx, group, content=f"test-{i}", trigger_agents=False)["message"]

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(post, range(8)))
        visible = service.list_messages(ctx, group)
        assert len(visible) == 8
        assert {m["node_id"] for m in visible} == {m["node_id"] for m in results}
        assert all(m["sender_id"] == ctx.principal_id for m in visible)


def test_stop_updates_all_active_tasks_once_and_does_not_rewrite_finished_tasks():
    with workspace() as (api, db, ctx, _):
        group = create_group(api, db, ctx, 0)
        service = api.app.state.container.group_service
        repo = service._repo
        db.execute(ctx, """
            INSERT INTO collab.group_tasks(task_id,tenant_id,group_id,initiator_principal_id,status)
            SELECT :prefix || i,:tenant,:gid,:actor,
              CASE WHEN i=0 THEN 'COMPLETED' WHEN i>=50 THEN 'WAITING_INPUT' ELSE 'RUNNING' END
            FROM generate_series(0,55) AS i
        """, prefix=uuid4().hex, tenant=ctx.tenant_id, gid=group, actor=ctx.principal_id)
        with ThreadPoolExecutor(max_workers=3) as pool:
            results = list(pool.map(lambda _: service.stop_active_tasks(ctx, group), range(3)))
        assert sorted(len(result) for result in results) == [0, 0, 55]
        assert repo.count_active_tasks(ctx, group) == 0
        assert sum(t.status == "COMPLETED" for t in repo.list_tasks(ctx, group, limit=100)) == 1


def test_concurrent_reservations_obey_group_limit():
    from datetime import UTC, datetime

    from packages.platform_core.domain.conversations import RunConflictError
    from packages.platform_core.domain.groups import GroupTaskRecord

    with workspace() as (api, db, ctx, _):
        group = create_group(api, db, ctx, 0)
        svc = api.app.state.container.group_service
        service_agent = svc.add_agent(ctx, group, name="helper")
        svc.update_group(ctx, group, max_concurrency=1)
        repo = svc._repo
        barrier = Barrier(6)

        def reserve(_):
            now = datetime.now(UTC)
            task = GroupTaskRecord(
                uuid4().hex, ctx.tenant_id, group, None, ctx.principal_id, service_agent.agent_id,
                None, "RUNNING", 1, 0, 4, 2, None, None, now, now,
            )
            barrier.wait(timeout=10)
            try:
                return repo.create_task(ctx, task)
            except RunConflictError:
                return None

        with ThreadPoolExecutor(max_workers=6) as pool:
            granted = [task for task in pool.map(reserve, range(6)) if task]
        assert len(granted) == 1


@pytest.mark.parametrize("queued", [False, True], ids=["inline", "worker"])
def test_stop_interrupts_bound_runner_and_suppresses_next_agent(monkeypatch, queued):
    from threading import Event
    from types import SimpleNamespace
    from unittest.mock import Mock

    from packages.contracts.runtime import PlatformRunStatus, RuntimeModel

    with workspace() as (api, db, ctx, _):
        container = api.app.state.container
        service = container.group_service
        group = create_group(api, db, ctx, 0)
        service.add_agent(ctx, group, name="A")
        service.add_agent(ctx, group, name="B")
        started, interrupted = Event(), Event()
        calls = []

        def invoke(prompt):
            started.set()
            interrupted.wait(timeout=5)
            return SimpleNamespace(output="late reply")

        def runner(self, ctx, scope, model, **kwargs):
            calls.append(scope.run_id)
            return SimpleNamespace(invoke=invoke, request_cancel=interrupted.set, close=lambda: None,
                                   status=PlatformRunStatus.COMPLETED)

        monkeypatch.setattr(type(container.runtime), "create_runner", runner)
        monkeypatch.setattr(container.model_catalog_service, "build_model", lambda *a, **kw: RuntimeModel(Mock()))
        dispatched = []
        monkeypatch.setattr(service, "_dispatch_group", dispatched.append)
        with ThreadPoolExecutor(max_workers=1) as pool:
            if queued:
                receipt = service.post_message(ctx, group, content="@all 一起检查")
                ref, = dispatched
                assert ref["group_id"] == group
                assert receipt["tasks"][0]["task_id"] == ref["task_id"]
                posted = pool.submit(
                    service.execute_queued_task, ctx, group, ref["task_id"], fencing_token=int(ref["fencing_token"]),
                )
            else:
                posted = pool.submit(service.post_message, ctx, group, content="@all 一起检查", execute_inline=True)
            assert started.wait(timeout=5)
            cancelled = service.stop_active_tasks(ctx, group)
            assert len(cancelled) == 1
            assert interrupted.wait(timeout=2)
            result = posted.result(timeout=5)
        assert len(calls) == 1
        if queued:
            assert result.status == "CANCELLED"
            assert len(dispatched) == 1
            assert service.execute_queued_task(ctx, group, ref["task_id"], fencing_token=int(ref["fencing_token"])) is None
        else:
            assert result["replies"] == []
            assert [t["status"] for t in result["tasks"]] == ["CANCELLED"]
            assert not dispatched
        assert len(service.list_messages(ctx, group)) == 1
        run = container.runs.get_run(ctx, calls[0])
        assert run.status is PlatformRunStatus.CANCELLED
        assert run.completed_at is not None


def test_group_skills_select_explicit_shared_versions_without_loading_personal_archives():
    from packages.platform_core.domain.skills import SkillScope

    with workspace() as (api, _, ctx, _):
        service = api.app.state.container.skill_service

        def upload(name, scope):
            return service.upload_files(
                ctx, scope=scope, files={"SKILL.md": f"---\nname: {name}\ndescription: example\n---\n{scope.value}".encode()},
            )

        name = f"demo-{uuid4().hex[:8]}"
        shared, version = upload(name, SkillScope.ORGANIZATION)
        hidden, _ = upload(name, SkillScope.PERSONAL)
        assert service.group_pins(ctx, None, [hidden.skill_id]) == ()
        by_slug = service.group_pins(ctx, None, [name])
        assert len(by_slug) == 1
        assert by_slug == service.group_pins(ctx, None, [shared.skill_id])
        assert by_slug[0].version == version.version_sha256
        assert (by_slug[0].source_dir / "SKILL.md").read_text().endswith("organization")
