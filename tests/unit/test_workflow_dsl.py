"""Unit tests for Workflow DSL schema, safe AST condition evaluator, DAG validator, patching, and cron parser."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from packages.platform_core.application.workflow_service import compute_next_cron_run
from packages.platform_core.domain.workflows import (
    UnsafeExpressionError,
    WorkflowDSL,
    apply_workflow_patch,
    evaluate_safe_condition,
    resolve_templates,
    validate_safe_condition,
    validate_workflow_dsl,
)


def _sample_dsl() -> dict:
    return {
        "schema_version": "1.0",
        "name": "weekly-report",
        "description": "每周五汇总并交付周报",
        "inputs": {"period": {"type": "date_range", "required": True, "default": "本周"}},
        "nodes": [
            {"id": "inp", "type": "input", "title": "接收周期"},
            {"id": "collect", "type": "knowledge", "title": "查询项目资料", "query": "项目进度 {{inputs.period}}"},
            {"id": "check", "type": "condition", "title": "是否有资料", "expression": "nodes.collect.count > 0"},
            {"id": "review", "type": "human_review", "title": "人工确认", "review_prompt": "确认周报：{{nodes.collect.output}}"},
            {"id": "out", "type": "output", "title": "生成 DOCX", "artifact_type": "docx"},
        ],
        "edges": [
            {"source": "inp", "target": "collect"},
            {"source": "collect", "target": "check"},
            {"source": "check", "target": "review", "condition_label": "true"},
            {"source": "review", "target": "out"},
        ],
    }


def test_condition_routes_must_match_the_selected_branch_mode() -> None:
    draft = _sample_dsl()
    check = draft["nodes"][2]
    check["cases"] = [{"id": "contract", "expression": check.pop("expression")}]
    edge = draft["edges"][2]
    for label in ("true", "false", "other"):
        edge["condition_label"] = label
        _, report = validate_workflow_dsl(draft)
        assert not report.valid
        assert any(i.code == "unknown_condition_branch" and i.node_id == "check" for i in report.issues)
    for label in ("contract", "else"):
        edge["condition_label"] = label
        assert validate_workflow_dsl(draft)[1].valid
    check["cases"].append({"id": "Contract", "expression": "True"})
    assert any(i.code == "duplicate_condition_case" for i in validate_workflow_dsl(draft)[1].issues)


def test_safe_condition_evaluator_allows_safe_ops_and_blocks_rce() -> None:
    ctx = {"inputs": {"env": "prod", "threshold": 10}, "nodes": {"collect": {"count": 15, "tags": ["urgent", "ops"]}}}
    assert evaluate_safe_condition("nodes.collect.count > inputs.threshold and inputs.env == 'prod'", ctx) is True
    assert evaluate_safe_condition("'urgent' in nodes.collect.tags", ctx) is True
    assert evaluate_safe_condition("not (nodes.collect.count < 5)", ctx) is True

    for dangerous in (
        "__import__('os').system('id')",
        "open('/etc/passwd').read()",
        "inputs.__class__.__mro__",
        "lambda x: x",
        "[x for x in range(10)]",
    ):
        with pytest.raises(UnsafeExpressionError):
            validate_safe_condition(dangerous)


def test_validator_detects_cycles_non_ancestors_unauthorized_caps_and_unsafe_retries() -> None:
    dsl, report = validate_workflow_dsl(_sample_dsl())
    assert dsl is not None and report.valid is True
    assert list(report.topological_order) == ["inp", "collect", "check", "review", "out"]

    # Cycle detection
    cyclic = _sample_dsl()
    cyclic["edges"].append({"source": "out", "target": "inp"})
    _, cyc_rep = validate_workflow_dsl(cyclic)
    assert cyc_rep.valid is False
    assert any(i.code == "graph_cycle" for i in cyc_rep.issues)

    # Non-ancestor template ref detection
    bad_ref = _sample_dsl()
    bad_ref["nodes"][1]["query"] = "{{nodes.out.output}}"
    _, ref_rep = validate_workflow_dsl(bad_ref)
    assert ref_rep.valid is False
    assert any(i.code == "non_ancestor_ref" for i in ref_rep.issues)

    # Unauthorized capability detection
    unauth = _sample_dsl()
    unauth["nodes"][1]["knowledge_space_ids"] = ["sp_secret"]
    _, unauth_rep = validate_workflow_dsl(unauth, authorized_knowledge_spaces={"base"})
    assert unauth_rep.valid is False
    assert any(i.code == "unauthorized_knowledge_space" for i in unauth_rep.issues)

    # Unsafe blind retry on external side-effect node
    side = _sample_dsl()
    side["nodes"].append(
        {
            "id": "send_mail",
            "type": "tool",
            "title": "发送邮件",
            "tool_name": "mcp__mail__send",
            "has_side_effect": True,
            "retry_policy": {"max_attempts": 3, "backoff_seconds": 5, "retry_on_side_effect": True},
        }
    )
    _, side_rep = validate_workflow_dsl(side)
    assert side_rep.valid is False
    assert any(i.code == "unsafe_side_effect_retry" for i in side_rep.issues)


def test_apply_workflow_patch_and_template_resolution_and_cron() -> None:
    dsl = WorkflowDSL.model_validate(_sample_dsl())
    patched, changes = apply_workflow_patch(
        dsl,
        [
            {"op": "add_node", "node": {"id": "check_norm", "type": "knowledge", "title": "核对组织规范", "query": "组织规范"}},
            {"op": "add_edge", "source": "inp", "target": "check_norm"},
            {"op": "add_edge", "source": "check_norm", "target": "review"},
            {"op": "set_schedule", "cron": "0 17 * * 5", "timezone": "Asia/Shanghai"},
        ],
    )
    assert any(n.id == "check_norm" for n in patched.nodes)
    assert patched.default_trigger == "schedule" and patched.schedule_cron == "0 17 * * 5"
    assert len(changes) == 4

    resolved = resolve_templates(
        {"msg": "周期={{inputs.period}}, 结果={{nodes.collect.output}}", "raw": "{{nodes.collect.count}}"},
        {"inputs": {"period": "W50"}, "nodes": {"collect": {"output": "OK", "count": 7}}},
    )
    assert resolved == {"msg": "周期=W50, 结果=OK", "raw": 7}

    # Friday 17:00 Asia/Shanghai after Monday 2026-12-14 00:00 UTC -> Friday 2026-12-18 09:00 UTC
    nxt = compute_next_cron_run("0 17 * * 5", "Asia/Shanghai", after=datetime(2026, 12, 14, 0, 0, tzinfo=UTC))
    assert nxt.weekday() == 4 and nxt.hour == 9 and nxt.minute == 0
