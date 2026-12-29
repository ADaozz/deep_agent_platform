"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Plug, Search } from "lucide-react";
import React, { useMemo, useState } from "react";

import { useModalHost } from "@/components/modal/ModalHost";
import { Switch } from "@/components/ui/switch";
import {
  ConnectorConnectModal,
  ConnectorDetailModal,
  deriveConnectorStatus,
} from "@/features/capabilities/ConnectorModals";
import { HttpCredentialWizardModal } from "@/features/capabilities/HttpCredentialWizardModal";
import {
  BrandIconTile,
  ExtensionFeedbackBanner,
  ExtensionGrid,
  ExtensionSectionHeader,
  ExtensionSkeletonGrid,
  ExtensionToolbar,
  SourceBadge,
  StatusDotLine,
  resolveConnectorBrandKey,
  scopeLabel,
} from "@/features/capabilities/ExtensionChrome";
import type { PanelScopeContext } from "@/features/capabilities/SkillsPanel";
import {
  type AuthSession,
  type ConnectorBundleItem,
  type ConnectorCatalogTemplateItem,
  type ConnectorDefinitionItem,
  connectorsApi,
} from "@/lib/api";
import { cn } from "@/lib/utils";

const CATEGORY_PREVIEW_LIMIT = 6;

const REPEATABLE_TEMPLATE_SLUGS = new Set([
  "custom_smtp",
  "custom_http_mcp",
  "custom_stdio_mcp",
  "custom_http_api",
  "custom_browser_session",
]);

function matchQuery(query: string, fields: Array<string | null | undefined>): boolean {
  if (!query) return true;
  const hay = fields.filter(Boolean).join(" ").toLowerCase();
  return hay.includes(query);
}

export function ConnectorsPanel({
  session,
  scopeContext,
  headerTabs,
}: {
  session: AuthSession | null;
  scopeContext?: PanelScopeContext;
  headerTabs?: React.ReactNode;
}) {
  const modal = useModalHost();
  const queryClient = useQueryClient();
  const [search, setSearch] = useState("");
  const [activeCategory, setActiveCategory] = useState<string>("all");
  const [expandedCats, setExpandedCats] = useState<Set<string>>(() => new Set());
  const [togglingId, setTogglingId] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<{ tone: "success" | "error" | "neutral"; message: string } | null>(null);

  const effectiveProjectId = scopeContext?.scopeType === "project" ? (scopeContext.projectId ?? null) : null;
  const canManage = scopeContext?.canManage ?? true;

  const {
    data: rawBundles = [],
    isLoading: bundlesLoading,
    error: bundlesError,
    refetch: refetchBundles,
  } = useQuery({
    queryKey: ["connectors", session?.tenantId],
    queryFn: () => connectorsApi(session!).listInstallations(),
    enabled: !!session,
  });

  const { data: catalog = [], isLoading: catalogLoading } = useQuery({
    queryKey: ["connectors-catalog", session?.tenantId],
    queryFn: () => connectorsApi(session!).catalog(),
    enabled: !!session,
    staleTime: 300_000,
  });

  const { data: definitions = [], refetch: refetchDefinitions } = useQuery({
    queryKey: ["connectors-definitions", session?.tenantId],
    queryFn: () => connectorsApi(session!).listDefinitions(),
    enabled: !!session,
  });

  const refreshAll = async () => {
    await Promise.all([
      refetchBundles(),
      refetchDefinitions(),
      queryClient.invalidateQueries({ queryKey: ["connectors", session?.tenantId] }),
    ]);
  };

  const bundles = useMemo(() => {
    const scoped = scopeContext
      ? rawBundles.filter((b) => {
          if (scopeContext.scopeType === "project") {
            return b.installation.scope === "project" && b.installation.project_id === effectiveProjectId;
          }
          return b.installation.scope === scopeContext.scopeType;
        })
      : rawBundles;

    return [...scoped].sort((a, b) => {
      const rank = (item: ConnectorBundleItem) => {
        const s = deriveConnectorStatus(item);
        if (s.tone === "connected") return 0;
        if (s.tone === "warning") return 1;
        if (s.tone === "error") return 2;
        return 3;
      };
      const diff = rank(a) - rank(b);
      if (diff !== 0) return diff;
      return a.definition.display_name.localeCompare(b.definition.display_name, "zh-CN");
    });
  }, [rawBundles, scopeContext, effectiveProjectId]);

  const query = search.trim().toLowerCase();

  const filteredBundles = useMemo(
    () =>
      bundles.filter((b) =>
        matchQuery(query, [
          b.definition.display_name,
          b.definition.slug,
          b.definition.description,
          b.definition.transport,
          b.my_connection?.account_label,
          ...b.installation.cached_tools.map((t) => t.remote_name),
        ]),
      ),
    [bundles, query],
  );

  // Real uninstalled definitions in the current tenant that are eligible for this scope.
  const uninstalledDefinitions = useMemo(() => {
    const installedDefIds = new Set(bundles.map((b) => b.installation.definition_id));
    return definitions.filter((def) => {
      if (installedDefIds.has(def.definition_id)) return false;
      if (scopeContext) {
        if (scopeContext.scopeType !== "personal" && def.scope === "personal") return false;
        if (scopeContext.scopeType === "project" && def.scope === "project" && def.project_id !== effectiveProjectId) {
          return false;
        }
      }
      return matchQuery(query, [def.display_name, def.slug, def.description, def.transport]);
    });
  }, [definitions, bundles, scopeContext, effectiveProjectId, query]);

  // Real protocol-backed catalog templates excluding single-instance slugs already installed.
  const availableTemplates = useMemo(() => {
    const installedSlugs = new Set(bundles.map((b) => b.definition.slug.toLowerCase()));
    return catalog.filter((tpl) => {
      if (!REPEATABLE_TEMPLATE_SLUGS.has(tpl.slug) && installedSlugs.has(tpl.slug.toLowerCase())) {
        return false;
      }
      if (scopeContext && scopeContext.scopeType !== "personal" && tpl.transport === "http_session") {
        return false;
      }
      return matchQuery(query, [tpl.display_name, tpl.slug, tpl.description, tpl.category_label, tpl.transport]);
    });
  }, [catalog, bundles, scopeContext, query]);

  const categories = useMemo(() => {
    const map = new Map<string, { id: string; label: string; templates: ConnectorCatalogTemplateItem[] }>();
    for (const tpl of availableTemplates) {
      const existing = map.get(tpl.category);
      if (existing) {
        existing.templates.push(tpl);
      } else {
        map.set(tpl.category, { id: tpl.category, label: tpl.category_label, templates: [tpl] });
      }
    }
    return Array.from(map.values());
  }, [availableTemplates]);

  const visibleCategories = useMemo(
    () =>
      activeCategory === "all" ? categories : categories.filter((c) => c.id === activeCategory),
    [categories, activeCategory],
  );

  const discoverCount = uninstalledDefinitions.length + availableTemplates.length;

  const openConnectCustom = async () => {
    if (!session) return;
    const res = await modal.open(ConnectorConnectModal, { session, scopeContext });
    if (res?.changed) {
      await refreshAll();
      setFeedback({ tone: res.tone, message: res.feedback });
    }
  };

  const openConnectTemplate = async (template: ConnectorCatalogTemplateItem) => {
    if (!session) return;
    if (template.transport === "http_session") {
      const res = await modal.open(HttpCredentialWizardModal, {
        session,
        mode: "create_browser" as const,
        scenarioName: template.display_name,
        defaultEndpointUrl: template.endpoint_url || undefined,
      });
      if (res?.changed) {
        await refreshAll();
        setFeedback({ tone: res.testedOk ? "success" : "neutral", message: res.message });
      }
      return;
    }
    const res = await modal.open(ConnectorConnectModal, { session, scopeContext, template });
    if (res?.changed) {
      await refreshAll();
      setFeedback({ tone: res.tone, message: res.feedback });
    }
  };

  const openInstallDefinition = async (existingDefinition: ConnectorDefinitionItem) => {
    if (!session) return;
    const res = await modal.open(ConnectorConnectModal, { session, scopeContext, existingDefinition });
    if (res?.changed) {
      await refreshAll();
      setFeedback({ tone: res.tone, message: res.feedback });
    }
  };

  const openDetail = async (bundle: ConnectorBundleItem) => {
    if (!session) return;
    await modal.open(ConnectorDetailModal, {
      session,
      bundle,
      canManage,
      onChanged: refreshAll,
    });
  };

  const handleToggle = async (bundle: ConnectorBundleItem, nextEnabled: boolean) => {
    if (!session) return;
    setTogglingId(bundle.installation.installation_id);
    setFeedback(null);
    try {
      await connectorsApi(session).updateInstallation(bundle.installation.installation_id, {
        enabled: nextEnabled,
      });
      await refreshAll();
    } catch (err) {
      setFeedback({ tone: "error", message: err instanceof Error ? err.message : "状态切换失败" });
    } finally {
      setTogglingId(null);
    }
  };

  if (!session) {
    return <div className="py-10 text-center text-xs text-muted-foreground">请先登录</div>;
  }

  return (
    <div className="@container min-w-0 space-y-5 pb-1" data-testid="connectors-panel">
      <ExtensionToolbar
        left={headerTabs}
        searchQuery={search}
        onSearchChange={setSearch}
        searchPlaceholder="搜索连接器"
        actionLabel={canManage ? "手动添加" : undefined}
        onAction={canManage ? () => void openConnectCustom() : undefined}
      />

      {feedback && (
        <ExtensionFeedbackBanner
          tone={feedback.tone}
          message={feedback.message}
          onDismiss={() => setFeedback(null)}
        />
      )}

      {bundlesError && (
        <ExtensionFeedbackBanner
          tone="error"
          message={bundlesError instanceof Error ? bundlesError.message : "无法加载连接器列表"}
          onRetry={() => void refetchBundles()}
        />
      )}

      {/* Section 1: Installed / Added Connectors */}
      <section className="space-y-2.5" aria-label="已添加的连接器">
        <ExtensionSectionHeader title="已添加" count={filteredBundles.length} />

        {bundlesLoading ? (
          <ExtensionSkeletonGrid count={3} />
        ) : filteredBundles.length === 0 ? (
          <div className="flex flex-col items-center justify-center gap-1.5 rounded-xl border border-dashed border-black/[0.12] bg-card/50 px-4 py-7 text-center dark:border-white/[0.12] dark:bg-white/[0.02]">
            {query ? (
              <>
                <Search className="size-4 text-muted-foreground/60" />
                <p className="text-xs text-muted-foreground">未找到匹配的已添加连接器</p>
              </>
            ) : (
              <>
                <Plug className="size-4 text-muted-foreground/60" />
                <p className="text-xs text-muted-foreground">
                  {canManage ? "尚未添加外部连接器，可从下方目录快速连接" : "当前作用域暂无可用连接器"}
                </p>
              </>
            )}
          </div>
        ) : (
          <ExtensionGrid>
            {filteredBundles.map((bundle) => {
              const { installation: inst, definition: defn } = bundle;
              const status = deriveConnectorStatus(bundle);
              const brandKey = resolveConnectorBrandKey(defn.slug, defn.display_name, defn.transport);
              const showScopeBadge = !scopeContext && inst.scope !== "personal";
              return (
                <div
                  key={inst.installation_id}
                  role="button"
                  tabIndex={0}
                  data-testid={`connector-card-${defn.slug}`}
                  onClick={() => void openDetail(bundle)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" || e.key === " ") {
                      e.preventDefault();
                      void openDetail(bundle);
                    }
                  }}
                  className={cn(
                    "group flex min-h-[84px] cursor-pointer items-center gap-3 rounded-xl border border-black/[0.07] bg-card p-3.5 text-left transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50 dark:border-white/[0.08] dark:bg-white/[0.04]",
                    "hover:border-black/[0.16] hover:bg-white dark:hover:border-white/[0.18] dark:hover:bg-white/[0.07]",
                    !inst.enabled && "bg-card/70 dark:bg-white/[0.025]",
                  )}
                >
                  <BrandIconTile
                    brandKey={brandKey}
                    label={defn.display_name}
                    dimmed={!inst.enabled}
                  />

                  <div className="min-w-0 flex-1 space-y-0.5">
                    <div className="flex min-w-0 items-center gap-1.5">
                      <span
                        className={cn(
                          "truncate text-[13.5px] font-semibold leading-snug",
                          inst.enabled ? "text-foreground" : "text-muted-foreground",
                        )}
                      >
                        {defn.display_name}
                      </span>
                      {showScopeBadge && <SourceBadge>{scopeLabel(inst.scope)}</SourceBadge>}
                    </div>
                    <StatusDotLine tone={status.tone} label={status.label} muted={!inst.enabled} />
                    <p className="line-clamp-1 text-[11.5px] leading-snug text-muted-foreground/85">
                      {defn.description || "外部扩展服务"}
                    </p>
                  </div>

                  <div
                    className="shrink-0 pl-1"
                    onClick={(e) => e.stopPropagation()}
                    onKeyDown={(e) => e.stopPropagation()}
                  >
                    {status.needsAuth && inst.enabled ? (
                      <button
                        type="button"
                        onClick={() => void openDetail(bundle)}
                        className="inline-flex h-7 items-center rounded-lg border border-amber-500/35 bg-amber-500/[0.08] px-2.5 text-[11.5px] font-medium text-amber-800 transition-colors hover:bg-amber-500/[0.14] dark:text-amber-300"
                      >
                        {bundle.my_connection ? "重连" : "授权"}
                      </button>
                    ) : canManage ? (
                      <Switch
                        aria-label={`${inst.enabled ? "停用" : "启用"} ${defn.display_name}`}
                        checked={inst.enabled}
                        disabled={togglingId === inst.installation_id}
                        onCheckedChange={(checked) => void handleToggle(bundle, checked)}
                      />
                    ) : null}
                  </div>
                </div>
              );
            })}
          </ExtensionGrid>
        )}
      </section>

      {/* Section 2: Discoverable Real Connectors & Uninstalled Definitions */}
      {canManage && (
        <section
          className="space-y-4 border-t border-black/[0.07] pt-5 dark:border-white/[0.08]"
          aria-label="可以添加的连接器"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <ExtensionSectionHeader title="可以添加" count={discoverCount} />

            {categories.length > 1 && (
              <div className="flex flex-wrap items-center gap-1" role="tablist" aria-label="连接器分类">
                <button
                  type="button"
                  role="tab"
                  aria-selected={activeCategory === "all"}
                  onClick={() => setActiveCategory("all")}
                  className={cn(
                    "h-6 rounded-md px-2 text-[11.5px] font-medium transition-colors",
                    activeCategory === "all"
                      ? "bg-foreground/[0.08] text-foreground"
                      : "text-muted-foreground hover:bg-foreground/[0.04] hover:text-foreground",
                  )}
                >
                  全部
                </button>
                {categories.map((cat) => (
                  <button
                    key={cat.id}
                    type="button"
                    role="tab"
                    aria-selected={activeCategory === cat.id}
                    onClick={() => setActiveCategory(cat.id)}
                    className={cn(
                      "h-6 rounded-md px-2 text-[11.5px] font-medium transition-colors",
                      activeCategory === cat.id
                        ? "bg-foreground/[0.08] text-foreground"
                        : "text-muted-foreground hover:bg-foreground/[0.04] hover:text-foreground",
                    )}
                  >
                    {cat.label}
                  </button>
                ))}
              </div>
            )}
          </div>

          {catalogLoading && discoverCount === 0 ? (
            <ExtensionSkeletonGrid count={3} />
          ) : discoverCount === 0 ? (
            <div className="rounded-xl border border-dashed border-black/[0.1] px-4 py-6 text-center text-xs text-muted-foreground dark:border-white/[0.1]">
              {query ? "未找到匹配的可添加连接器，可点击右上角「手动添加」自定义接入" : "当前目录内服务均已添加"}
            </div>
          ) : (
            <div className="space-y-5">
              {/* Uninstalled existing tenant definitions (if any) */}
              {uninstalledDefinitions.length > 0 && (
                <div className="space-y-2.5">
                  <ExtensionSectionHeader title="已定义待安装" count={uninstalledDefinitions.length} />
                  <ExtensionGrid>
                    {uninstalledDefinitions.map((def) => {
                      const brandKey = resolveConnectorBrandKey(def.slug, def.display_name, def.transport);
                      return (
                        <div
                          key={def.definition_id}
                          className="flex min-h-[84px] items-center gap-3 rounded-xl border border-black/[0.07] bg-card p-3.5 transition-colors hover:border-black/[0.14] dark:border-white/[0.08] dark:bg-white/[0.04] dark:hover:border-white/[0.16]"
                        >
                          <BrandIconTile brandKey={brandKey} label={def.display_name} />
                          <div className="min-w-0 flex-1 space-y-0.5">
                            <div className="flex min-w-0 items-center gap-1.5">
                              <span className="truncate text-[13.5px] font-semibold text-foreground">
                                {def.display_name}
                              </span>
                              <SourceBadge>{scopeLabel(def.scope)}</SourceBadge>
                            </div>
                            <p className="line-clamp-2 text-[11.5px] leading-[1.45] text-muted-foreground">
                              {def.description || "已注册的连接器定义，点击安装到当前作用域"}
                            </p>
                          </div>
                          <button
                            type="button"
                            onClick={() => void openInstallDefinition(def)}
                            className="h-7 shrink-0 rounded-lg border border-black/[0.12] bg-background px-2.5 text-xs font-medium text-foreground transition-colors hover:bg-muted dark:border-white/[0.14] dark:bg-white/[0.06] dark:hover:bg-white/[0.12]"
                          >
                            安装
                          </button>
                        </div>
                      );
                    })}
                  </ExtensionGrid>
                </div>
              )}

              {/* Grouped Real Protocol Templates */}
              {visibleCategories.map((cat) => {
                const isExpanded = expandedCats.has(cat.id);
                const list = isExpanded ? cat.templates : cat.templates.slice(0, CATEGORY_PREVIEW_LIMIT);
                const hasMore = cat.templates.length > CATEGORY_PREVIEW_LIMIT;
                return (
                  <div key={cat.id} className="space-y-2.5">
                    <ExtensionSectionHeader
                      title={cat.label}
                      count={activeCategory === "all" ? cat.templates.length : undefined}
                      actionLabel={hasMore ? (isExpanded ? "收起" : `全部 ${cat.templates.length}`) : undefined}
                      onAction={
                        hasMore
                          ? () =>
                              setExpandedCats((prev) => {
                                const next = new Set(prev);
                                if (next.has(cat.id)) next.delete(cat.id);
                                else next.add(cat.id);
                                return next;
                              })
                          : undefined
                      }
                    />
                    <ExtensionGrid>
                      {list.map((tpl) => (
                        <div
                          key={tpl.template_id}
                          data-testid={`connector-template-${tpl.slug}`}
                          className="flex min-h-[84px] items-center gap-3 rounded-xl border border-black/[0.07] bg-card p-3.5 transition-colors hover:border-black/[0.14] dark:border-white/[0.08] dark:bg-white/[0.04] dark:hover:border-white/[0.16]"
                        >
                          <BrandIconTile brandKey={tpl.brand_key} label={tpl.display_name} />
                          <div className="min-w-0 flex-1 space-y-0.5">
                            <div className="flex min-w-0 items-center gap-1.5">
                              <span className="truncate text-[13.5px] font-semibold text-foreground">
                                {tpl.display_name}
                              </span>
                              <SourceBadge>{tpl.source_badge}</SourceBadge>
                            </div>
                            <p className="line-clamp-2 text-[11.5px] leading-[1.45] text-muted-foreground">
                              {tpl.description}
                            </p>
                          </div>
                          <button
                            type="button"
                            onClick={() => void openConnectTemplate(tpl)}
                            className="h-7 shrink-0 rounded-lg border border-black/[0.12] bg-background px-2.5 text-xs font-medium text-foreground transition-colors hover:bg-muted dark:border-white/[0.14] dark:bg-white/[0.06] dark:hover:bg-white/[0.12]"
                          >
                            连接
                          </button>
                        </div>
                      ))}
                    </ExtensionGrid>
                  </div>
                );
              })}
            </div>
          )}
        </section>
      )}
    </div>
  );
}
