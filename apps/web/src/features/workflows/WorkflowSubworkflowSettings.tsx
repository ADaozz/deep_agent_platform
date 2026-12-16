"use client";

import { useQuery } from "@tanstack/react-query";
import { ExternalLink, Workflow } from "lucide-react";
import { useMemo } from "react";
import { SelectMenu } from "@/components/ui/select-menu";
import { type AuthSession, type WorkflowNodeSpec, workflowsApi } from "@/lib/api";
import { MappingFields, Section, TemplateField } from "./WorkflowFields";
import type { WorkflowVariable } from "./workflowGraph";

const VISIBILITY_BADGE: Record<string, string> = {
  personal: "个人",
  project: "项目",
  tenant: "组织",
};

export function SubworkflowSettingsSection({
  session,
  currentWorkflowId,
  spec,
  scopedVariables,
  error,
  onUpdateNode,
}: {
  session: AuthSession;
  currentWorkflowId: string;
  spec: WorkflowNodeSpec;
  scopedVariables: WorkflowVariable[];
  error?: string;
  onUpdateNode: (patch: Partial<WorkflowNodeSpec>) => void;
}) {
  const { data: allWorkflows = [] } = useQuery({
    queryKey: ["workflows-subworkflow-picker", session.tenantId, session.principalId],
    queryFn: () => workflowsApi(session).list(false),
    staleTime: 30_000,
    retry: false,
  });

  const selectable = useMemo(
    () => allWorkflows.filter((w) => !w.archived && w.workflow_id !== currentWorkflowId),
    [allWorkflows, currentWorkflowId],
  );

  const selectedWorkflow = useMemo(
    () => selectable.find((w) => w.workflow_id === spec.subworkflow_id) ?? null,
    [selectable, spec.subworkflow_id],
  );

  const declaredInputs = useMemo(
    () => Object.entries(selectedWorkflow?.draft_dsl?.inputs ?? {}),
    [selectedWorkflow],
  );

  return (
    <div className="space-y-4" data-testid="workflow-subworkflow-settings">
      <Section title="目标工作流" required error={error}>
        <SelectMenu
          ariaLabel="选择引用的子工作流"
          value={spec.subworkflow_id ?? ""}
          placeholder={selectable.length ? "选择已有工作流…" : "暂无可引用的其他工作流"}
          onChange={(wfId) => {
            const matched = selectable.find((w) => w.workflow_id === wfId);
            const nextMapping: Record<string, string> = { ...(spec.input_mapping ?? {}) };
            for (const key of Object.keys(matched?.draft_dsl?.inputs ?? {})) {
              if (!(key in nextMapping)) nextMapping[key] = "";
            }
            onUpdateNode({
              subworkflow_id: wfId || null,
              subworkflow_name: matched?.name ?? "",
              subworkflow_version_id: null,
              input_mapping: nextMapping,
            });
          }}
          options={[
            ...selectable.map((w) => ({
              value: w.workflow_id,
              label: `[${VISIBILITY_BADGE[w.visibility] ?? w.visibility}] ${w.name}${
                w.published_version_id ? ` (v${w.latest_version_num})` : " (草稿)"
              }`,
            })),
            ...(spec.subworkflow_id && !selectable.some((w) => w.workflow_id === spec.subworkflow_id)
              ? [{ value: spec.subworkflow_id, label: spec.subworkflow_name || spec.subworkflow_id }]
              : []),
          ]}
          className="h-8 w-full text-xs"
        />

        {selectedWorkflow && (
          <div className="flex items-center justify-between gap-2 rounded-xl border border-border/75 bg-muted/25 px-2.5 py-2 text-[11px]">
            <div className="min-w-0 flex-1">
              <div className="flex items-center gap-1.5 font-medium text-foreground">
                <Workflow className="size-3.5 shrink-0 text-rose-500" />
                <span className="truncate">{selectedWorkflow.name}</span>
              </div>
              <div className="mt-0.5 text-[10px] text-muted-foreground">
                {selectedWorkflow.node_count ?? selectedWorkflow.draft_dsl?.nodes?.length ?? 0} 个节点 ·{" "}
                {selectedWorkflow.published_version_id ? `已发布 v${selectedWorkflow.latest_version_num}` : "草稿"}
              </div>
            </div>
            <a
              href={`/workflows/${encodeURIComponent(selectedWorkflow.workflow_id)}`}
              target="_blank"
              rel="noreferrer"
              className="inline-flex shrink-0 items-center gap-1 rounded-lg border border-border bg-background px-2 py-1 text-[10.5px] text-foreground hover:bg-muted"
            >
              <ExternalLink className="size-3" /> 打开
            </a>
          </div>
        )}
      </Section>

      {declaredInputs.length > 0 ? (
        <Section title="子工作流输入参数映射">
          <div className="space-y-2.5">
            {declaredInputs.map(([key, fspec]) => (
              <TemplateField
                key={key}
                label={`${key}${fspec.description ? ` · ${fspec.description}` : ""}`}
                required={Boolean(fspec.required)}
                rows={1}
                value={String((spec.input_mapping ?? {})[key] ?? "")}
                onChange={(val) =>
                  onUpdateNode({
                    input_mapping: { ...(spec.input_mapping ?? {}), [key]: val },
                  })
                }
                variables={scopedVariables}
                placeholder={`传入 {{inputs.${key}}} 或上游节点变量`}
              />
            ))}
          </div>
        </Section>
      ) : (
        <MappingFields
          title="子工作流输入参数映射"
          values={spec.input_mapping ?? {}}
          variables={scopedVariables}
          stringsOnly
          onChange={(nextMapping) =>
            onUpdateNode({
              input_mapping: Object.fromEntries(
                Object.entries(nextMapping).map(([k, v]) => [k, String(v ?? "")]),
              ),
            })
          }
        />
      )}
    </div>
  );
}
