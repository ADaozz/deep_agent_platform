"use client";

import { ChevronDown, ChevronRight, Plus, Shield, Trash2 } from "lucide-react";
import React, { useState } from "react";
import type {
  MaskingCustomPattern,
  MaskingPreset,
  MaskingScope,
  MaskingStrategy,
  NodeMaskingPolicy,
  WorkflowNodeType,
} from "@/lib/api";
import { fieldClass } from "./WorkflowFields";

const PRESET_OPTIONS: Array<{ id: MaskingPreset; label: string; example: string }> = [
  { id: "phone_cn", label: "手机号", example: "138****5678" },
  { id: "id_card_cn", label: "身份证号", example: "3101**********1234" },
  { id: "bank_card", label: "银行卡号", example: "6222 **** **** 1234" },
  { id: "email", label: "电子邮箱", example: "a***@corp.com" },
  { id: "secret_key", label: "密钥 / Token", example: "[REDACTED_SECRET]" },
  { id: "ipv4", label: "IPv4 地址", example: "10.*.*.25" },
];

const SCOPE_OPTIONS: Array<{ id: MaskingScope; label: string; nodeTypes?: WorkflowNodeType[] }> = [
  { id: "input_to_llm", label: "入模型前脱敏", nodeTypes: ["llm"] },
  { id: "node_output", label: "节点产出脱敏" },
  { id: "logs_and_trace", label: "运行日志与轨迹脱敏" },
  { id: "api_response", label: "API 响应脱敏", nodeTypes: ["output"] },
];

const STRATEGY_OPTIONS: Array<{ id: MaskingStrategy; label: string }> = [
  { id: "mask_partial", label: "部分遮蔽" },
  { id: "redact", label: "完全掩码" },
  { id: "placeholder_token", label: "占位符标记" },
];

function defaultScopesForNode(nodeType: WorkflowNodeType): MaskingScope[] {
  if (nodeType === "llm") return ["input_to_llm", "logs_and_trace"];
  if (nodeType === "output") return ["api_response", "logs_and_trace"];
  return ["node_output", "logs_and_trace"];
}

export function WorkflowMaskingSection({
  nodeType,
  policy,
  candidateFields = [],
  onChange,
}: {
  nodeType: WorkflowNodeType;
  policy: NodeMaskingPolicy | null | undefined;
  candidateFields?: string[];
  onChange: (next: NodeMaskingPolicy | null) => void;
}) {
  const activePolicy: NodeMaskingPolicy = policy ?? {
    enabled: false,
    apply_to: defaultScopesForNode(nodeType),
    strategy: "mask_partial",
    presets: [],
    target_fields: [],
    custom_patterns: [],
  };

  const [expanded, setExpanded] = useState(Boolean(activePolicy.enabled));
  const [newFieldName, setNewFieldName] = useState("");

  const availableScopes = SCOPE_OPTIONS.filter((s) => !s.nodeTypes || s.nodeTypes.includes(nodeType));
  const ruleCount =
    (activePolicy.presets?.length ?? 0) +
    (activePolicy.target_fields?.length ?? 0) +
    (activePolicy.custom_patterns?.length ?? 0);

  const patchPolicy = (patch: Partial<NodeMaskingPolicy>) => {
    onChange({
      ...activePolicy,
      ...patch,
    });
  };

  const toggleScope = (scope: MaskingScope) => {
    const cur = activePolicy.apply_to ?? [];
    const next = cur.includes(scope) ? cur.filter((s) => s !== scope) : [...cur, scope];
    patchPolicy({ apply_to: next.length > 0 ? next : [scope] });
  };

  const togglePreset = (preset: MaskingPreset) => {
    const cur = activePolicy.presets ?? [];
    const next = cur.includes(preset) ? cur.filter((p) => p !== preset) : [...cur, preset];
    patchPolicy({ presets: next });
  };

  const toggleField = (field: string) => {
    const cur = activePolicy.target_fields ?? [];
    const next = cur.includes(field) ? cur.filter((f) => f !== field) : [...cur, field];
    patchPolicy({ target_fields: next });
  };

  const addCustomField = () => {
    const clean = newFieldName.trim();
    if (!clean) return;
    const cur = activePolicy.target_fields ?? [];
    if (!cur.includes(clean)) {
      patchPolicy({ target_fields: [...cur, clean] });
    }
    setNewFieldName("");
  };

  const addPattern = () => {
    const cur = activePolicy.custom_patterns ?? [];
    patchPolicy({
      custom_patterns: [...cur, { name: `规则_${cur.length + 1}`, pattern: "", replacement: "***" }],
    });
  };

  const updatePattern = (idx: number, patch: Partial<MaskingCustomPattern>) => {
    const cur = [...(activePolicy.custom_patterns ?? [])];
    cur[idx] = { ...cur[idx], ...patch };
    patchPolicy({ custom_patterns: cur });
  };

  const removePattern = (idx: number) => {
    const cur = (activePolicy.custom_patterns ?? []).filter((_, i) => i !== idx);
    patchPolicy({ custom_patterns: cur });
  };

  return (
    <div
      data-testid="workflow-node-masking-section"
      className="rounded-xl border border-border/75 bg-muted/20 text-xs"
    >
      <div className="flex items-center justify-between gap-2 px-2.5 py-2">
        <button
          type="button"
          onClick={() => setExpanded((v) => !v)}
          className="flex min-w-0 flex-1 cursor-pointer items-center gap-1.5 text-left"
        >
          {expanded ? (
            <ChevronDown className="size-3.5 shrink-0 text-muted-foreground" />
          ) : (
            <ChevronRight className="size-3.5 shrink-0 text-muted-foreground" />
          )}
          <Shield className="size-3.5 shrink-0 text-muted-foreground" />
          <span className="truncate font-medium text-foreground">节点级数据脱敏</span>
          {activePolicy.enabled && (
            <span className="shrink-0 rounded border border-border/80 bg-background px-1.5 py-0.25 font-mono text-[10px] text-foreground/80">
              {ruleCount} 条规则
            </span>
          )}
        </button>

        <label className="inline-flex shrink-0 cursor-pointer items-center gap-1.5 text-[11px] text-muted-foreground">
          <input
            type="checkbox"
            data-testid="node-masking-enabled-toggle"
            checked={Boolean(activePolicy.enabled)}
            onChange={(e) => {
              const nextEnabled = e.target.checked;
              if (nextEnabled) setExpanded(true);
              patchPolicy({
                enabled: nextEnabled,
                apply_to:
                  activePolicy.apply_to && activePolicy.apply_to.length > 0
                    ? activePolicy.apply_to
                    : defaultScopesForNode(nodeType),
              });
            }}
            className="size-3.5 accent-foreground"
          />
          <span>{activePolicy.enabled ? "已开启" : "关闭"}</span>
        </label>
      </div>

      {expanded && (
        <div className="space-y-3 border-t border-border/60 px-2.5 py-2.5">
          {/* Scopes */}
          <div className="space-y-1.5">
            <div className="text-[10.5px] font-medium text-muted-foreground">脱敏生效环节</div>
            <div className="flex flex-wrap gap-1.5">
              {availableScopes.map((sc) => {
                const active = (activePolicy.apply_to ?? []).includes(sc.id);
                return (
                  <button
                    key={sc.id}
                    type="button"
                    data-testid={`masking-scope-${sc.id}`}
                    onClick={() => toggleScope(sc.id)}
                    className={`cursor-pointer rounded-md border px-2 py-1 text-[10.5px] transition-colors ${
                      active
                        ? "border-foreground/50 bg-foreground text-background"
                        : "border-border/80 bg-background text-muted-foreground hover:text-foreground"
                    }`}
                  >
                    {sc.label}
                  </button>
                );
              })}
            </div>
          </div>

          {/* Strategy */}
          <div className="space-y-1.5">
            <div className="text-[10.5px] font-medium text-muted-foreground">脱敏策略</div>
            <div className="grid grid-cols-3 gap-1">
              {STRATEGY_OPTIONS.map((st) => {
                const active = (activePolicy.strategy ?? "mask_partial") === st.id;
                return (
                  <button
                    key={st.id}
                    type="button"
                    onClick={() => patchPolicy({ strategy: st.id })}
                    className={`cursor-pointer rounded-md border px-2 py-1 text-[10.5px] transition-colors ${
                      active
                        ? "border-foreground/50 bg-foreground/10 font-medium text-foreground"
                        : "border-border/80 bg-background text-muted-foreground hover:text-foreground"
                    }`}
                  >
                    {st.label}
                  </button>
                );
              })}
            </div>
          </div>

          {/* Built-in Presets */}
          <div className="space-y-1.5">
            <div className="text-[10.5px] font-medium text-muted-foreground">敏感信息内置规则</div>
            <div className="flex flex-wrap gap-1">
              {PRESET_OPTIONS.map((p) => {
                const active = (activePolicy.presets ?? []).includes(p.id);
                return (
                  <button
                    key={p.id}
                    type="button"
                    title={`示例：${p.example}`}
                    data-testid={`masking-preset-${p.id}`}
                    onClick={() => togglePreset(p.id)}
                    className={`cursor-pointer rounded-md border px-2 py-0.5 text-[10.5px] transition-colors ${
                      active
                        ? "border-foreground/50 bg-foreground/10 font-medium text-foreground"
                        : "border-border/75 bg-background text-muted-foreground hover:text-foreground"
                    }`}
                  >
                    {p.label}
                  </button>
                );
              })}
            </div>
          </div>

          {/* Target Fields */}
          <div className="space-y-1.5">
            <div className="text-[10.5px] font-medium text-muted-foreground">指定脱敏字段（按字段名/路径）</div>
            {candidateFields.length > 0 && (
              <div className="flex flex-wrap gap-1">
                {candidateFields.slice(0, 12).map((fname) => {
                  const active = (activePolicy.target_fields ?? []).includes(fname);
                  return (
                    <button
                      key={fname}
                      type="button"
                      onClick={() => toggleField(fname)}
                      className={`cursor-pointer rounded border px-1.5 py-0.5 font-mono text-[10px] transition-colors ${
                        active
                          ? "border-foreground/50 bg-foreground/10 font-medium text-foreground"
                          : "border-border/70 bg-background text-muted-foreground hover:text-foreground"
                      }`}
                    >
                      {fname}
                    </button>
                  );
                })}
              </div>
            )}
            <div className="flex items-center gap-1.5">
              <input
                type="text"
                placeholder="输入字段名或路径，如 bank_account"
                value={newFieldName}
                onChange={(e) => setNewFieldName(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    e.preventDefault();
                    addCustomField();
                  }
                }}
                className={`${fieldClass} h-7 flex-1 py-0.5 font-mono text-[11px]`}
              />
              <button
                type="button"
                onClick={addCustomField}
                className="inline-flex h-7 cursor-pointer items-center gap-1 rounded-lg border border-border bg-background px-2 text-[11px] hover:bg-muted"
              >
                <Plus className="size-3" /> 添加
              </button>
            </div>
            {(activePolicy.target_fields ?? []).length > 0 && (
              <div className="flex flex-wrap gap-1 pt-0.5">
                {(activePolicy.target_fields ?? []).map((f) => (
                  <span
                    key={f}
                    className="inline-flex items-center gap-1 rounded bg-muted px-1.5 py-0.5 font-mono text-[10px] text-foreground"
                  >
                    {f}
                    <button
                      type="button"
                      aria-label={`移除脱敏字段 ${f}`}
                      onClick={() => toggleField(f)}
                      className="cursor-pointer text-muted-foreground hover:text-destructive"
                    >
                      ×
                    </button>
                  </span>
                ))}
              </div>
            )}
          </div>

          {/* Custom Regex Patterns */}
          <div className="space-y-1.5">
            <div className="flex items-center justify-between">
              <span className="text-[10.5px] font-medium text-muted-foreground">自定义正则规则</span>
              <button
                type="button"
                onClick={addPattern}
                className="inline-flex cursor-pointer items-center gap-0.5 text-[10.5px] text-foreground/80 hover:text-foreground"
              >
                <Plus className="size-3" /> 添加正则
              </button>
            </div>
            {(activePolicy.custom_patterns ?? []).map((pat, idx) => (
              <div key={idx} className="grid grid-cols-[minmax(68px,0.7fr)_minmax(100px,1.3fr)_64px_24px] items-center gap-1">
                <input
                  type="text"
                  placeholder="名称"
                  value={pat.name}
                  onChange={(e) => updatePattern(idx, { name: e.target.value })}
                  className={`${fieldClass} h-7 py-0.5 text-[10.5px]`}
                />
                <input
                  type="text"
                  placeholder="正则表达式"
                  value={pat.pattern}
                  onChange={(e) => updatePattern(idx, { pattern: e.target.value })}
                  className={`${fieldClass} h-7 py-0.5 font-mono text-[10.5px]`}
                />
                <input
                  type="text"
                  placeholder="替换值"
                  value={pat.replacement ?? "***"}
                  onChange={(e) => updatePattern(idx, { replacement: e.target.value })}
                  className={`${fieldClass} h-7 py-0.5 font-mono text-[10.5px]`}
                />
                <button
                  type="button"
                  aria-label="删除正则规则"
                  onClick={() => removePattern(idx)}
                  className="inline-flex size-6 cursor-pointer items-center justify-center rounded text-muted-foreground hover:text-destructive"
                >
                  <Trash2 className="size-3" />
                </button>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
