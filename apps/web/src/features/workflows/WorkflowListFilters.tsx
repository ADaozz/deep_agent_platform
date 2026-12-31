import { ArrowUpDown, SlidersHorizontal } from "lucide-react";
import React, { useMemo, useState } from "react";

import { CollectionToolbar } from "@/components/ui/collection-list";
import { SelectMenu } from "@/components/ui/select-menu";
import type { ProjectItem, WorkflowListItem } from "@/lib/api";
import {
  defaultFacets, workflowChoices, workflowTabIds, workflowTabs, type WorkflowSelection, type WorkflowSort, type WorkflowTab,
} from "./workflowList";

export function WorkflowListFilters({
  workflows, projects, counts, value, hasFilters, onChange,
}: {
  workflows: WorkflowListItem[];
  projects: ProjectItem[];
  counts: Record<WorkflowTab, number>;
  value: WorkflowSelection;
  hasFilters: boolean;
  onChange: (changes: Partial<WorkflowSelection>) => void;
}) {
  const { tab, facets, query, sort, scope } = value;
  const choices = useMemo(() => workflowChoices(workflows), [workflows]);
  const filters = [
    { key: "application", label: "调用应用", options: choices.application },
    { key: "environment", label: "调用环境", options: choices.environment },
    { key: "version", label: "调用版本", options: [
      { value: "current", label: "当前发布版" },
      { value: "other", label: "非当前发布版" },
      ...choices.version,
    ] },
    { key: "schedule", label: "定时状态", options: [
      { value: "active", label: "定时开启" },
      { value: "paused", label: "定时暂停" },
      { value: "none", label: "未设定时" },
    ] },
  ] as const;
  const count = filters.filter(({ key }) => facets[key]).length;
  const [open, setOpen] = useState(count > 0);

  return (
    <>
      <CollectionToolbar
        searchValue={query}
        onSearchChange={query => onChange({ query })}
        searchPlaceholder="搜索名称、描述或调用应用"
        searchAriaLabel="搜索工作流"
        filters={
          <>
            <div className="w-28 shrink-0 sm:w-32" data-testid="workflows-scope-filter">
              <SelectMenu
                variant="pill"
                ariaLabel="按作用域或项目筛选工作流"
                value={scope}
                onChange={scope => onChange({ scope })}
                options={[
                  { value: "all", label: "全部范围" },
                  { value: "tenant", label: "组织工作流" },
                  { value: "personal", label: "个人工作流" },
                  ...projects.map(p => ({ value: `project:${p.project_id}`, label: `项目 · ${p.name}` })),
                ]}
                className="w-full"
              />
            </div>
            <SelectMenu
              variant="pill"
              ariaLabel="发布状态"
              value={facets.publication}
              onChange={publication => onChange({ facets: { ...facets, publication } })}
              options={[
                { value: "", label: "全部发布状态" },
                { value: "draft", label: "草稿" },
                { value: "published", label: "已发布" },
                { value: "changed", label: "有未发布更改" },
              ]}
            />
            <button
              type="button"
              aria-label="组合筛选"
              aria-expanded={open}
              onClick={() => setOpen(!open)}
              className="inline-flex h-9 cursor-pointer items-center gap-1.5 rounded-full border border-border/80 px-3 text-xs font-medium hover:bg-muted/70 aria-expanded:bg-muted"
            >
              <SlidersHorizontal className="size-3.5" />
              组合筛选{count > 0 && ` · ${count}`}
            </button>
            <div className="w-32 shrink-0 sm:ml-auto" data-testid="workflows-sort-select">
              <SelectMenu
                variant="pill"
                ariaLabel="排序工作流"
                value={sort}
                onChange={value => onChange({ sort: value as WorkflowSort })}
                options={[
                  { value: "updated_desc", label: "最近更新", icon: <ArrowUpDown className="size-3.5" /> },
                  { value: "latest_run_at", label: "最近执行", icon: <ArrowUpDown className="size-3.5" /> },
                  { value: "name_asc", label: "名称 A–Z", icon: <ArrowUpDown className="size-3.5" /> },
                ]}
                className="w-full"
              />
            </div>
          </>
        }
      />
      {open && (
        <div className="mt-2 grid grid-cols-2 gap-2 sm:grid-cols-4">
          {filters.map(({ key, label, options }) => (
            <SelectMenu
              key={key}
              ariaLabel={label}
              value={facets[key]}
              placeholder={`${label}不可用`}
              onChange={value => onChange({ facets: { ...facets, [key]: value } })}
              options={[{ value: "", label: `全部${label}` }, ...options]}
            />
          ))}
        </div>
      )}
      <div className="mt-2 flex flex-wrap items-center justify-between gap-1 text-xs">
        <div className="flex flex-wrap gap-1" role="tablist" aria-label="工作流筛选">
          {workflowTabIds.map(key => (
            <button
              type="button"
              role="tab"
              aria-selected={tab === key}
              key={key}
              onClick={() => onChange({ tab: key })}
              className="cursor-pointer rounded-full px-2.5 py-1.5 font-medium text-muted-foreground transition-colors hover:bg-foreground/5 aria-selected:bg-foreground/10 aria-selected:text-foreground"
            >
              {workflowTabs[key]}
              {key !== "all" && <span className="ml-1 tabular-nums opacity-75">{counts[key]}</span>}
            </button>
          ))}
        </div>
        {hasFilters && (
          <button
            type="button"
            className="cursor-pointer px-2 py-1.5 text-muted-foreground hover:text-foreground"
            onClick={() => onChange({ tab: "all", query: "", scope: "all", facets: defaultFacets })}
          >
            重置筛选
          </button>
        )}
      </div>
    </>
  );
}
