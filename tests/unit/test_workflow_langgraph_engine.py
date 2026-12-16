"""Comprehensive unit tests for generalized LangGraph-grade workflow engine primitives:
- First-class `llm` node (text + structured JSON schema output)
- Deterministic sandboxed `code` node + security blocks
- Shared typed `state_schema` with replace / append / merge reducers
- Multi-way `IF / ELIF / ELSE` condition routing (`cases`)
- Bounded `loop_back` cyclic repair loops with `max_iterations` and `stagnation_key` circuit-breaker
- Enhanced `human_review` with `allow_skip` and `action` routing
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, datetime
from threading import RLock
from typing import Any

import pytest

from packages.platform_core.application.workflow_code_runner import execute_safe_python_code
from packages.platform_core.application.workflow_service import WorkflowService
from packages.platform_core.domain.tenancy import TenantContext, TenantRole, Workspace, WorkspaceKind
from packages.platform_core.domain.workflows import (
    NodeRunRecord,
    UnsafeCodeError,
    WorkflowProgress,
    WorkflowRecord,
    WorkflowRunRecord,
    WorkflowRunStatus,
    WorkflowVersionRecord,
    validate_safe_python_code,
    validate_workflow_dsl,
)


class _FakeAuditRepo:
    def append(self, ctx: TenantContext, event: Any) -> None:
        return None


class _InMemoryWorkflowRepo:
    def __init__(self) -> None:
        self._lock = RLock()
        self.workflows: dict[str, WorkflowRecord] = {}
        self.versions: dict[str, WorkflowVersionRecord] = {}
        self.runs: dict[str, WorkflowRunRecord] = {}
        self.node_runs: dict[tuple[str, str], NodeRunRecord] = {}
        self.schedules: dict[str, Any] = {}

    def create_workflow(self, ctx: TenantContext, wf: WorkflowRecord) -> WorkflowRecord:
        self.workflows[wf.workflow_id] = wf
        return wf

    def get_workflow(self, ctx: TenantContext, workflow_id: str) -> WorkflowRecord | None:
        return self.workflows.get(workflow_id)

    def list_workflows(self, ctx: TenantContext, *, workspace_id: str | None = None, include_archived: bool = False) -> list[WorkflowRecord]:
        return list(self.workflows.values())

    def update_workflow_draft(self, ctx: TenantContext, workflow_id: str, *, name: str, description: str, draft_dsl: dict[str, Any]) -> WorkflowRecord:
        cur = self.workflows[workflow_id]
        nxt = WorkflowRecord(**{**cur.__dict__, "name": name, "description": description, "draft_dsl": draft_dsl, "updated_at": datetime.now(UTC)})
        self.workflows[workflow_id] = nxt
        return nxt

    def set_workflow_archived(self, ctx: TenantContext, workflow_id: str, *, archived: bool) -> WorkflowRecord:
        cur = self.workflows[workflow_id]
        nxt = WorkflowRecord(**{**cur.__dict__, "archived": archived})
        self.workflows[workflow_id] = nxt
        return nxt

    def publish_version(self, ctx: TenantContext, workflow_id: str, version: WorkflowVersionRecord) -> WorkflowVersionRecord:
        self.versions[version.version_id] = version
        cur = self.workflows[workflow_id]
        self.workflows[workflow_id] = WorkflowRecord(
            **{**cur.__dict__, "latest_version_num": version.version_num, "published_version_id": version.version_id}
        )
        return version

    def update_version_name(self, ctx: TenantContext, version_id: str, *, name: str) -> WorkflowVersionRecord:
        cur = self.versions[version_id]
        nxt = WorkflowVersionRecord(**{**cur.__dict__, "name": name})
        self.versions[version_id] = nxt
        return nxt

    def get_version(self, ctx: TenantContext, version_id: str) -> WorkflowVersionRecord | None:
        return self.versions.get(version_id)

    def list_versions(self, ctx: TenantContext, workflow_id: str) -> list[WorkflowVersionRecord]:
        return [v for v in self.versions.values() if v.workflow_id == workflow_id]

    def create_run(self, ctx: TenantContext, run: WorkflowRunRecord, *, occurrence=None) -> WorkflowRunRecord:
        self.runs[run.workflow_run_id] = run
        for spec in run.dsl_snapshot["nodes"]:
            self.upsert_node_run(ctx, NodeRunRecord(
                node_run_id=f"wfn_{spec['id']}", tenant_id=ctx.tenant_id, workflow_run_id=run.workflow_run_id,
                node_id=spec["id"], node_type=spec["type"], attempt=0, status=WorkflowRunStatus.PENDING,
                inputs={}, output_text="", output_data={}, artifact_ids=[], agent_run_id=None,
                runtime_thread_id=None, pending_interaction=None, error_message=None, side_effect_committed=False,
                started_at=None, completed_at=None, created_at=run.created_at, updated_at=run.updated_at,
            ))
        return run

    def get_run(self, ctx: TenantContext, workflow_run_id: str) -> WorkflowRunRecord | None:
        return self.runs.get(workflow_run_id)

    def list_runs(self, ctx: TenantContext, workflow_id: str, *, limit: int = 30) -> list[WorkflowRunRecord]:
        return [r for r in self.runs.values() if r.workflow_id == workflow_id][:limit]

    def execution_scope(self, ctx: TenantContext, workflow_run_id: str) -> tuple[WorkflowRecord, bool]:
        run = self.runs[workflow_run_id]
        return self.workflows[run.workflow_id], any(e.get("edge_kind") == "loop_back" for e in run.dsl_snapshot["edges"])

    def progress(self, ctx: TenantContext, workflow_run_id: str) -> WorkflowProgress:
        with self._lock:
            nodes = self.list_node_runs(ctx, workflow_run_id)
            return WorkflowProgress(self.runs[workflow_run_id], {n.node_id: n for n in nodes})

    @contextmanager
    def edit_run(self, ctx, workflow_run_id, *, node_id=None):
        with self._lock:
            state = self.progress(ctx, workflow_run_id)
            if node_id is not None:
                state.nodes = {node_id: state.nodes[node_id]}
            yield state
            for node in state.nodes.values():
                self.upsert_node_run(ctx, node)
            self.runs[workflow_run_id] = state.run

    def upsert_node_run(self, ctx: TenantContext, node_run: NodeRunRecord) -> NodeRunRecord:
        self.node_runs[(node_run.workflow_run_id, node_run.node_id)] = node_run
        return node_run

    def list_node_runs(self, ctx: TenantContext, workflow_run_id: str) -> list[NodeRunRecord]:
        return [nr for (rid, _), nr in self.node_runs.items() if rid == workflow_run_id]

    def create_schedule(self, ctx: TenantContext, sched: Any) -> Any:
        self.schedules[sched.schedule_id] = sched
        return sched

    def get_schedule(self, ctx: TenantContext, schedule_id: str) -> Any:
        return self.schedules.get(schedule_id)

    def list_schedules(self, ctx: TenantContext, *, workflow_id: str | None = None) -> list[Any]:
        items = [s for s in self.schedules.values() if s.status != "cancelled"]
        if workflow_id is not None:
            items = [s for s in items if s.workflow_id == workflow_id]
        return items

    def update_schedule(self, ctx: TenantContext, schedule_id: str, **fields: Any) -> Any:
        from dataclasses import replace

        cur = self.schedules[schedule_id]
        allowed = {k: v for k, v in fields.items() if hasattr(cur, k)}
        nxt = replace(cur, updated_at=datetime.now(UTC), **allowed)
        self.schedules[schedule_id] = nxt
        return nxt

    def list_due_schedules(self, now: datetime, *, limit: int = 10) -> list[Any]:
        return []


class _FakeLlmRunner:
    def __init__(self, handler: Any) -> None:
        self.handler = handler
        self.calls: list[dict[str, Any]] = []

    def __call__(self, ctx: TenantContext, spec, **kwargs: Any):
        from packages.platform_core.application.workflow_model import ModelOutput

        kwargs.update(node_id=spec.id)
        self.calls.append(kwargs)
        text, data, run_id = self.handler(kwargs)
        data = dict(data)
        return ModelOutput(text, data, data.pop("_model", spec.model_id or "default"), data.pop("_usage", {}), run_id)


def _ctx() -> TenantContext:
    return TenantContext(tenant_id="ten_1", principal_id="usr_1", role=TenantRole.MEMBER)


def _make_service(llm_handler: Any) -> tuple[WorkflowService, _FakeLlmRunner, _InMemoryWorkflowRepo]:
    repo = _InMemoryWorkflowRepo()
    fake_llm = _FakeLlmRunner(llm_handler)
    tenancy = type(
        "_Tenancy",
        (),
        {
            "get_workspace": lambda self, ctx, wid: Workspace(
                workspace_id=wid,
                tenant_id=ctx.tenant_id,
                name="Test Workspace",
                kind=WorkspaceKind.PERSONAL,
                owner_principal_id=ctx.principal_id,
                created_at=datetime.now(UTC),
            )
        },
    )()
    svc = WorkflowService(
        repo=repo,
        tenancy=tenancy,
        audits=_FakeAuditRepo(),
        agent_run_service=None,
        workflow_model=fake_llm,
        file_service=None,
    )
    return svc, fake_llm, repo


def test_safe_python_code_validation_and_sandboxed_execution() -> None:
    good_code = """
import json, re

def main(inputs, nodes, state):
    text = str(inputs.get("raw", "")).strip()
    nums = [int(x) for x in re.findall(r"\\d+", text)]
    return {"valid": len(nums) > 0, "total": sum(nums), "output": f"sum={sum(nums)}"}
"""
    out_text, out_data = execute_safe_python_code(
        good_code,
        inputs={"raw": "a=10, b=25"},
        nodes={},
        state={},
    )
    assert out_text == "sum=35"
    assert out_data["valid"] is True and out_data["total"] == 35

    for dangerous in (
        "import os\ndef main(i, n, s): return {'x': os.listdir('.')}",
        "def main(i, n, s): return open('/etc/passwd').read()",
        "def main(i, n, s): return i.__class__.__mro__",
        "def helper(): return 1",
    ):
        with pytest.raises(UnsafeCodeError):
            validate_safe_python_code(dangerous)


def test_multi_way_condition_llm_structured_output_and_state_reducers() -> None:
    def _llm(kw: dict[str, Any]) -> tuple[str, dict[str, Any], str]:
        if kw["node_id"] == "triage":
            return ('{"route": "complex", "score": 92}', {"route": "complex", "score": 92}, "wfl_1")
        return ("detailed-plan", {}, "wfl_2")

    svc, _, _ = _make_service(_llm)
    dsl = {
        "schema_version": "1.0",
        "name": "multi-way-triage",
        "inputs": {"topic": {"type": "string", "required": True}},
        "state_schema": {
            "log": {"type": "list", "default": [], "reducer": "append"},
            "meta": {"type": "json", "default": {}, "reducer": "merge"},
        },
        "nodes": [
            {"id": "inp", "type": "input", "title": "输入"},
            {
                "id": "triage",
                "type": "llm",
                "title": "分诊分类",
                "instruction": "分类 {{inputs.topic}}",
                "response_format": "json_schema",
                "output_schema": {
                    "route": {"type": "string", "required": True},
                    "score": {"type": "number", "required": True},
                },
                "state_updates": {"log": "{{route}}", "meta": {"route": "{{route}}"}},
            },
            {
                "id": "router",
                "type": "condition",
                "title": "多路分发",
                "cases": [
                    {"id": "fast", "label": "简单直出", "expression": "nodes.triage.route == 'fast'"},
                    {"id": "complex", "label": "复杂规划", "expression": "nodes.triage.route == 'complex' and nodes.triage.score >= 80"},
                ],
            },
            {"id": "fast_out", "type": "output", "title": "快速路径", "instruction": "fast"},
            {
                "id": "complex_llm",
                "type": "llm",
                "title": "深度方案",
                "instruction": "处理 {{inputs.topic}}",
                "state_updates": {"log": "{{output}}", "meta": {"done": True}},
            },
            {"id": "else_out", "type": "output", "title": "兜底路径", "instruction": "else"},
        ],
        "edges": [
            {"source": "inp", "target": "triage"},
            {"source": "triage", "target": "router"},
            {"source": "router", "target": "fast_out", "condition_label": "fast"},
            {"source": "router", "target": "complex_llm", "condition_label": "complex"},
            {"source": "router", "target": "else_out", "condition_label": "else"},
        ],
    }

    wf, report = svc.create_workflow(_ctx(), workspace_id="ws_1", dsl=dsl)
    assert report.valid is True
    run = svc.start_run(_ctx(), wf.workflow_id, inputs={"topic": "年度架构重构"}, trigger_type="test", execute_inline=True)
    assert run.status == WorkflowRunStatus.COMPLETED
    assert "complex_llm" in run.outputs["nodes"]
    assert "fast_out" not in run.outputs["nodes"]
    assert "else_out" not in run.outputs["nodes"]
    assert run.outputs["state"]["log"] == ["complex", "detailed-plan"]
    assert run.outputs["state"]["meta"] == {"route": "complex", "done": True}


def test_bounded_repair_loop_succeeds_and_stagnation_circuit_breaker_works() -> None:
    # Scenario A: Repair fixes the validation issue on iteration 2 -> passes cleanly.
    def _llm_fixing(kw: dict[str, Any]) -> tuple[str, dict[str, Any], str]:
        if kw["node_id"] == "gen":
            return ("BAD_DRAFT", {}, "wfl_gen")
        return ("FIXED_DRAFT", {}, "wfl_rep")

    svc, llm_runner, _ = _make_service(_llm_fixing)
    validate_code = """
def main(inputs, nodes, state):
    draft = str(state.get("draft") or "")
    if draft == "FIXED_DRAFT":
        return {"valid": True, "error_signature": "", "output": draft}
    return {"valid": False, "error_signature": "MISSING_REQUIRED_FIELD", "output": "校验未通过"}
"""
    dsl = {
        "schema_version": "1.0",
        "name": "generate-validate-repair-loop",
        "state_schema": {"draft": {"type": "string", "default": "", "reducer": "replace"}},
        "nodes": [
            {"id": "inp", "type": "input", "title": "输入"},
            {
                "id": "gen",
                "type": "llm",
                "title": "初稿生成",
                "instruction": "生成初稿",
                "state_updates": {"draft": "{{output}}"},
            },
            {"id": "validate", "type": "code", "title": "确定性校验", "code": validate_code},
            {
                "id": "gate",
                "type": "condition",
                "title": "校验网关",
                "cases": [
                    {"id": "ok", "label": "校验通过", "expression": "nodes.validate.valid == True"},
                    {"id": "need_repair", "label": "定向修复", "expression": "nodes.validate.valid == False"},
                ],
            },
            {
                "id": "repair",
                "type": "llm",
                "title": "定向修复",
                "instruction": "修复 {{state.draft}}",
                "state_updates": {"draft": "{{output}}"},
            },
            {"id": "out", "type": "output", "title": "交付产出", "instruction": "最终结果：{{state.draft}}"},
        ],
        "edges": [
            {"source": "inp", "target": "gen"},
            {"source": "gen", "target": "validate"},
            {"source": "validate", "target": "gate"},
            {"source": "gate", "target": "out", "condition_label": "ok"},
            {"source": "gate", "target": "repair", "condition_label": "need_repair"},
            {
                "source": "repair",
                "target": "validate",
                "edge_kind": "loop_back",
                "max_iterations": 3,
                "stagnation_key": "nodes.validate.error_signature",
            },
        ],
    }

    parsed, report = validate_workflow_dsl(dsl)
    assert parsed is not None and report.valid is True

    wf, _ = svc.create_workflow(_ctx(), workspace_id="ws_1", dsl=dsl)
    run = svc.start_run(_ctx(), wf.workflow_id, inputs={}, trigger_type="test", execute_inline=True)
    assert run.status == WorkflowRunStatus.COMPLETED
    assert run.outputs["nodes"]["out"]["output"] == "最终结果：FIXED_DRAFT"
    assert run.outputs["state"]["draft"] == "FIXED_DRAFT"
    assert len([c for c in llm_runner.calls if c["node_id"] == "repair"]) == 1

    # Scenario B: Repair does NOT change the error -> stagnation circuit-breaker stops after 2nd identical error!
    def _llm_stuck(kw: dict[str, Any]) -> tuple[str, dict[str, Any], str]:
        return ("STILL_BAD", {}, "wfl_stuck")

    svc_stuck, llm_stuck, _ = _make_service(_llm_stuck)
    wf2, _ = svc_stuck.create_workflow(_ctx(), workspace_id="ws_1", dsl=dsl)
    run2 = svc_stuck.start_run(_ctx(), wf2.workflow_id, inputs={}, trigger_type="test", execute_inline=True)
    assert run2.status == WorkflowRunStatus.COMPLETED
    assert run2.outputs["state"]["loop_stopped_reason"] == "stagnation"
    # Stopped early (2 repair attempts vs max_iterations=3 -> 4 attempts without breaker)
    assert len([c for c in llm_stuck.calls if c["node_id"] == "repair"]) == 2


def test_human_review_allow_skip_routes_downstream() -> None:
    svc, _, _ = _make_service(lambda kw: ("ok", {}, "wfl_1"))
    dsl = {
        "schema_version": "1.0",
        "name": "hitl-skip-flow",
        "nodes": [
            {"id": "inp", "type": "input", "title": "输入"},
            {
                "id": "review",
                "type": "human_review",
                "title": "交互澄清",
                "review_prompt": "请补充配置",
                "allow_skip": True,
                "review_fields": [{"key": "choice", "label": "方式", "type": "single_select"}],
            },
            {
                "id": "branch",
                "type": "condition",
                "title": "是否跳过",
                "cases": [{"id": "skipped", "label": "已跳过", "expression": "nodes.review.action == 'skip'"}],
            },
            {"id": "skip_out", "type": "output", "title": "跳过输出", "instruction": "用户跳过"},
            {"id": "normal_out", "type": "output", "title": "提交输出", "instruction": "用户提交"},
        ],
        "edges": [
            {"source": "inp", "target": "review"},
            {"source": "review", "target": "branch"},
            {"source": "branch", "target": "skip_out", "condition_label": "skipped"},
            {"source": "branch", "target": "normal_out", "condition_label": "else"},
        ],
    }
    wf, report = svc.create_workflow(_ctx(), workspace_id="ws_1", dsl=dsl)
    assert report.valid is True
    svc.publish_workflow(_ctx(), wf.workflow_id)
    run = svc.start_run(_ctx(), wf.workflow_id, inputs={}, trigger_type="manual", execute_inline=True)
    assert run.status == WorkflowRunStatus.WAITING_INPUT

    resumed = svc.respond_human_review(
        _ctx(),
        run.workflow_run_id,
        "review",
        approved=True,
        action="skip",
        execute_inline=True,
    )
    assert resumed.status == WorkflowRunStatus.COMPLETED
    assert "skip_out" in resumed.outputs["nodes"]
    assert "normal_out" not in resumed.outputs["nodes"]

    # Verify real execution metrics: human_review separates wait_duration_ms vs duration_ms,
    # un-executed branch node (normal_out) has no fake metrics
    from apps.api.routers.workflows import _ser_node_run

    _, node_runs = svc.get_run_detail(_ctx(), run.workflow_run_id)
    by_nid = {nr.node_id: _ser_node_run(nr) for nr in node_runs}
    assert isinstance(by_nid["review"]["metrics"]["wait_duration_ms"], int)
    assert isinstance(by_nid["review"]["metrics"]["duration_ms"], int)
    assert by_nid["skip_out"]["metrics"]["duration_ms"] >= 0
    assert by_nid["normal_out"]["metrics"] is None


def test_llm_node_projects_real_token_usage_metrics() -> None:
    def _llm_with_usage(kw: dict[str, Any]) -> tuple[str, dict[str, Any], str]:
        return (
            "总结完毕",
            {
                "_model": "gpt-4o-mini",
                "_usage": {
                    "input_tokens": 820,
                    "output_tokens": 380,
                    "total_tokens": 1200,
                    "cached_tokens": 200,
                },
            },
            "wfl_tok_1",
        )

    from apps.api.routers.workflows import _ser_node_run

    svc, _, _ = _make_service(_llm_with_usage)
    dsl = {
        "schema_version": "1.0",
        "name": "llm-metrics-flow",
        "nodes": [
            {"id": "inp", "type": "input", "title": "输入"},
            {"id": "llm1", "type": "llm", "title": "模型分析", "instruction": "分析"},
            {"id": "out", "type": "output", "title": "输出", "instruction": "{{nodes.llm1.output}}"},
        ],
        "edges": [
            {"source": "inp", "target": "llm1"},
            {"source": "llm1", "target": "out"},
        ],
    }
    wf, report = svc.create_workflow(_ctx(), workspace_id="ws_1", dsl=dsl)
    assert report.valid is True
    run = svc.start_run(_ctx(), wf.workflow_id, inputs={}, trigger_type="test", execute_inline=True)
    _, node_runs = svc.get_run_detail(_ctx(), run.workflow_run_id)
    llm_ser = next(_ser_node_run(nr) for nr in node_runs if nr.node_id == "llm1")
    assert llm_ser["metrics"]["model"] == "gpt-4o-mini"
    assert llm_ser["metrics"]["duration_ms"] >= 0
    assert llm_ser["metrics"]["usage"] == {
        "input_tokens": 820,
        "output_tokens": 380,
        "total_tokens": 1200,
        "cached_tokens": 200,
    }
    # Ensure internal _usage / _model keys did not leak into run outputs
    assert "_usage" not in run.outputs["nodes"]["llm1"]["data"]
    assert "_model" not in run.outputs["nodes"]["llm1"]["data"]
    # Verify real timestamped execution logs were persisted for LLM node
    assert len(llm_ser["logs"]) >= 3
    assert any("gpt-4o-mini" in entry["message"] for entry in llm_ser["logs"])
    assert llm_ser["logs"][-1]["level"] == "success"


def test_node_execution_persists_structured_logs_including_code_stdout() -> None:
    from apps.api.routers.workflows import _ser_node_run

    svc, _, _ = _make_service(lambda kw: ("ok", {}, "wfl_1"))
    dsl = {
        "schema_version": "1.0",
        "name": "code-stdout-logs-flow",
        "nodes": [
            {"id": "inp", "type": "input", "title": "输入"},
            {
                "id": "calc",
                "type": "code",
                "title": "数据处理",
                "code": (
                    "def main(inputs, nodes, state):\n"
                    "    print('start calc', inputs.get('n'))\n"
                    "    val = int(inputs.get('n', 0)) * 2\n"
                    "    print('computed', val)\n"
                    "    return {'doubled': val, 'output': str(val)}\n"
                ),
            },
            {"id": "out", "type": "output", "title": "输出", "instruction": "{{nodes.calc.output}}"},
        ],
        "edges": [
            {"source": "inp", "target": "calc"},
            {"source": "calc", "target": "out"},
        ],
    }
    wf, report = svc.create_workflow(_ctx(), workspace_id="ws_1", dsl=dsl)
    assert report.valid is True
    run = svc.start_run(_ctx(), wf.workflow_id, inputs={"n": 21}, trigger_type="test", execute_inline=True)
    assert run.status == WorkflowRunStatus.COMPLETED
    _, node_runs = svc.get_run_detail(_ctx(), run.workflow_run_id)
    by_nid = {nr.node_id: _ser_node_run(nr) for nr in node_runs}

    calc_logs = by_nid["calc"]["logs"]
    assert any("[stdout] start calc 21" in e["message"] for e in calc_logs)
    assert any("[stdout] computed 42" in e["message"] for e in calc_logs)
    assert calc_logs[-1]["level"] == "success"
    assert "_stdout_logs" not in run.outputs["nodes"]["calc"]["data"]
    assert len(by_nid["inp"]["logs"]) >= 2
    assert len(by_nid["out"]["logs"]) >= 2


def test_publish_creates_incremental_versions_and_rename_version() -> None:
    from apps.api.routers.workflows import _ser_version

    svc, _, _ = _make_service(lambda kw: ("ok", {}, "wfl_1"))
    dsl = {
        "schema_version": "1.0",
        "name": "versioned-flow",
        "nodes": [
            {"id": "inp", "type": "input", "title": "输入"},
            {"id": "out", "type": "output", "title": "输出", "instruction": "done"},
        ],
        "edges": [{"source": "inp", "target": "out"}],
    }
    wf, _ = svc.create_workflow(_ctx(), workspace_id="ws_1", dsl=dsl)
    v1 = svc.publish_workflow(_ctx(), wf.workflow_id, name="首发基线")
    v2 = svc.publish_workflow(_ctx(), wf.workflow_id)
    assert v1.version_num == 1
    assert v1.name == "首发基线"
    assert v2.version_num == 2
    assert v2.name == ""

    renamed = svc.rename_version(_ctx(), wf.workflow_id, v2.version_id, name="  生产稳定版  ")
    assert renamed.name == "生产稳定版"
    assert _ser_version(renamed)["name"] == "生产稳定版"

    # Cross-workflow version rename must fail
    from packages.platform_core.domain.identity import ResourceNotFoundError

    wf2, _ = svc.create_workflow(_ctx(), workspace_id="ws_1", dsl={**dsl, "name": "other-flow"})
    with pytest.raises(ResourceNotFoundError):
        svc.rename_version(_ctx(), wf2.workflow_id, v2.version_id, name="stolen")


def test_schedule_update_cron_timezone_and_preview() -> None:
    svc, _, _ = _make_service(lambda kw: ("ok", {}, "wfl_1"))
    dsl = {
        "schema_version": "1.0",
        "name": "scheduled-flow",
        "nodes": [
            {"id": "inp", "type": "input", "title": "输入"},
            {"id": "out", "type": "output", "title": "输出", "instruction": "done"},
        ],
        "edges": [{"source": "inp", "target": "out"}],
    }
    wf, _ = svc.create_workflow(_ctx(), workspace_id="ws_1", dsl=dsl)
    sched = svc.create_schedule(
        _ctx(),
        wf.workflow_id,
        name="每日巡检",
        schedule_type="cron",
        cron_expr="0 9 * * *",
        timezone="Asia/Shanghai",
    )
    assert sched.status == "active"
    assert sched.next_run_at is not None

    # Update cron + timezone recomputes next_run_at
    updated = svc.update_schedule(
        _ctx(),
        sched.schedule_id,
        cron_expr="30 17 * * 5",
        timezone="UTC",
    )
    assert updated.cron_expr == "30 17 * * 5"
    assert updated.timezone == "UTC"
    assert updated.status == "active"
    assert updated.next_run_at is not None
    assert updated.next_run_at.hour == 17 and updated.next_run_at.minute == 30

    # Invalid cron expression is rejected
    with pytest.raises(ValueError):
        svc.update_schedule(_ctx(), sched.schedule_id, cron_expr="invalid cron")

    # Preview validates cron accurately
    preview = svc.preview_schedule(cron_expr="0 17 * * 5", timezone="Asia/Shanghai")
    assert preview.tzinfo is not None
    with pytest.raises(ValueError):
        svc.preview_schedule(cron_expr="99 * * * *", timezone="Asia/Shanghai")

    # Pause clears next_run_at, then reactivating with new cron restores it
    paused = svc.update_schedule(_ctx(), sched.schedule_id, status="paused")
    assert paused.status == "paused"
    assert paused.next_run_at is None
    resumed = svc.update_schedule(_ctx(), sched.schedule_id, status="active", cron_expr="0 8 * * 1-5")
    assert resumed.status == "active"
    assert resumed.cron_expr == "0 8 * * 1-5"
    assert resumed.next_run_at is not None
