"use client";

import {
  Bell,
  ChevronDown,
  ChevronRight,
  Paperclip,
  Plus,
  Terminal,
  UserCheck,
  Webhook,
  Wrench,
  X,
} from "lucide-react";
import { useMemo, useState } from "react";
import { useModalHost } from "@/components/modal/ModalHost";
import { LibraryPickerModal } from "@/components/modal/Modals";
import { SelectMenu } from "@/components/ui/select-menu";
import {
  type AuthSession,
  type WorkflowAssigneePolicy,
  type WorkflowCommandSpec,
  type WorkflowDSL,
  type WorkflowHumanNotifyChannel,
  type WorkflowNodeSpec,
  type WorkflowTool,
} from "@/lib/api";
import { fieldClass, Section, smallButton, TemplateField, transparentFieldClass, useWorkflowReadOnly } from "./WorkflowFields";
import { InputDefinitions, reviewFields, reviewInputs } from "./WorkflowInputs";
import type { WorkflowVariable } from "./workflowGraph";
import { useTenantMembers } from "./workflowQueries";

const ASSIGNEE_POLICY_TYPES: Array<{
  value: WorkflowAssigneePolicy["type"];
  label: string;
}> = [
  { value: "role", label: "外部角色 / 审批组编码" },
  { value: "submitter_manager", label: "发起人直属主管" },
  { value: "submitter_dept_head", label: "发起人部门负责人" },
  { value: "biz_dept_owner", label: "成本中心 / 归属部门负责人" },
  { value: "input_var", label: "由入参变量动态指定" },
];

export function EmitCommandsEditor({
  commands,
  onChange,
}: {
  commands: WorkflowCommandSpec[];
  onChange: (next: WorkflowCommandSpec[]) => void;
}) {
  const readOnly = useWorkflowReadOnly();
  const [newCode, setNewCode] = useState("");
  const [newParamsRaw, setNewParamsRaw] = useState("{}");
  const [paramError, setParamError] = useState<string | null>(null);

  const handleAdd = () => {
    if (readOnly) return;
    const cleanCode = newCode.trim().toUpperCase().replace(/\s+/g, "_");
    if (!cleanCode) return;
    let parsedParams: Record<string, unknown> = {};
    const raw = newParamsRaw.trim();
    if (raw) {
      try {
        const val = JSON.parse(raw);
        if (!val || typeof val !== "object" || Array.isArray(val)) {
          setParamError("参数需为 JSON 对象，如 {\"amount\": \"{{inputs.amount}}\"}");
          return;
        }
        parsedParams = val as Record<string, unknown>;
      } catch {
        setParamError("JSON 格式无效");
        return;
      }
    }
    setParamError(null);
    onChange([...commands, { code: cleanCode, params: parsedParams }]);
    setNewCode("");
    setNewParamsRaw("{}");
  };

  return (
    <Section title="外部下发业务指令 (commands)" error={paramError ?? undefined}>
      {commands.length > 0 && (
        <div className="space-y-1.5" data-testid="emit-commands-list">
          {commands.map((cmd, idx) => (
            <div
              key={`${cmd.code}-${idx}`}
              className="flex items-start justify-between gap-2 rounded-lg border border-border/75 px-2.5 py-1.5 text-[11px]"
            >
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-1.5 font-mono font-medium text-foreground">
                  <Terminal className="size-3 shrink-0 text-muted-foreground" />
                  <span className="truncate">{cmd.code}</span>
                </div>
                {cmd.params && Object.keys(cmd.params).length > 0 && (
                  <div className="mt-0.5 truncate font-mono text-[10px] text-muted-foreground">
                    {JSON.stringify(cmd.params)}
                  </div>
                )}
              </div>
              {!readOnly && (
                <button
                  type="button"
                  aria-label={`删除业务指令 ${cmd.code}`}
                  onClick={() => onChange(commands.filter((_, i) => i !== idx))}
                  className="rounded p-0.5 text-muted-foreground hover:bg-muted hover:text-destructive"
                >
                  <X className="size-3" />
                </button>
              )}
            </div>
          ))}
        </div>
      )}
      {commands.length === 0 && readOnly && (
        <div className="rounded-lg border border-dashed border-border/70 px-2.5 py-2 text-[11px] text-muted-foreground">
          未配置外部业务指令
        </div>
      )}
      {!readOnly && (
        <div className="space-y-1.5">
          <div className="flex items-center gap-1.5">
            <input
              type="text"
              aria-label="业务指令码"
              data-testid="emit-command-code-input"
              placeholder="指令码，如 FREEZE_BUDGET"
              value={newCode}
              onChange={(e) => setNewCode(e.target.value)}
              className={`${transparentFieldClass} h-7 flex-1 py-1 font-mono text-[11px]`}
            />
            <button
              type="button"
              data-testid="emit-command-add-btn"
              disabled={!newCode.trim()}
              onClick={handleAdd}
              className="inline-flex h-7 shrink-0 cursor-pointer items-center gap-1 rounded-lg border border-foreground/15 px-2.5 text-[11px] font-medium text-foreground enabled:hover:bg-muted disabled:opacity-40"
            >
              <Plus className="size-3" /> 添加
            </button>
          </div>
          <input
            type="text"
            aria-label="业务指令参数 JSON"
            data-testid="emit-command-params-input"
            placeholder='参数 JSON，如 {"order_id":"{{inputs.order_id}}"}'
            value={newParamsRaw}
            onChange={(e) => setNewParamsRaw(e.target.value)}
            className={`${transparentFieldClass} h-7 py-1 font-mono text-[10.5px]`}
          />
        </div>
      )}
    </Section>
  );
}

const ON_REJECT_OPTIONS: Array<{ value: "cancel" | "continue"; label: string }> = [
  { value: "cancel", label: "未连驳回边时中止流程" },
  { value: "continue", label: "始终继续下游分支" },
];

const ROLE_LABELS: Record<string, string> = {
  org_owner: "所有者",
  org_admin: "管理员",
  member: "成员",
  viewer: "只读",
};

export function HumanReviewSettingsSection({
  session,
  dsl,
  spec,
  scopedVariables,
  workflowTools,
  notifyError,
  onUpdateNode,
  onCommitDsl,
}: {
  session: AuthSession;
  dsl?: WorkflowDSL;
  spec: WorkflowNodeSpec;
  scopedVariables: WorkflowVariable[];
  workflowTools: WorkflowTool[];
  notifyError?: string;
  onUpdateNode: (patch: Partial<WorkflowNodeSpec>) => void;
  onCommitDsl?: (next: WorkflowDSL) => void;
}) {
  const readOnly = useWorkflowReadOnly();
  const modal = useModalHost();
  const { data: members = [] } = useTenantMembers(session, true);
  const [showMoreOptions, setShowMoreOptions] = useState(
    Boolean(notifyError || (spec.emit_commands?.length ?? 0) > 0),
  );
  const [approverTab, setApproverTab] = useState<"platform" | "external">(
    spec.assignee_policy ? "external" : "platform",
  );
  const [addingRole, setAddingRole] = useState(false);
  const [newRoleCode, setNewRoleCode] = useState("");
  const [newRoleName, setNewRoleName] = useState("");

  const channels = spec.notify_channels ?? [];
  const attachmentSources = spec.review_attachment_sources ?? [];
  const approverIds = spec.reviewer_principal_ids ?? [];
  const externalRoles = dsl?.external_roles ?? [];
  const policy = spec.assignee_policy ?? null;
  const commands = spec.emit_commands ?? [];

  const memberMap = useMemo(
    () => new Map(members.map((m) => [m.principal_id, m])),
    [members],
  );

  const availableMemberOptions = useMemo(
    () =>
      members
        .filter((m) => !approverIds.includes(m.principal_id))
        .map((m) => {
          const name = m.display_name?.trim() || m.email?.trim() || m.principal_id;
          const role = ROLE_LABELS[m.role] ?? m.role;
          return {
            value: m.principal_id,
            label: m.email && m.display_name ? `${name} (${m.email}) · ${role}` : `${name} · ${role}`,
          };
        }),
    [members, approverIds],
  );

  const fileCandidates = useMemo(
    () =>
      scopedVariables.filter(
        (v) =>
          v.kind === "file" ||
          v.path.endsWith(".artifact_ids") ||
          v.path.endsWith(".file_id") ||
          v.path.endsWith(".attachment_ids") ||
          v.kind === "json",
      ),
    [scopedVariables],
  );

  const optionalActiveCount = useMemo(() => {
    let count = 0;
    if (channels.length > 0) count++;
    if (attachmentSources.length > 0) count++;
    if ((spec.review_fields?.length ?? 0) > 0) count++;
    if (spec.require_reason_on_reject) count++;
    if (spec.allow_skip) count++;
    if (spec.allow_agent_review) count++;
    if (spec.on_reject === "continue") count++;
    if (commands.length > 0) count++;
    return count;
  }, [
    channels.length,
    attachmentSources.length,
    spec.review_fields?.length,
    spec.require_reason_on_reject,
    spec.allow_skip,
    spec.allow_agent_review,
    spec.on_reject,
    commands.length,
  ]);

  const updateChannel = (index: number, patch: Partial<WorkflowHumanNotifyChannel>) => {
    const next = channels.map((ch, i) => (i === index ? { ...ch, ...patch } : ch));
    onUpdateNode({ notify_channels: next });
  };

  const removeChannel = (index: number) => {
    onUpdateNode({ notify_channels: channels.filter((_, i) => i !== index) });
  };

  const addChannel = (channelType: "connector" | "webhook") => {
    const firstTool = workflowTools[0];
    const created: WorkflowHumanNotifyChannel =
      channelType === "connector"
        ? {
            id: `ch_${Math.random().toString(36).slice(2, 6)}`,
            channel_type: "connector",
            label: firstTool ? `${firstTool.connector_name} · ${firstTool.name}` : "连接器通知",
            connector_id: firstTool?.connector_id ?? null,
            tool_name: firstTool?.name ?? null,
            recipients: [],
            title_template: "",
            message_template: "",
          }
        : {
            id: `wh_${Math.random().toString(36).slice(2, 6)}`,
            channel_type: "webhook",
            label: "钉钉 / 飞书 Webhook",
            webhook_url: "",
            recipients: [],
            title_template: "",
            message_template: "",
          };
    onUpdateNode({ notify_channels: [...channels, created] });
  };

  const addApprover = (principalId: string) => {
    const clean = principalId.trim();
    if (!clean || approverIds.includes(clean)) return;
    onUpdateNode({ reviewer_principal_ids: [...approverIds, clean] });
  };

  const removeApprover = (principalId: string) => {
    onUpdateNode({ reviewer_principal_ids: approverIds.filter((id) => id !== principalId) });
  };

  const handleAddExternalRole = () => {
    const cleanCode = newRoleCode.trim().toUpperCase().replace(/\s+/g, "_");
    const cleanName = newRoleName.trim() || cleanCode;
    if (!cleanCode) return;
    if (dsl && onCommitDsl && !externalRoles.some((r) => r.code === cleanCode)) {
      const nextNodes = dsl.nodes.map((n) =>
        n.id === spec.id
          ? {
              ...n,
              assignee_policy: {
                type: "role" as const,
                code: cleanCode,
                label: cleanName,
                level: 1,
              },
            }
          : n,
      );
      onCommitDsl({
        ...dsl,
        external_roles: [...externalRoles, { code: cleanCode, name: cleanName }],
        nodes: nextNodes,
      });
    } else {
      onUpdateNode({
        assignee_policy: { type: "role", code: cleanCode, label: cleanName, level: 1 },
      });
    }
    setNewRoleCode("");
    setNewRoleName("");
    setAddingRole(false);
  };

  return (
    <div className="space-y-4">
      {/* 1. Core Setting: Dual-Channel Approver Config (Platform Members vs External Zero-PII Policy) */}
      <Section
        title="审批人配置"
        actions={
          <div className="inline-flex rounded-md border border-border/75 bg-muted/35 p-0.5 text-[10.5px]">
            <button
              type="button"
              data-testid="human-approver-mode-platform"
              onClick={() => setApproverTab("platform")}
              className={`cursor-pointer rounded px-1.5 py-0.5 transition-colors ${
                approverTab === "platform"
                  ? "bg-background font-medium text-foreground shadow-2xs"
                  : "text-muted-foreground hover:text-foreground"
              }`}
            >
              平台内成员
            </button>
            <button
              type="button"
              data-testid="human-approver-mode-external"
              onClick={() => setApproverTab("external")}
              className={`cursor-pointer rounded px-1.5 py-0.5 transition-colors ${
                approverTab === "external"
                  ? "bg-background font-medium text-foreground shadow-2xs"
                  : "text-muted-foreground hover:text-foreground"
              }`}
            >
              外部策略
              {policy && <span className="ml-1 inline-block size-1.5 rounded-full bg-[#155EEF]" />}
            </button>
          </div>
        }
      >
        {approverTab === "platform" ? (
          <div className="space-y-2" data-testid="human-review-approver-picker">
            {approverIds.length > 0 ? (
              <div className="flex flex-wrap gap-1.5">
                {approverIds.map((pid) => {
                  const member = memberMap.get(pid);
                  const label = member?.display_name?.trim() || member?.email?.trim() || pid;
                  return (
                    <span
                      key={pid}
                      title={member?.email ? `${label} (${member.email})` : pid}
                      className="inline-flex max-w-full items-center gap-1 rounded-md border border-border/80 bg-muted/45 px-2 py-1 text-[11px] font-medium text-foreground"
                    >
                      <UserCheck className="size-3 shrink-0 text-amber-600 dark:text-amber-400" />
                      <span className="truncate">{label}</span>
                      {!readOnly && (
                        <button
                          type="button"
                          aria-label={`移除审批人 ${label}`}
                          onClick={() => removeApprover(pid)}
                          className="ml-0.5 rounded p-0.5 text-muted-foreground hover:bg-muted hover:text-destructive"
                        >
                          <X className="size-2.5" />
                        </button>
                      )}
                    </span>
                  );
                })}
              </div>
            ) : (
              <div className="rounded-lg border border-dashed border-border/75 bg-muted/20 px-2.5 py-1.5 text-[11px] text-muted-foreground">
                未指定特定人（平台内运行时任意有权限成员均可审批）
              </div>
            )}

            {!readOnly && availableMemberOptions.length > 0 && (
              <SelectMenu
                ariaLabel="添加审批人"
                testId="human-add-approver-select"
                value=""
                placeholder="+ 添加审批人…"
                onChange={addApprover}
                options={availableMemberOptions}
                className="h-8 w-full text-xs"
              />
            )}
          </div>
        ) : (
          <div className="space-y-2.5 rounded-xl border border-border/75 bg-muted/15 p-2.5" data-testid="human-review-external-policy">
            <div className="space-y-1">
              <div className="flex items-center justify-between">
                <span className="text-[11px] font-medium text-foreground">审批对象策略</span>
                {policy && !readOnly && (
                  <button
                    type="button"
                    onClick={() => onUpdateNode({ assignee_policy: null })}
                    className="cursor-pointer text-[10.5px] text-muted-foreground hover:text-destructive"
                  >
                    清除策略
                  </button>
                )}
              </div>
              <SelectMenu
                ariaLabel="外部审批对象策略"
                testId="human-assignee-policy-type"
                disabled={readOnly}
                value={policy?.type ?? ""}
                placeholder="选择策略（如外部角色组 / 直属主管）"
                onChange={(val) => {
                  if (readOnly) return;
                  if (!val) {
                    onUpdateNode({ assignee_policy: null });
                    return;
                  }
                  const pType = val as WorkflowAssigneePolicy["type"];
                  const foundLabel = ASSIGNEE_POLICY_TYPES.find((o) => o.value === pType)?.label ?? "";
                  onUpdateNode({
                    assignee_policy: {
                      type: pType,
                      code: pType === "role" ? (externalRoles[0]?.code ?? "") : "",
                      level: 1,
                      label: pType === "role" ? (externalRoles[0]?.name ?? "") : foundLabel,
                    },
                  });
                }}
                options={[
                  { value: "", label: "未配置（仅由 OA 自行路由）" },
                  ...ASSIGNEE_POLICY_TYPES,
                ]}
                className="h-8 w-full text-xs"
              />
            </div>

            {policy?.type === "role" && (
              <div className="space-y-1.5">
                <div className="flex items-center justify-between">
                  <span className="text-[11px] text-muted-foreground">角色 / 审批组编码（非敏感字典）</span>
                  {!readOnly && (
                    <button
                      type="button"
                      data-testid="human-add-external-role-toggle"
                      onClick={() => setAddingRole((v) => !v)}
                      className="cursor-pointer text-[10.5px] font-medium text-[#155EEF] hover:underline"
                    >
                      {addingRole ? "取消" : "+ 新增角色编码"}
                    </button>
                  )}
                </div>
                {externalRoles.length > 0 && !addingRole && (
                  <SelectMenu
                    ariaLabel="选择外部角色编码"
                    testId="human-external-role-select"
                    disabled={readOnly}
                    value={policy.code ?? ""}
                    placeholder="选择角色编码…"
                    onChange={(code) => {
                      const matched = externalRoles.find((r) => r.code === code);
                      onUpdateNode({
                        assignee_policy: {
                          ...policy,
                          code,
                          label: matched?.name || code,
                        },
                      });
                    }}
                    options={externalRoles.map((r) => ({
                      value: r.code,
                      label: `${r.name} (${r.code})`,
                    }))}
                    className="h-8 w-full text-xs"
                  />
                )}
                {!readOnly && (addingRole || externalRoles.length === 0) && (
                  <div className="flex items-center gap-1.5">
                    <input
                      type="text"
                      aria-label="新角色编码"
                      data-testid="human-new-role-code"
                      placeholder="编码，如 FINANCE_AUDITOR"
                      value={newRoleCode}
                      onChange={(e) => setNewRoleCode(e.target.value)}
                      className={`${fieldClass} h-7 flex-1 py-1 font-mono text-[11px]`}
                    />
                    <input
                      type="text"
                      aria-label="新角色名称"
                      data-testid="human-new-role-name"
                      placeholder="名称，如 财务审核组"
                      value={newRoleName}
                      onChange={(e) => setNewRoleName(e.target.value)}
                      className={`${fieldClass} h-7 flex-1 py-1 text-[11px]`}
                    />
                    <button
                      type="button"
                      data-testid="human-new-role-save"
                      disabled={!newRoleCode.trim()}
                      onClick={handleAddExternalRole}
                      className="inline-flex h-7 shrink-0 cursor-pointer items-center rounded-lg bg-foreground px-2 text-[11px] font-medium text-background disabled:opacity-40"
                    >
                      保存
                    </button>
                  </div>
                )}
              </div>
            )}

            {(policy?.type === "submitter_manager" || policy?.type === "submitter_dept_head") && (
              <div className="flex items-center justify-between gap-2 text-[11px]">
                <span className="text-muted-foreground">向上汇报层级</span>
                <SelectMenu
                  ariaLabel="向上层级"
                  disabled={readOnly}
                  value={String(policy.level ?? 1)}
                  onChange={(v) =>
                    onUpdateNode({ assignee_policy: { ...policy, level: Number(v) || 1 } })
                  }
                  options={[
                    { value: "1", label: "第 1 级（直属）" },
                    { value: "2", label: "第 2 级" },
                    { value: "3", label: "第 3 级" },
                  ]}
                  className="h-7 w-32 text-[11px]"
                />
              </div>
            )}

            {policy?.type === "input_var" && (
              <div className="space-y-1">
                <span className="text-[11px] text-muted-foreground">入参或上游变量路径</span>
                <SelectMenu
                  ariaLabel="审批人变量路径"
                  disabled={readOnly}
                  value={policy.code ?? ""}
                  placeholder="选择包含审批人标识的变量…"
                  onChange={(path) =>
                    onUpdateNode({
                      assignee_policy: { ...policy, code: path, label: `变量 ${path}` },
                    })
                  }
                  options={scopedVariables.map((v) => ({
                    value: v.path,
                    label: `${v.group} / ${v.path}`,
                  }))}
                  className="h-8 w-full text-xs"
                />
              </div>
            )}

            <div className="space-y-1 pt-0.5">
              <div className="text-[11px] font-medium text-foreground">对外进度文案 (status_text)</div>
              <input
                type="text"
                aria-label="对外进度文案"
                data-testid="human-status-text-input"
                disabled={readOnly}
                readOnly={readOnly}
                placeholder={readOnly ? "未配置" : `默认：待${spec.title || "人工审批"}（支持 {{inputs.xxx}}）`}
                value={spec.status_text ?? ""}
                onChange={(e) => {
                  if (!readOnly) onUpdateNode({ status_text: e.target.value });
                }}
                className={`${fieldClass} h-8 text-xs`}
              />
            </div>
          </div>
        )}
      </Section>

      {/* 2. Core Setting: Review Prompt */}
      <TemplateField
        label="审批说明"
        rows={3}
        value={spec.review_prompt ?? ""}
        onChange={(review_prompt) => onUpdateNode({ review_prompt })}
        variables={scopedVariables}
        placeholder="例如：请审核单据 {{inputs.order_id}}（金额 ¥{{inputs.amount}}）"
      />

      {/* 3. Progressive Disclosure: Optional Review Rules, Attachments, Notifications & Custom Form */}
      <div className="rounded-xl border border-border/70">
        <button
          type="button"
          data-testid="human-review-more-options-toggle"
          onClick={() => setShowMoreOptions((v) => !v)}
          className="flex w-full cursor-pointer items-center justify-between gap-2 px-2.5 py-2 text-left text-[11px] font-medium text-foreground/85 hover:text-foreground"
        >
          <span className="inline-flex items-center gap-1.5">
            {showMoreOptions ? (
              <ChevronDown className="size-3.5 text-muted-foreground" />
            ) : (
              <ChevronRight className="size-3.5 text-muted-foreground" />
            )}
            更多审批选项
          </span>
          <span className="text-[10px] text-muted-foreground">
            {optionalActiveCount > 0 ? `已配 ${optionalActiveCount} 项` : "通知 / 附件 / 表单"}
          </span>
        </button>

        {showMoreOptions && (
          <fieldset
            disabled={readOnly}
            className="min-w-0 space-y-4 border-t border-border/60 p-2.5"
            data-testid="human-review-more-options-body"
          >
            {/* 待审核附件来源 */}
            <Section
              title="待审核附件（可选）"
              actions={
                readOnly ? undefined : (
                  <div className="flex items-center gap-1.5">
                  {fileCandidates.length > 0 && (
                    <SelectMenu
                      ariaLabel="从上游变量添加审核附件"
                      value=""
                      placeholder="+ 上游变量"
                      onChange={(path) => {
                        if (!path) return;
                        const expr = `{{${path}}}`;
                        if (!attachmentSources.includes(expr)) {
                          onUpdateNode({ review_attachment_sources: [...attachmentSources, expr] });
                        }
                      }}
                      options={fileCandidates.map((v) => ({ value: v.path, label: `${v.group} / ${v.label}` }))}
                      className="h-6 w-28 text-[10.5px]"
                    />
                  )}
                  <button
                    type="button"
                    className={smallButton}
                    onClick={async () => {
                      const picked = await modal.open(LibraryPickerModal, { session });
                      if (!picked?.length) return;
                      const merged = Array.from(new Set([...attachmentSources, ...picked.map((f) => f.file_id)]));
                      onUpdateNode({ review_attachment_sources: merged });
                    }}
                  >
                    <Plus className="size-3" /> 资料库
                  </button>
                </div>
                )
              }
            >
              {attachmentSources.length === 0 ? (
                <div className="rounded-lg border border-dashed border-border/80 px-2.5 py-2 text-[11px] text-muted-foreground">
                  未指定时自动附带上游节点生成的成果文件
                </div>
              ) : (
                <div className="space-y-1">
                  {attachmentSources.map((src, idx) => (
                    <div
                      key={`${src}-${idx}`}
                      className="flex items-center justify-between gap-2 rounded-lg border border-border/70 bg-background px-2.5 py-1.5 text-[11px]"
                    >
                      <span className="flex min-w-0 items-center gap-1.5 font-mono">
                        <Paperclip className="size-3 shrink-0 text-amber-600 dark:text-amber-400" />
                        <span className="truncate">{src}</span>
                      </span>
                      <button
                        type="button"
                        aria-label={`移除附件来源 ${src}`}
                        onClick={() =>
                          onUpdateNode({ review_attachment_sources: attachmentSources.filter((_, i) => i !== idx) })
                        }
                        className="rounded p-0.5 text-muted-foreground hover:bg-muted hover:text-destructive"
                      >
                        <X className="size-3" />
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </Section>

            {/* 提醒与外部通知渠道 */}
            <Section
              title="通知渠道"
              error={notifyError}
              actions={
                <div className="flex items-center gap-1">
                  <button
                    type="button"
                    data-testid="human-add-connector-notify"
                    onClick={() => addChannel("connector")}
                    className={smallButton}
                    title="通过邮件 / 钉钉等已授权连接器发送提醒"
                  >
                    <Wrench className="size-3" /> 连接器
                  </button>
                  <button
                    type="button"
                    data-testid="human-add-webhook-notify"
                    onClick={() => addChannel("webhook")}
                    className={smallButton}
                    title="通过钉钉 / 飞书 / 自定义 Webhook 机器人发送提醒"
                  >
                    <Webhook className="size-3" /> Webhook
                  </button>
                </div>
              }
            >
              <label className="flex cursor-pointer items-center justify-between gap-2 rounded-lg border border-border/70 bg-background px-2.5 py-1.5 text-[11px]">
                <span className="flex items-center gap-1.5 text-foreground/85">
                  <Bell className="size-3.5 text-amber-500" />
                  平台内待办提醒
                </span>
                <input
                  type="checkbox"
                  checked={spec.notify_platform !== false}
                  onChange={(e) => onUpdateNode({ notify_platform: e.target.checked })}
                  className="accent-indigo-600"
                />
              </label>

              {channels.length > 0 && (
                <div className="space-y-2 pt-1" data-testid="human-notify-channels-list">
                  {channels.map((ch, idx) => (
                    <div
                      key={ch.id || idx}
                      className="space-y-2 rounded-lg border border-border/75 bg-background p-2 text-[11px]"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <input
                          type="text"
                          aria-label="通知渠道名称"
                          value={ch.label ?? ""}
                          placeholder={ch.channel_type === "connector" ? "如：企业邮件提醒" : "如：钉钉审批群机器人"}
                          onChange={(e) => updateChannel(idx, { label: e.target.value })}
                          className="min-w-0 flex-1 rounded-md border border-transparent bg-transparent px-1 py-0.5 text-[11.5px] font-medium text-foreground outline-none hover:border-border/70 focus:border-indigo-500/60 focus:bg-background"
                        />
                        <button
                          type="button"
                          aria-label="删除通知渠道"
                          onClick={() => removeChannel(idx)}
                          className="rounded p-1 text-muted-foreground hover:bg-muted hover:text-destructive"
                        >
                          <X className="size-3" />
                        </button>
                      </div>

                      {ch.channel_type === "connector" ? (
                        workflowTools.length > 0 ? (
                          <SelectMenu
                            ariaLabel="选择通知连接器工具"
                            value={ch.tool_name ?? ""}
                            placeholder="选择邮件 / 钉钉 / 飞书连接器工具…"
                            onChange={(toolName) => {
                              const matched = workflowTools.find((t) => t.name === toolName);
                              updateChannel(idx, {
                                tool_name: toolName || null,
                                connector_id: matched?.connector_id ?? null,
                                label: ch.label || (matched ? `${matched.connector_name} · ${matched.name}` : ""),
                              });
                            }}
                            options={workflowTools.map((t) => ({
                              value: t.name,
                              label: `${t.connector_name} · ${t.name}`,
                            }))}
                            className="h-7 w-full text-[11px]"
                          />
                        ) : (
                          <div className="rounded-lg border border-dashed border-border/70 px-2 py-1.5 text-[10.5px] text-muted-foreground">
                            当前空间暂无可用连接器，请先安装或改用 Webhook。
                          </div>
                        )
                      ) : (
                        <input
                          type="url"
                          aria-label="Webhook 地址"
                          placeholder="https://oapi.dingtalk.com/robot/send?access_token=..."
                          value={ch.webhook_url ?? ""}
                          onChange={(e) => updateChannel(idx, { webhook_url: e.target.value })}
                          className={`${fieldClass} h-7 py-1 font-mono text-[10.5px]`}
                        />
                      )}

                      <input
                        type="text"
                        aria-label="通知接收人"
                        placeholder="接收人（邮箱或手机号，逗号分隔，可选）"
                        value={(ch.recipients ?? []).join(", ")}
                        onChange={(e) =>
                          updateChannel(idx, {
                            recipients: e.target.value
                              .split(/[,，]/)
                              .map((s) => s.trim())
                              .filter(Boolean),
                          })
                        }
                        className={`${fieldClass} h-7 py-1 text-[11px]`}
                      />
                      <input
                        type="text"
                        aria-label="通知标题模板"
                        placeholder="标题模板（默认：待审批：{{review.title}}）"
                        value={ch.title_template ?? ""}
                        onChange={(e) => updateChannel(idx, { title_template: e.target.value })}
                        className={`${fieldClass} h-7 py-1 text-[11px]`}
                      />
                    </div>
                  ))}
                </div>
              )}
            </Section>

            {/* 审核结果与拒绝策略 */}
            <Section title="驳回默认行为">
              <SelectMenu
                ariaLabel="审核拒绝后行为"
                value={spec.on_reject ?? "cancel"}
                onChange={(val) => onUpdateNode({ on_reject: val as "cancel" | "continue" })}
                options={ON_REJECT_OPTIONS}
                className="h-8 w-full text-xs"
              />
            </Section>

            <div className="space-y-1.5">
              <label className="flex cursor-pointer items-center justify-between gap-2 rounded-lg border border-border/70 bg-background px-2.5 py-1.5 text-[11px]">
                <span className="text-foreground/85">允许审核人回传附件</span>
                <input
                  type="checkbox"
                  checked={spec.allow_response_attachments !== false}
                  onChange={(e) => onUpdateNode({ allow_response_attachments: e.target.checked })}
                  className="accent-indigo-600"
                />
              </label>
              <label className="flex cursor-pointer items-center justify-between gap-2 rounded-lg border border-border/70 bg-background px-2.5 py-1.5 text-[11px]">
                <span className="text-foreground/85">拒绝时必须填写原因</span>
                <input
                  type="checkbox"
                  checked={Boolean(spec.require_reason_on_reject)}
                  onChange={(e) => onUpdateNode({ require_reason_on_reject: e.target.checked })}
                  className="accent-indigo-600"
                />
              </label>
              <label className="flex cursor-pointer items-center justify-between gap-2 rounded-lg border border-border/70 bg-background px-2.5 py-1.5 text-[11px]">
                <span className="text-foreground/85">允许用户跳过此节点继续后续流程</span>
                <input
                  type="checkbox"
                  checked={Boolean(spec.allow_skip)}
                  onChange={(e) => onUpdateNode({ allow_skip: e.target.checked })}
                  className="accent-indigo-600"
                />
              </label>
              <label className="flex cursor-pointer items-center justify-between gap-2 rounded-lg border border-border/70 bg-background px-2.5 py-1.5 text-[11px]">
                <span className="text-foreground/85">允许授权 Agent 代为审核</span>
                <input
                  type="checkbox"
                  checked={Boolean(spec.allow_agent_review)}
                  onChange={(e) => onUpdateNode({ allow_agent_review: e.target.checked })}
                  className="accent-indigo-600"
                />
              </label>
            </div>

            <EmitCommandsEditor
              commands={commands}
              onChange={(emit_commands) => onUpdateNode({ emit_commands })}
            />

            <InputDefinitions
              review
              session={session}
              fields={reviewInputs(spec.review_fields)}
              onChange={(fields) =>
                onUpdateNode({ review_fields: reviewFields(fields, spec.review_fields) })
              }
            />
          </fieldset>
        )}
      </div>
    </div>
  );
}
