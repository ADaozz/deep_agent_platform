"use client";

import {
  ChevronDown,
  ChevronRight,
  HelpCircle,
  Lock,
  Pencil,
  Plus,
  Settings2,
  Trash2,
  X,
} from "lucide-react";
import React, { useState } from "react";
import { SelectMenu } from "@/components/ui/select-menu";
import type { WorkflowDSL, WorkflowEnvVarSpec, WorkflowStateFieldSpec } from "@/lib/api";
import { SYSTEM_WORKFLOW_VARIABLES } from "./workflowBindings";

const ENV_VAR_TYPES: Array<{ value: WorkflowEnvVarSpec["value_type"]; label: string; hint?: string }> = [
  { value: "string", label: "String" },
  { value: "number", label: "Number" },
  { value: "secret", label: "Secret", hint: "Secret 类型值在界面和日志中自动脱敏隐藏" },
  { value: "llm", label: "LLM" },
];

function SysVarIcon() {
  return (
    <span
      aria-hidden="true"
      className="inline-flex size-4 shrink-0 items-center justify-center rounded border border-amber-500/45 bg-amber-500/10 font-mono text-[10px] font-semibold leading-none text-amber-500"
    >
      x
    </span>
  );
}

export function SystemVariablesPanel({
  dsl,
  readOnly,
  onCommitDsl,
  onClose,
}: {
  dsl: WorkflowDSL;
  readOnly: boolean;
  onCommitDsl: (next: WorkflowDSL) => void;
  onClose: () => void;
}) {
  const [stateOpen, setStateOpen] = useState(
    () => Object.keys(dsl.state_schema ?? {}).length > 0,
  );
  const [newStateKey, setNewStateKey] = useState("");
  const [newStateType, setNewStateType] = useState<NonNullable<WorkflowStateFieldSpec["type"]>>("string");
  const [newStateReducer, setNewStateReducer] = useState<NonNullable<WorkflowStateFieldSpec["reducer"]>>("replace");
  const [newStateDesc, setNewStateDesc] = useState("");

  const stateEntries = Object.entries(dsl.state_schema ?? {});

  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-hidden" data-testid="workflow-state-panel">
      {/* Header matching reference screenshot */}
      <div className="flex shrink-0 items-start justify-between gap-2 px-4 pt-4 pb-2">
        <div>
          <h2 className="text-[15px] font-semibold text-foreground">系统变量</h2>
          <p className="mt-1.5 text-xs leading-relaxed text-muted-foreground">
            系统变量是全局变量，在类型匹配时无需连线即可被任意节点引用，例如终端用户 ID 和工作流 ID。
          </p>
        </div>
        <button
          type="button"
          aria-label="关闭详情"
          onClick={onClose}
          className="inline-flex size-7 shrink-0 cursor-pointer items-center justify-center rounded-lg text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
        >
          <X className="size-4" />
        </button>
      </div>

      {/* Scrollable Body */}
      <div className="min-h-0 flex-1 overflow-y-auto px-4 pt-2 pb-4">
        <div className="space-y-2.5">
          {SYSTEM_WORKFLOW_VARIABLES.map((v) => (
            <div
              key={v.path}
              data-testid={`sys-var-${v.key}`}
              className="rounded-xl border border-border/75 bg-muted/20 px-3.5 py-2.5 transition-colors hover:border-border dark:bg-white/[0.025]"
            >
              <div className="flex items-center gap-1.5 text-xs">
                <SysVarIcon />
                <span className="font-mono">
                  <span className="text-muted-foreground">sys.</span>
                  <span className="font-semibold text-foreground">{v.key}</span>
                </span>
                <span className="ml-1 text-[11px] text-muted-foreground">{v.typeLabel}</span>
              </div>
              <div className="mt-1.5 text-[11.5px] text-muted-foreground">{v.description}</div>
            </div>
          ))}
        </div>

        {/* Collapsible Shared State Section (state.*) */}
        <div className="mt-5 border-t border-border/60 pt-3">
          <button
            type="button"
            data-testid="workflow-shared-state-toggle"
            onClick={() => setStateOpen((v) => !v)}
            className="flex w-full cursor-pointer items-center justify-between gap-2 py-1 text-left text-xs font-medium text-muted-foreground transition-colors hover:text-foreground"
          >
            <span className="inline-flex items-center gap-1.5">
              {stateOpen ? <ChevronDown className="size-3.5" /> : <ChevronRight className="size-3.5" />}
              <span>共享状态变量</span>
              <span className="font-mono text-[10.5px] text-muted-foreground/80">
                ({stateEntries.length})
              </span>
            </span>
          </button>

          {stateOpen && (
            <div className="mt-2.5 space-y-2.5 text-xs">
              {stateEntries.length === 0 ? (
                <div className="rounded-xl border border-dashed border-border/80 px-3 py-3 text-center text-[11px] text-muted-foreground">
                  暂无共享状态字段，节点可通过 <code className="font-mono">{"{{state.字段名}}"}</code> 读写
                </div>
              ) : (
                stateEntries.map(([key, fspec]) => (
                  <div
                    key={key}
                    className="flex items-center justify-between gap-2 rounded-xl border border-border/75 bg-muted/20 px-3 py-2"
                  >
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-1.5">
                        <span className="font-mono font-medium text-foreground">state.{key}</span>
                        <span className="rounded bg-muted px-1 text-[10px] text-muted-foreground">
                          {fspec.type ?? "string"}
                        </span>
                        <span className="rounded bg-blue-500/10 px-1 text-[10px] text-blue-600 dark:text-blue-300">
                          {{ replace: "覆盖", append: "追加", merge: "合并" }[fspec.reducer ?? "replace"]}
                        </span>
                      </div>
                      {fspec.description && (
                        <div className="mt-0.5 truncate text-[11px] text-muted-foreground">
                          {fspec.description}
                        </div>
                      )}
                    </div>
                    {!readOnly && (
                      <button
                        type="button"
                        aria-label={`删除状态字段 ${key}`}
                        onClick={() => {
                          const rest = { ...(dsl.state_schema ?? {}) };
                          delete rest[key];
                          onCommitDsl({ ...dsl, state_schema: rest });
                        }}
                        className="cursor-pointer rounded p-1 text-muted-foreground hover:bg-muted hover:text-destructive"
                      >
                        <X className="size-3.5" />
                      </button>
                    )}
                  </div>
                ))
              )}

              {!readOnly && (
                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    const clean = newStateKey.trim().replace(/[^a-zA-Z0-9_-]/g, "_");
                    if (!clean) return;
                    const defaultVal =
                      newStateType === "list"
                        ? []
                        : newStateType === "json"
                          ? {}
                          : newStateType === "number"
                            ? 0
                            : newStateType === "boolean"
                              ? false
                              : "";
                    onCommitDsl({
                      ...dsl,
                      state_schema: {
                        ...(dsl.state_schema ?? {}),
                        [clean]: {
                          type: newStateType,
                          reducer: newStateReducer,
                          default: defaultVal,
                          description: newStateDesc.trim(),
                        },
                      },
                    });
                    setNewStateKey("");
                    setNewStateDesc("");
                  }}
                  className="space-y-2 rounded-xl border border-border/75 bg-muted/20 p-3"
                >
                  <div className="text-[11.5px] font-medium text-foreground">添加共享状态字段</div>
                  <input
                    type="text"
                    aria-label="状态字段名"
                    placeholder="字段名（如 draft / retry_notes）"
                    value={newStateKey}
                    onChange={(e) => setNewStateKey(e.target.value)}
                    className="w-full rounded-lg border border-border bg-background px-2.5 py-1.5 font-mono text-xs outline-none"
                  />
                  <div className="grid grid-cols-2 gap-2">
                    <SelectMenu
                      ariaLabel="状态字段类型"
                      value={newStateType}
                      onChange={(v) => setNewStateType(v as NonNullable<WorkflowStateFieldSpec["type"]>)}
                      options={[
                        { value: "string", label: "文本" },
                        { value: "number", label: "数字" },
                        { value: "boolean", label: "布尔" },
                        { value: "list", label: "列表" },
                        { value: "json", label: "JSON 对象" },
                      ]}
                      className="h-7 w-full text-xs"
                    />
                    <SelectMenu
                      ariaLabel="状态写入方式"
                      value={newStateReducer}
                      onChange={(v) =>
                        setNewStateReducer(v as NonNullable<WorkflowStateFieldSpec["reducer"]>)
                      }
                      options={[
                        { value: "replace", label: "覆盖 (replace)" },
                        { value: "append", label: "追加 (append)" },
                        { value: "merge", label: "合并 (merge)" },
                      ]}
                      className="h-7 w-full text-xs"
                    />
                  </div>
                  <input
                    type="text"
                    aria-label="状态字段说明"
                    placeholder="用途说明（可选）"
                    value={newStateDesc}
                    onChange={(e) => setNewStateDesc(e.target.value)}
                    className="w-full rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs outline-none"
                  />
                  <button
                    type="submit"
                    disabled={!newStateKey.trim()}
                    className="h-8 w-full cursor-pointer rounded-lg bg-[#155EEF] text-xs font-medium text-white hover:bg-[#1455db] disabled:opacity-40"
                  >
                    添加状态字段
                  </button>
                </form>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

export function EnvVarEditorCard({
  initial,
  existingNames,
  onSave,
  onCancel,
}: {
  initial?: WorkflowEnvVarSpec | null;
  existingNames: string[];
  onSave: (item: WorkflowEnvVarSpec) => void;
  onCancel: () => void;
}) {
  const [valueType, setValueType] = useState<WorkflowEnvVarSpec["value_type"]>(
    initial?.value_type ?? "secret",
  );
  const [name, setName] = useState(initial?.name ?? "");
  const [rawValue, setRawValue] = useState(initial ? String(initial.value ?? "") : "");
  const [description, setDescription] = useState(initial?.description ?? "");
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const cleanName = name.trim();
    if (!cleanName || !/^[a-zA-Z_][a-zA-Z0-9_-]{0,63}$/.test(cleanName)) {
      setError("变量名需以字母或下划线开头，支持字母、数字、下划线或短横线");
      return;
    }
    if (cleanName !== initial?.name && existingNames.includes(cleanName)) {
      setError(`环境变量「${cleanName}」已存在`);
      return;
    }
    let parsedValue: string | number = rawValue;
    if (valueType === "number") {
      if (rawValue.trim() === "" || !Number.isFinite(Number(rawValue))) {
        setError("Number 类型必须输入有效数字");
        return;
      }
      parsedValue = Number(rawValue);
    }
    onSave({
      id: initial?.id ?? `env_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 5)}`,
      name: cleanName,
      value_type: valueType,
      value: parsedValue,
      description: description.trim(),
    });
  };

  return (
    <form
      onSubmit={handleSubmit}
      data-testid="workflow-env-var-editor-card"
      className="flex w-[360px] max-w-[calc(100vw-24rem)] flex-col overflow-hidden rounded-2xl border border-border/85 bg-background/98 shadow-2xl dark:border-white/[0.1] dark:bg-[#1e1f23]"
    >
      <div className="flex items-center justify-between px-4 pt-4 pb-3">
        <h3 className="text-[15px] font-semibold text-foreground">
          {initial ? "编辑环境变量" : "添加环境变量"}
        </h3>
        <button
          type="button"
          aria-label="关闭添加环境变量"
          onClick={onCancel}
          className="inline-flex size-7 cursor-pointer items-center justify-center rounded-lg text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
        >
          <X className="size-4" />
        </button>
      </div>

      <div className="space-y-4 px-4 pb-4 text-xs">
        {/* Type selector pills: String | Number | Secret ? | LLM */}
        <div className="space-y-1.5">
          <div className="font-semibold text-foreground">类型</div>
          <div className="grid grid-cols-4 gap-2">
            {ENV_VAR_TYPES.map((opt) => {
              const active = valueType === opt.value;
              return (
                <button
                  key={opt.value}
                  type="button"
                  data-testid={`env-var-type-${opt.value}`}
                  onClick={() => {
                    setValueType(opt.value);
                    setError(null);
                  }}
                  title={opt.hint}
                  className={`inline-flex h-9 cursor-pointer items-center justify-center gap-1 rounded-xl border text-xs font-medium transition-colors ${
                    active
                      ? "border-[#155EEF] bg-[#155EEF]/10 text-foreground dark:bg-[#155EEF]/18 dark:text-white"
                      : "border-border/80 bg-muted/25 text-muted-foreground hover:bg-muted/50 hover:text-foreground dark:border-white/[0.1] dark:bg-white/[0.03]"
                  }`}
                >
                  <span>{opt.label}</span>
                  {opt.hint && <HelpCircle className="size-3 opacity-65" />}
                </button>
              );
            })}
          </div>
        </div>

        {/* Name */}
        <label className="block space-y-1.5">
          <span className="font-semibold text-foreground">名称</span>
          <input
            type="text"
            autoFocus
            aria-label="环境变量名"
            placeholder="变量名"
            value={name}
            onChange={(e) => {
              setName(e.target.value);
              setError(null);
            }}
            className="h-9 w-full rounded-xl border border-border/80 bg-muted/30 px-3 text-xs text-foreground outline-none transition-colors placeholder:text-muted-foreground/60 focus:border-[#155EEF] dark:border-white/[0.08] dark:bg-white/[0.05]"
          />
        </label>

        {/* Value */}
        <label className="block space-y-1.5">
          <span className="font-semibold text-foreground">值</span>
          <textarea
            rows={4}
            aria-label="环境变量值"
            placeholder="变量值"
            value={rawValue}
            onChange={(e) => {
              setRawValue(e.target.value);
              setError(null);
            }}
            className="w-full resize-y rounded-xl border border-border/80 bg-muted/30 px-3 py-2 text-xs text-foreground outline-none transition-colors placeholder:text-muted-foreground/60 focus:border-[#155EEF] dark:border-white/[0.08] dark:bg-white/[0.05]"
          />
        </label>

        {/* Description */}
        <label className="block space-y-1.5">
          <span className="font-semibold text-foreground">描述</span>
          <textarea
            rows={3}
            aria-label="环境变量描述"
            placeholder="变量的描述"
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            className="w-full resize-y rounded-xl border border-border/80 bg-muted/30 px-3 py-2 text-xs text-foreground outline-none transition-colors placeholder:text-muted-foreground/60 focus:border-[#155EEF] dark:border-white/[0.08] dark:bg-white/[0.05]"
          />
        </label>

        {error && (
          <p role="alert" className="text-[11px] text-destructive">
            {error}
          </p>
        )}

        {/* Footer buttons */}
        <div className="flex items-center justify-end gap-2 pt-1">
          <button
            type="button"
            onClick={onCancel}
            className="inline-flex h-8 cursor-pointer items-center justify-center rounded-lg border border-border/80 bg-muted/40 px-3.5 text-xs font-medium text-foreground transition-colors hover:bg-muted dark:border-white/[0.1] dark:bg-white/[0.06]"
          >
            取消
          </button>
          <button
            type="submit"
            data-testid="env-var-save-btn"
            className="inline-flex h-8 cursor-pointer items-center justify-center rounded-lg bg-[#155EEF] px-4 text-xs font-medium text-white transition-colors hover:bg-[#1455db]"
          >
            保存
          </button>
        </div>
      </div>
    </form>
  );
}

export function EnvironmentVariablesPanel({
  dsl,
  readOnly,
  editingVar,
  onStartCreate,
  onStartEdit,
  onDelete,
  onOpenSettings,
  onClose,
}: {
  dsl: WorkflowDSL;
  readOnly: boolean;
  editingVar: WorkflowEnvVarSpec | "new" | null;
  onStartCreate: () => void;
  onStartEdit: (item: WorkflowEnvVarSpec) => void;
  onDelete: (id: string) => void;
  onOpenSettings?: () => void;
  onClose: () => void;
}) {
  const vars = dsl.env_vars ?? [];

  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-hidden" data-testid="workflow-env-vars-panel">
      {/* Header matching reference screenshot */}
      <div className="flex shrink-0 items-start justify-between gap-2 px-4 pt-4 pb-2">
        <div>
          <h2 className="text-[15px] font-semibold text-foreground">环境变量</h2>
          <p className="mt-1.5 text-xs leading-relaxed text-muted-foreground">
            环境变量是一种存储敏感信息的方法，如 API 密钥、数据库密码等。它们被存储在工作流中，而不是代码中，以便在不同环境中共享。
          </p>
        </div>
        <button
          type="button"
          aria-label="关闭详情"
          onClick={onClose}
          className="inline-flex size-7 shrink-0 cursor-pointer items-center justify-center rounded-lg text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
        >
          <X className="size-4" />
        </button>
      </div>

      {/* Primary Add CTA */}
      {!readOnly && (
        <div className="shrink-0 px-4 pt-2 pb-3">
          <button
            type="button"
            data-testid="add-env-var-btn"
            onClick={onStartCreate}
            className="inline-flex h-9 cursor-pointer items-center gap-1.5 rounded-xl bg-[#155EEF] px-4 text-xs font-medium text-white shadow-2xs transition-colors hover:bg-[#1455db]"
          >
            <Plus className="size-4" />
            <span>添加环境变量</span>
          </button>
        </div>
      )}

      {/* List of Env Vars */}
      <div className="min-h-0 flex-1 overflow-y-auto px-4 pb-4">
        {vars.length === 0 ? (
          <div className="rounded-xl border border-dashed border-border/75 bg-muted/15 px-3.5 py-6 text-center text-[11.5px] text-muted-foreground">
            暂未添加环境变量
          </div>
        ) : (
          <div className="space-y-2">
            {vars.map((item) => {
              const isEditingThis =
                editingVar !== null && editingVar !== "new" && editingVar.id === item.id;
              return (
                <div
                  key={item.id}
                  data-testid={`env-var-item-${item.name}`}
                  className={`group rounded-xl border px-3.5 py-2.5 transition-colors ${
                    isEditingThis
                      ? "border-[#155EEF]/60 bg-[#155EEF]/[0.06]"
                      : "border-border/75 bg-muted/20 hover:border-border dark:bg-white/[0.025]"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex min-w-0 items-center gap-1.5 text-xs">
                      <span className="inline-flex shrink-0 items-center rounded border border-emerald-500/35 bg-emerald-500/10 px-1 py-0.25 font-mono text-[9.5px] font-semibold text-emerald-600 dark:text-emerald-400">
                        ENV
                      </span>
                      <span className="truncate font-mono font-semibold text-foreground">
                        {item.name}
                      </span>
                      <span className="shrink-0 text-[10.5px] capitalize text-muted-foreground">
                        {item.value_type === "llm" ? "LLM" : item.value_type}
                      </span>
                    </div>
                    {!readOnly && (
                      <div className="flex shrink-0 items-center gap-0.5 opacity-80 transition-opacity group-hover:opacity-100">
                        <button
                          type="button"
                          aria-label={`编辑环境变量 ${item.name}`}
                          onClick={() => onStartEdit(item)}
                          className="inline-flex size-6 cursor-pointer items-center justify-center rounded-md text-muted-foreground hover:bg-muted hover:text-foreground"
                        >
                          <Pencil className="size-3" />
                        </button>
                        <button
                          type="button"
                          aria-label={`删除环境变量 ${item.name}`}
                          onClick={() => onDelete(item.id)}
                          className="inline-flex size-6 cursor-pointer items-center justify-center rounded-md text-muted-foreground hover:bg-destructive/10 hover:text-destructive"
                        >
                          <Trash2 className="size-3" />
                        </button>
                      </div>
                    )}
                  </div>
                  <div className="mt-1.5 flex items-center gap-1.5 font-mono text-[11px] text-muted-foreground">
                    {item.value_type === "secret" ? (
                      <>
                        <Lock className="size-3 shrink-0 opacity-75" />
                        <span>••••••••••••</span>
                      </>
                    ) : (
                      <span className="truncate">{String(item.value ?? "") || "(空)"}</span>
                    )}
                  </div>
                  {item.description && (
                    <div className="mt-1 truncate text-[11px] text-muted-foreground/85">
                      {item.description}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* Subtle footer shortcut to 环境连接器与定时设置 */}
      {onOpenSettings && (
        <div className="shrink-0 border-t border-border/60 px-4 py-2.5">
          <button
            type="button"
            onClick={onOpenSettings}
            className="flex w-full cursor-pointer items-center justify-between rounded-lg px-2 py-1.5 text-xs text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
          >
            <span className="inline-flex items-center gap-1.5">
              <Settings2 className="size-3.5" />
              <span>环境连接器与定时调度设置</span>
            </span>
            <ChevronRight className="size-3.5 opacity-60" />
          </button>
        </div>
      )}
    </div>
  );
}
