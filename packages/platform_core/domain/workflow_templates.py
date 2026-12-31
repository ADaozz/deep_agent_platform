"""Built-in parameterized initial Workflow Templates composed strictly from orthogonal primitives."""

from __future__ import annotations

import copy
from typing import Any

WORKFLOW_TEMPLATES: list[dict[str, Any]] = [
    {
        "template_id": "tpl_multi_level_approval",
        "name": "多级逐级审批（金额路由）",
        "category": "审批编排",
        "description": "主管审批 → 金额条件分流（> 50,000 进财务与总经理，否则走 ELSE）→ 各级驳回统一走驳回输出。完全由标准原语组合，无臃肿专属节点。",
        "tags": ["审批", "条件分支", "多级路由"],
        "dsl": {
            "schema_version": "1.0",
            "name": "多级逐级审批模板",
            "description": "标准多级审批组合模板，可按业务调整阈值与审批层级",
            "inputs": {
                "order_id": {"type": "string", "required": True, "description": "业务单号"},
                "title": {"type": "string", "required": True, "description": "申请标题"},
                "amount": {"type": "number", "required": True, "description": "申请金额（元）"},
                "reason": {"type": "string", "required": True, "description": "申请事由"},
            },
            "nodes": [
                {"id": "in_1", "type": "input", "title": "申请单入参"},
                {
                    "id": "rev_mgr",
                    "type": "human_review",
                    "title": "直属主管审批",
                    "review_prompt": "请审批「{{inputs.title}}」（单号 {{inputs.order_id}}，金额 ¥{{inputs.amount}}）。",
                    "assignee_policy": {"type": "submitter_manager", "code": "", "level": 1, "label": "发起人直属主管"},
                    "status_text": "待直属主管审批",
                    "require_reason_on_reject": True,
                },
                {
                    "id": "cond_amt",
                    "type": "condition",
                    "title": "金额分流",
                    "cases": [{"id": "high_amt", "label": "大于 50,000 元", "expression": "inputs.amount > 50000"}],
                },
                {
                    "id": "rev_fin",
                    "type": "human_review",
                    "title": "财务负责人复核",
                    "review_prompt": "大额单据复核：{{inputs.order_id}}（¥{{inputs.amount}}）。",
                    "assignee_policy": {"type": "role", "code": "FINANCE_AUDITOR", "level": 1, "label": "财务审核组"},
                    "status_text": "待财务负责人复核",
                    "require_reason_on_reject": True,
                },
                {
                    "id": "rev_gm",
                    "type": "human_review",
                    "title": "总经理终审",
                    "review_prompt": "大额单据终审：{{inputs.order_id}}（¥{{inputs.amount}}）。",
                    "assignee_policy": {"type": "role", "code": "GENERAL_MANAGER", "level": 1, "label": "总经理"},
                    "status_text": "待总经理终审",
                    "require_reason_on_reject": True,
                },
                {
                    "id": "out_ok",
                    "type": "output",
                    "title": "审批通过输出",
                    "status_text": "审批已通过",
                    "output_fields": {
                        "order_id": {"type": "string", "required": True, "value_template": "{{inputs.order_id}}"},
                        "final_decision": {"type": "string", "required": True, "value_template": "{{approval.final_decision}}"},
                        "approved": {"type": "boolean", "required": True, "value_template": "{{approval.approved}}"},
                    },
                },
                {
                    "id": "out_rej",
                    "type": "output",
                    "title": "审批驳回输出",
                    "status_text": "审批已驳回",
                    "output_fields": {
                        "order_id": {"type": "string", "required": True, "value_template": "{{inputs.order_id}}"},
                        "final_decision": {"type": "string", "required": True, "value_template": "{{approval.final_decision}}"},
                        "approved": {"type": "boolean", "required": True, "value_template": "{{approval.approved}}"},
                        "rejected_reason": {"type": "string", "required": False, "value_template": "{{approval.rejected_reason}}"},
                    },
                },
            ],
            "edges": [
                {"source": "in_1", "target": "rev_mgr"},
                {"source": "rev_mgr", "target": "cond_amt", "condition_label": "approved"},
                {"source": "rev_mgr", "target": "out_rej", "condition_label": "rejected"},
                {"source": "cond_amt", "target": "rev_fin", "condition_label": "high_amt"},
                {"source": "cond_amt", "target": "out_ok", "condition_label": "else"},
                {"source": "rev_fin", "target": "rev_gm", "condition_label": "approved"},
                {"source": "rev_fin", "target": "out_rej", "condition_label": "rejected"},
                {"source": "rev_gm", "target": "out_ok", "condition_label": "approved"},
                {"source": "rev_gm", "target": "out_rej", "condition_label": "rejected"},
            ],
        },
    },
    {
        "template_id": "tpl_sequential_approval",
        "name": "三级领导逐级审批",
        "category": "审批编排",
        "description": "从发起人的直属领导开始，沿汇报关系逐级审批。三级全部通过才批准，任一级驳回即结束。",
        "tags": ["审批", "逐级审批", "直属领导"],
        "dsl": {
            "schema_version": "1.0",
            "name": "三级领导逐级审批",
            "inputs": {
                "title": {"type": "string", "required": True, "description": "申请标题"},
                "reason": {"type": "string", "required": True, "description": "申请事由"},
            },
            "nodes": [
                {"id": "in_1", "type": "input", "title": "提交申请"},
                *[
                    {
                        "id": f"rev_{level}",
                        "type": "human_review",
                        "title": f"{label}审批",
                        "review_prompt": "请审批「{{inputs.title}}」\n申请事由：{{inputs.reason}}",
                        "assignee_policy": {"type": "submitter_manager", "level": level, "label": label},
                        "status_text": f"待{label}审批",
                        "require_reason_on_reject": True,
                    }
                    for level, label in enumerate(("直属领导", "二级领导", "三级领导"), start=1)
                ],
                {
                    "id": "out_ok",
                    "type": "output",
                    "title": "审批通过",
                    "output_fields": {
                        "approved": {"type": "boolean", "required": True, "value_template": "{{approval.approved}}"},
                        "final_decision": {"type": "string", "required": True, "value_template": "{{approval.final_decision}}"},
                    },
                },
                {
                    "id": "out_rej",
                    "type": "output",
                    "title": "审批驳回",
                    "output_fields": {
                        "approved": {"type": "boolean", "required": True, "value_template": "{{approval.approved}}"},
                        "final_decision": {"type": "string", "required": True, "value_template": "{{approval.final_decision}}"},
                        "rejected_reason": {"type": "string", "required": True, "value_template": "{{approval.rejected_reason}}"},
                    },
                },
            ],
            "edges": [
                {"source": "in_1", "target": "rev_1"},
                {"source": "rev_1", "target": "rev_2", "condition_label": "approved"},
                {"source": "rev_2", "target": "rev_3", "condition_label": "approved"},
                {"source": "rev_3", "target": "out_ok", "condition_label": "approved"},
                {"source": "rev_1", "target": "out_rej", "condition_label": "rejected"},
                {"source": "rev_2", "target": "out_rej", "condition_label": "rejected"},
                {"source": "rev_3", "target": "out_rej", "condition_label": "rejected"},
            ],
        },
    },
    {
        "template_id": "tpl_parallel_consensus",
        "name": "平行会签子流程（ALL）",
        "category": "可复用审批子流",
        "description": "使用并行出边 + 多个独立审批节点 + merge(ALL) 组合实现会签：全部并行分支通过才继续，可被主工作流通过子流程节点复用。",
        "tags": ["会签", "并行汇合", "子流程模板"],
        "dsl": {
            "schema_version": "1.0",
            "name": "平行会签子流程",
            "description": "所有并行分支全部确认通过后放行（可作为子工作流嵌入任意主流程）",
            "inputs": {
                "subject": {"type": "string", "required": True, "description": "会签事项标题"},
                "detail": {"type": "string", "required": False, "description": "会签说明"},
            },
            "nodes": [
                {"id": "in_1", "type": "input", "title": "会签入参"},
                {
                    "id": "rev_a",
                    "type": "human_review",
                    "title": "法务会签",
                    "review_prompt": "法务会签：{{inputs.subject}}\n{{inputs.detail}}",
                    "assignee_policy": {"type": "role", "code": "LEGAL_REVIEW", "level": 1, "label": "法务组"},
                    "status_text": "待法务会签",
                },
                {
                    "id": "rev_b",
                    "type": "human_review",
                    "title": "安全合规会签",
                    "review_prompt": "安全合规会签：{{inputs.subject}}\n{{inputs.detail}}",
                    "assignee_policy": {"type": "role", "code": "SEC_REVIEW", "level": 1, "label": "安全合规组"},
                    "status_text": "待安全合规会签",
                },
                {
                    "id": "mrg_all",
                    "type": "merge",
                    "title": "会签汇合（全部通过）",
                    "merge_join_mode": "all",
                },
                {"id": "out_1", "type": "output", "title": "会签通过输出", "instruction": "会签已全部通过：{{inputs.subject}}"},
            ],
            "edges": [
                {"source": "in_1", "target": "rev_a"},
                {"source": "in_1", "target": "rev_b"},
                {"source": "rev_a", "target": "mrg_all", "condition_label": "approved"},
                {"source": "rev_b", "target": "mrg_all", "condition_label": "approved"},
                {"source": "mrg_all", "target": "out_1"},
            ],
        },
    },
    {
        "template_id": "tpl_parallel_any_one",
        "name": "平行或签子流程（ANY 抢占）",
        "category": "可复用审批子流",
        "description": "使用并行出边 + 多个独立审批节点 + merge(ANY, cancel_remaining=true) 组合实现或签：任一分支通过立即推进并自动取消其余待办。",
        "tags": ["或签", "竞态汇合", "子流程模板"],
        "dsl": {
            "schema_version": "1.0",
            "name": "平行或签子流程",
            "description": "任一并行分支通过即放行，并自动取消其余等待分支与待办任务",
            "inputs": {
                "subject": {"type": "string", "required": True, "description": "或签事项标题"},
                "detail": {"type": "string", "required": False, "description": "审批内容说明"},
            },
            "nodes": [
                {"id": "in_1", "type": "input", "title": "或签入参"},
                {
                    "id": "rev_a",
                    "type": "human_review",
                    "title": "值班主管 A",
                    "review_prompt": "或签审批（A）：{{inputs.subject}}\n{{inputs.detail}}",
                    "assignee_policy": {"type": "role", "code": "ONCALL_MGR_A", "level": 1, "label": "值班主管 A"},
                    "status_text": "待值班主管 A 审批",
                },
                {
                    "id": "rev_b",
                    "type": "human_review",
                    "title": "值班主管 B",
                    "review_prompt": "或签审批（B）：{{inputs.subject}}\n{{inputs.detail}}",
                    "assignee_policy": {"type": "role", "code": "ONCALL_MGR_B", "level": 1, "label": "值班主管 B"},
                    "status_text": "待值班主管 B 审批",
                },
                {
                    "id": "mrg_any",
                    "type": "merge",
                    "title": "或签汇合（任一通过）",
                    "merge_join_mode": "any",
                    "merge_cancel_remaining": True,
                },
                {"id": "out_1", "type": "output", "title": "或签通过输出", "instruction": "或签已通过：{{inputs.subject}}"},
            ],
            "edges": [
                {"source": "in_1", "target": "rev_a"},
                {"source": "in_1", "target": "rev_b"},
                {"source": "rev_a", "target": "mrg_any", "condition_label": "approved"},
                {"source": "rev_b", "target": "mrg_any", "condition_label": "approved"},
                {"source": "mrg_any", "target": "out_1"},
            ],
        },
    },
    {
        "template_id": "tpl_resource_lease_ip_ban",
        "name": "批量资源定时管控（IP 封禁与自动解封）",
        "category": "资源协调与安全运营",
        "description": "基于声明式资源租约（Resource Lease）与按键幂等收敛，天然解决多源批量 IP 交集重复封禁、提前解封、部分失败与 Redis 锁阻塞问题。",
        "tags": ["资源租约", "IP 封禁", "无锁收敛", "安全运营"],
        "dsl": {
            "schema_version": "1.0",
            "name": "批量 IP 定时封禁与自动解封",
            "description": "多来源提交批量 IP 封禁申请：自动按资源键去重合并有效期、仅对状态变化项收敛、到期仅释放无其余活跃租约的资源",
            "inputs": {
                "ips": {"type": "array", "required": True, "description": "待封禁 IP 列表（JSON 数组或逗号分隔）"},
                "ttl_seconds": {"type": "number", "required": True, "default": 86400, "description": "封禁持续秒数（默认 86400 = 24h）"},
                "reason": {"type": "string", "required": True, "description": "封禁事由 / 告警单号"},
            },
            "nodes": [
                {"id": "in_1", "type": "input", "title": "批量封禁入参"},
                {
                    "id": "lease_ban",
                    "type": "resource_lease",
                    "title": "声明 IP 封禁租约",
                    "lease_action": "claim",
                    "lease_resource_type": "firewall_ip",
                    "lease_keys_source": "{{inputs.ips}}",
                    "lease_desired_state": "blocked",
                    "lease_ttl_seconds": 86400,
                    "lease_ttl_template": "{{inputs.ttl_seconds}}",
                    "lease_merge_policy": "presence_union",
                    "lease_reconcile_mode": "hybrid",
                    "input_mapping": {"reason": "{{inputs.reason}}"},
                },
                {
                    "id": "out_1",
                    "type": "output",
                    "title": "封禁租约结果报告",
                    "output_fields": {
                        "total": {"type": "number", "required": True, "value_template": "{{nodes.lease_ban.total}}"},
                        "transitioned_count": {
                            "type": "number",
                            "required": True,
                            "value_template": "{{nodes.lease_ban.transitioned_count}}",
                        },
                        "already_converged_count": {
                            "type": "number",
                            "required": True,
                            "value_template": "{{nodes.lease_ban.already_converged_count}}",
                        },
                        "items": {"type": "array", "required": True, "value_template": "{{nodes.lease_ban.items}}"},
                    },
                },
            ],
            "edges": [
                {"source": "in_1", "target": "lease_ban"},
                {"source": "lease_ban", "target": "out_1"},
            ],
        },
    },
    {
        "template_id": "tpl_delayed_followup",
        "name": "审批后定时延后执行",
        "category": "定时编排",
        "description": "演示人工确认 + 耐久 timer 节点（释放 Worker、崩溃可恢复）+ 自动后续动作的标准编排。",
        "tags": ["定时等待", "耐久恢复"],
        "dsl": {
            "schema_version": "1.0",
            "name": "审批后定时延后执行模板",
            "description": "人工通过后挂起等待指定时长再执行后续处理，全程持久化不占线程",
            "inputs": {
                "ticket_id": {"type": "string", "required": True, "description": "业务单号"},
                "summary": {"type": "string", "required": True, "description": "变更摘要"},
            },
            "nodes": [
                {"id": "in_1", "type": "input", "title": "工单入参"},
                {
                    "id": "rev_1",
                    "type": "human_review",
                    "title": "变更确认",
                    "review_prompt": "请确认是否安排延后执行：{{inputs.ticket_id}} - {{inputs.summary}}",
                },
                {
                    "id": "wait_1",
                    "type": "timer",
                    "title": "延后等待 1 小时",
                    "timer_mode": "duration",
                    "timer_delay_seconds": 3600,
                },
                {"id": "out_1", "type": "output", "title": "到期执行回执", "instruction": "定时已触发，已完成工单 {{inputs.ticket_id}} 的后续处理。"},
            ],
            "edges": [
                {"source": "in_1", "target": "rev_1"},
                {"source": "rev_1", "target": "wait_1", "condition_label": "approved"},
                {"source": "wait_1", "target": "out_1"},
            ],
        },
    },
]


def list_workflow_templates() -> list[dict[str, Any]]:
    return [
        {
            "template_id": t["template_id"],
            "name": t["name"],
            "category": t["category"],
            "description": t["description"],
            "tags": list(t["tags"]),
            "node_count": len(t["dsl"]["nodes"]),
            "dsl": copy.deepcopy(t["dsl"]),
        }
        for t in WORKFLOW_TEMPLATES
    ]


def get_workflow_template(template_id: str) -> dict[str, Any] | None:
    for t in WORKFLOW_TEMPLATES:
        if t["template_id"] == template_id:
            return copy.deepcopy(t)
    return None
