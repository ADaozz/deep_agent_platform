"use client";

import { Repeat, X } from "lucide-react";
import { useMemo, useState } from "react";
import { SelectMenu } from "@/components/ui/select-menu";
import { type WorkflowDSL, type WorkflowEdgeSpec, type WorkflowNodeSpec } from "@/lib/api";
import { fieldClass, Section, smallButton } from "./WorkflowFields";
import {
  connectSteps,
  nodeBranchPorts,
  nodeLabels,
  removeEdge,
  upstreamIds,
  type WorkflowVariable,
} from "./workflowGraph";

export function LoopBackEdgeEditor({
  dsl,
  spec,
  variables,
  onCommitDsl,
}: {
  dsl: WorkflowDSL;
  spec: WorkflowNodeSpec;
  variables: WorkflowVariable[];
  onCommitDsl: (next: WorkflowDSL) => void;
}) {
  const ancestors = useMemo(() => {
    const ids = upstreamIds(dsl, spec.id);
    return dsl.nodes.filter((n) => ids.has(n.id) && n.type !== "input");
  }, [dsl, spec.id]);

  const outgoingLoops = useMemo(
    () =>
      dsl.edges
        .map((edge, idx) => ({ edge, idx }))
        .filter(({ edge }) => edge.source === spec.id && edge.edge_kind === "loop_back"),
    [dsl.edges, spec.id],
  );

  const branchPorts = nodeBranchPorts(spec);
  const [targetId, setTargetId] = useState("");
  const [branchId, setBranchId] = useState(() => (branchPorts.length > 0 ? (spec.type === "human_review" ? "rejected" : branchPorts[0].id) : ""));
  const [maxIterations, setMaxIterations] = useState(3);
  const [stagnationKey, setStagnationKey] = useState("");
  const [loopCondition, setLoopCondition] = useState("");

  if (ancestors.length === 0 && outgoingLoops.length === 0) return null;

  const updateEdgeAt = (idx: number, patch: Partial<WorkflowEdgeSpec>) => {
    onCommitDsl({
      ...dsl,
      edges: dsl.edges.map((e, i) => (i === idx ? { ...e, ...patch } : e)),
    });
  };

  return (
    <Section title={`循环回退${outgoingLoops.length ? ` (${outgoingLoops.length})` : ""}`}>
      {outgoingLoops.map(({ edge, idx }) => {
        const tgt = dsl.nodes.find((n) => n.id === edge.target);
        return (
          <div
            key={idx}
            data-testid={`wf-loop-edge-config-${idx}`}
            className="space-y-2 rounded-xl border border-violet-500/30 bg-violet-500/[0.06] p-2.5 text-[11px]"
          >
            <div className="flex items-center justify-between gap-2">
              <span className="flex items-center gap-1.5 font-medium text-foreground">
                <Repeat className="size-3.5 text-violet-600 dark:text-violet-400" />
                回退至「{tgt?.title || edge.target}」
                {edge.condition_label ? `（${edge.condition_label}）` : ""}
              </span>
              <button
                type="button"
                aria-label="删除循环回退边"
                onClick={() => onCommitDsl(removeEdge(dsl, idx))}
                className="rounded p-1 text-muted-foreground hover:bg-muted hover:text-destructive"
              >
                <X className="size-3" />
              </button>
            </div>
            {branchPorts.length > 0 && (
              <div className="space-y-1">
                <span className="text-[10px] text-muted-foreground">触发分支</span>
                <SelectMenu
                  ariaLabel="循环触发分支"
                  value={edge.condition_label ?? branchPorts[0]?.id ?? "true"}
                  onChange={(val) => updateEdgeAt(idx, { condition_label: val || null })}
                  options={branchPorts.map((p) => ({ value: p.id, label: p.label }))}
                  className="h-7 w-full text-[11px]"
                />
              </div>
            )}
            <div className="space-y-1">
              <div className="flex items-center justify-between gap-2">
                <span className="text-[10px] text-muted-foreground">循环条件（满足时继续回退，留空则无条件回退）</span>
                {variables.length > 0 && (
                  <SelectMenu
                    ariaLabel="插入循环条件变量"
                    value=""
                    placeholder="+ 插入变量"
                    onChange={(path) => {
                      if (!path) return;
                      const prev = (edge.loop_condition ?? "").trim();
                      updateEdgeAt(idx, { loop_condition: prev ? `${prev} and ${path}` : `${path} == False` });
                    }}
                    options={variables.map((v) => ({ value: v.path, label: `${v.group} / ${v.label}` }))}
                    className="h-6 w-28 text-[10px]"
                  />
                )}
              </div>
              <input
                type="text"
                aria-label="循环条件表达式"
                placeholder="例如：nodes.validate.valid == False 或 state.score < 80"
                value={edge.loop_condition ?? ""}
                onChange={(e) => updateEdgeAt(idx, { loop_condition: e.target.value.trim() ? e.target.value : null })}
                className={`${fieldClass} h-7 py-1 font-mono text-[10.5px]`}
              />
            </div>
            <div className="grid grid-cols-2 gap-2">
              <label className="space-y-1">
                <span className="text-[10px] text-muted-foreground">最大循环次数</span>
                <input
                  type="number"
                  min={1}
                  max={20}
                  value={edge.max_iterations ?? 3}
                  onChange={(e) =>
                    updateEdgeAt(idx, { max_iterations: Math.max(1, Math.min(20, Number(e.target.value) || 1)) })
                  }
                  className={`${fieldClass} h-7 py-1 text-[11px]`}
                />
              </label>
              <label className="space-y-1">
                <span className="text-[10px] text-muted-foreground">停滞熔断指纹路径</span>
                <input
                  type="text"
                  placeholder="如 nodes.val.error_signature"
                  value={edge.stagnation_key ?? ""}
                  onChange={(e) => updateEdgeAt(idx, { stagnation_key: e.target.value.trim() || null })}
                  className={`${fieldClass} h-7 py-1 font-mono text-[10px]`}
                />
              </label>
            </div>
          </div>
        );
      })}

      {ancestors.length > 0 && (
        <div className="space-y-2 rounded-xl border border-dashed border-border/80 bg-muted/20 p-2.5">
          <div className="space-y-1">
            <span className="text-[10px] text-muted-foreground">回退目标（上游节点）</span>
            <SelectMenu
              ariaLabel="循环回退目标节点"
              value={targetId}
              placeholder="选择上游祖先节点…"
              onChange={setTargetId}
              options={ancestors.map((n) => ({ value: n.id, label: `${n.title || n.id} (${nodeLabels[n.type]})` }))}
              className="h-7 w-full text-[11px]"
            />
          </div>
          {branchPorts.length > 0 && (
            <div className="space-y-1">
              <span className="text-[10px] text-muted-foreground">触发分支</span>
              <SelectMenu
                ariaLabel="循环触发分支"
                value={branchId}
                onChange={setBranchId}
                options={branchPorts.map((p) => ({ value: p.id, label: p.label }))}
                className="h-7 w-full text-[11px]"
              />
            </div>
          )}
          <div className="space-y-1">
            <span className="text-[10px] text-muted-foreground">循环条件（可选）</span>
            <input
              type="text"
              aria-label="新增循环条件"
              placeholder="例如：nodes.validate.valid == False"
              value={loopCondition}
              onChange={(e) => setLoopCondition(e.target.value)}
              className={`${fieldClass} h-7 py-1 font-mono text-[10.5px]`}
            />
          </div>
          <div className="grid grid-cols-2 gap-1.5">
            <label className="space-y-1">
              <span className="text-[10px] text-muted-foreground">最多循环</span>
              <input
                type="number"
                min={1}
                max={20}
                value={maxIterations}
                onChange={(e) => setMaxIterations(Math.max(1, Math.min(20, Number(e.target.value) || 3)))}
                className={`${fieldClass} h-7 py-1 text-[11px]`}
              />
            </label>
            <div className="space-y-1">
              <span className="text-[10px] text-muted-foreground">停滞熔断变量（可选）</span>
              <SelectMenu
                ariaLabel="停滞熔断变量"
                value={stagnationKey}
                placeholder="不启用"
                onChange={setStagnationKey}
                options={[
                  { value: "", label: "不启用" },
                  ...variables.map((v) => ({ value: v.path, label: `${v.group} / ${v.label}` })),
                ]}
                className="h-7 w-full text-[11px]"
              />
            </div>
          </div>
          <button
            type="button"
            disabled={!targetId}
            onClick={() => {
              const next = connectSteps(
                dsl,
                spec.id,
                targetId,
                branchPorts.length > 0 ? branchId || branchPorts[0].id : undefined,
                {
                edge_kind: "loop_back",
                max_iterations: maxIterations,
                stagnation_key: stagnationKey || null,
                loop_condition: loopCondition.trim() || null,
              });
              if (next !== dsl) {
                onCommitDsl(next);
                setTargetId("");
                setStagnationKey("");
                setLoopCondition("");
              }
            }}
            className={`${smallButton} w-full border border-violet-500/35 bg-background text-violet-700 hover:bg-violet-500/10 disabled:opacity-40 dark:text-violet-300`}
          >
            <Repeat className="size-3.5" /> 添加循环回退边
          </button>
        </div>
      )}
    </Section>
  );
}
