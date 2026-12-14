"use client";

import { Boxes, Brain, Cpu, KeyRound, Plug, RotateCcw, Settings, Shield, SlidersHorizontal, Sparkles } from "lucide-react";
import React, { useState } from "react";

import type { ModalComponentProps } from "@/components/modal/ModalHost";
import { ConnectorsPanel } from "@/features/capabilities/ConnectorsPanel";
import { CredentialsPanel } from "@/features/capabilities/CredentialsPanel";
import { ModelsPanel } from "@/features/capabilities/ModelsPanel";
import { SkillsPanel } from "@/features/capabilities/SkillsPanel";
import { MemoryManager } from "@/features/memory/MemoryModal";
import type { AuthSession } from "@/lib/api";
import {
  DEFAULT_USER_SETTINGS,
  type UserSettings,
  loadUserSettings,
  resetUserSettings,
  saveUserSettings,
} from "@/lib/settings";
import { useOptionalTheme } from "@/lib/theme";
import { cn } from "@/lib/utils";

export type SettingsTab = "defaults" | "memory" | "extensions" | "advanced";
export type ExtensionsSubTab = "skills" | "connectors";
export type AdvancedSubTab = "models" | "credentials";

const TABS: Array<{ id: SettingsTab; label: string; icon: React.ComponentType<{ className?: string }> }> = [
  { id: "defaults", label: "通用", icon: SlidersHorizontal },
  { id: "memory", label: "记忆", icon: Brain },
  { id: "extensions", label: "扩展能力", icon: Sparkles },
  { id: "advanced", label: "高级与管理", icon: Shield },
];

export function SettingsModal({
  session,
  initialTab = "defaults",
  initialExtensionsTab = "skills",
  initialAdvancedTab = "models",
  onSettingsChange,
  onOpenScopeManagement,
  dismiss,
}: {
  session: AuthSession | null;
  initialTab?: SettingsTab;
  initialExtensionsTab?: ExtensionsSubTab;
  initialAdvancedTab?: AdvancedSubTab;
  onSettingsChange?: (settings: UserSettings) => void;
  onOpenScopeManagement?: () => void;
} & ModalComponentProps<void>) {
  const [tab, setTab] = useState<SettingsTab>(initialTab);
  const [extTab, setExtTab] = useState<ExtensionsSubTab>(initialExtensionsTab);
  const [advTab, setAdvTab] = useState<AdvancedSubTab>(initialAdvancedTab);
  const [settings, setSettings] = useState<UserSettings>(() => loadUserSettings());
  const themeCtx = useOptionalTheme();

  const updateSettings = (patch: Partial<UserSettings>) => {
    const next = saveUserSettings(patch);
    setSettings(next);
    onSettingsChange?.(next);
  };

  const handleReset = () => {
    const next = resetUserSettings();
    setSettings(next);
    onSettingsChange?.(next);
  };

  const isDefault =
    settings.defaultGlobalMemory === DEFAULT_USER_SETTINGS.defaultGlobalMemory &&
    settings.defaultPermissionMode === DEFAULT_USER_SETTINGS.defaultPermissionMode;

  return (
    <div
      className="flex h-[min(74dvh,600px)] min-w-0 w-full flex-col gap-4"
      data-testid="settings-modal"
    >
      <div className="flex shrink-0 items-center justify-between gap-2 pr-8">
        <div className="flex items-center gap-2">
          <Settings className="size-4 text-muted-foreground" />
          <h2 className="text-base font-semibold">设置</h2>
        </div>
        {onOpenScopeManagement && (
          <button
            type="button"
            onClick={() => {
              dismiss();
              onOpenScopeManagement();
            }}
            className="inline-flex items-center gap-1.5 rounded-lg border border-border px-2.5 py-1 text-xs font-medium text-foreground transition-colors hover:bg-muted"
          >
            <Shield className="size-3.5 text-muted-foreground" />
            <span>组织与项目权限</span>
          </button>
        )}
      </div>

      <div
        role="tablist"
        aria-label="设置分组"
        className="grid shrink-0 grid-cols-2 gap-1 rounded-xl bg-black/[0.06] p-1 text-xs font-medium dark:bg-muted sm:grid-cols-4"
      >
        {TABS.map(({ id, label, icon: Icon }) => (
          <button
            key={id}
            type="button"
            role="tab"
            aria-selected={tab === id}
            onClick={() => setTab(id)}
            className={cn(
              "inline-flex items-center justify-center gap-1.5 rounded-lg px-2.5 py-1.5 whitespace-nowrap transition-colors",
              tab === id
                ? "bg-background text-foreground shadow-xs"
                : "text-muted-foreground hover:text-foreground",
            )}
          >
            <Icon className="size-3.5 shrink-0" />
            <span>{label}</span>
          </button>
        ))}
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto pr-1">
      {tab === "defaults" && (
        <div role="tabpanel" className="space-y-3">
          <div className="flex items-center justify-between gap-4 rounded-xl border border-border/80 px-3.5 py-3">
            <div className="min-w-0">
              <div className="text-sm font-medium text-foreground">新对话默认开启长期记忆</div>
              <div className="text-xs text-muted-foreground">跨会话记忆与归档召回的默认状态</div>
            </div>
            <button
              type="button"
              role="switch"
              aria-label="新对话默认开启长期记忆"
              aria-checked={settings.defaultGlobalMemory}
              onClick={() => updateSettings({ defaultGlobalMemory: !settings.defaultGlobalMemory })}
              className={cn(
                "relative inline-flex h-6 w-11 shrink-0 items-center rounded-full transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50",
                settings.defaultGlobalMemory ? "bg-foreground" : "bg-muted-foreground/30",
              )}
            >
              <span
                className={cn(
                  "inline-block size-4 rounded-full bg-background shadow-xs transition-transform",
                  settings.defaultGlobalMemory ? "translate-x-6" : "translate-x-1",
                )}
              />
            </button>
          </div>

          <div className="flex items-center justify-between gap-4 rounded-xl border border-border/80 px-3.5 py-3">
            <div className="min-w-0">
              <div className="text-sm font-medium text-foreground">新对话默认执行审批</div>
              <div className="text-xs text-muted-foreground">敏感操作执行前的默认策略</div>
            </div>
            <div className="flex shrink-0 items-center rounded-lg bg-muted p-0.5 text-xs">
              <button
                type="button"
                aria-pressed={settings.defaultPermissionMode === "ask"}
                onClick={() => updateSettings({ defaultPermissionMode: "ask" })}
                className={cn(
                  "rounded-md px-2.5 py-1 font-medium transition-colors",
                  settings.defaultPermissionMode === "ask"
                    ? "bg-background text-foreground shadow-xs"
                    : "text-muted-foreground hover:text-foreground",
                )}
              >
                询问
              </button>
              <button
                type="button"
                aria-pressed={settings.defaultPermissionMode === "allow"}
                onClick={() => updateSettings({ defaultPermissionMode: "allow" })}
                className={cn(
                  "rounded-md px-2.5 py-1 font-medium transition-colors",
                  settings.defaultPermissionMode === "allow"
                    ? "bg-background text-foreground shadow-xs"
                    : "text-muted-foreground hover:text-foreground",
                )}
              >
                允许
              </button>
            </div>
          </div>

          {themeCtx && (
            <div className="flex items-center justify-between gap-4 rounded-xl border border-border/80 px-3.5 py-3">
              <div className="min-w-0">
                <div className="text-sm font-medium text-foreground">外观主题</div>
              </div>
              <div className="flex shrink-0 items-center rounded-lg bg-muted p-0.5 text-xs">
                <button
                  type="button"
                  aria-pressed={themeCtx.theme === "light"}
                  onClick={() => themeCtx.setTheme("light")}
                  className={cn(
                    "rounded-md px-2.5 py-1 font-medium transition-colors",
                    themeCtx.theme === "light"
                      ? "bg-background text-foreground shadow-xs"
                      : "text-muted-foreground hover:text-foreground",
                  )}
                >
                  浅色
                </button>
                <button
                  type="button"
                  aria-pressed={themeCtx.theme === "dark"}
                  onClick={() => themeCtx.setTheme("dark")}
                  className={cn(
                    "rounded-md px-2.5 py-1 font-medium transition-colors",
                    themeCtx.theme === "dark"
                      ? "bg-background text-foreground shadow-xs"
                      : "text-muted-foreground hover:text-foreground",
                  )}
                >
                  深色
                </button>
              </div>
            </div>
          )}

          <div className="flex justify-end pt-1">
            <button
              type="button"
              disabled={isDefault}
              onClick={handleReset}
              className="inline-flex items-center gap-1.5 rounded-lg border border-border px-3 py-1.5 text-xs text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:opacity-40"
            >
              <RotateCcw className="size-3.5" />
              恢复默认设置
            </button>
          </div>
        </div>
      )}

      {tab === "memory" && (
        <div role="tabpanel">
          {session ? (
            <MemoryManager session={session} />
          ) : (
            <div className="py-6 text-center text-xs text-muted-foreground">请先登录</div>
          )}
        </div>
      )}

      {tab === "extensions" && (
        <div role="tabpanel" className="space-y-3">
          <div className="inline-flex rounded-lg bg-black/[0.06] p-0.5 text-xs dark:bg-muted">
            <button
              type="button"
              aria-pressed={extTab === "skills"}
              onClick={() => setExtTab("skills")}
              className={cn(
                "inline-flex items-center gap-1.5 rounded-md px-3 py-1 font-medium transition-colors",
                extTab === "skills" ? "bg-background text-foreground shadow-xs" : "text-muted-foreground hover:text-foreground",
              )}
            >
              <Boxes className="size-3.5" />
              技能
            </button>
            <button
              type="button"
              aria-pressed={extTab === "connectors"}
              onClick={() => setExtTab("connectors")}
              className={cn(
                "inline-flex items-center gap-1.5 rounded-md px-3 py-1 font-medium transition-colors",
                extTab === "connectors" ? "bg-background text-foreground shadow-xs" : "text-muted-foreground hover:text-foreground",
              )}
            >
              <Plug className="size-3.5" />
              连接的服务
            </button>
          </div>
          {extTab === "skills" ? <SkillsPanel session={session} /> : <ConnectorsPanel session={session} />}
        </div>
      )}

      {tab === "advanced" && (
        <div role="tabpanel" className="space-y-3">
          <div className="inline-flex rounded-lg bg-black/[0.06] p-0.5 text-xs dark:bg-muted">
            <button
              type="button"
              aria-pressed={advTab === "models"}
              onClick={() => setAdvTab("models")}
              className={cn(
                "inline-flex items-center gap-1.5 rounded-md px-3 py-1 font-medium transition-colors",
                advTab === "models" ? "bg-background text-foreground shadow-xs" : "text-muted-foreground hover:text-foreground",
              )}
            >
              <Cpu className="size-3.5" />
              模型服务
            </button>
            <button
              type="button"
              aria-pressed={advTab === "credentials"}
              onClick={() => setAdvTab("credentials")}
              className={cn(
                "inline-flex items-center gap-1.5 rounded-md px-3 py-1 font-medium transition-colors",
                advTab === "credentials" ? "bg-background text-foreground shadow-xs" : "text-muted-foreground hover:text-foreground",
              )}
            >
              <KeyRound className="size-3.5" />
              凭证保险库
            </button>
          </div>
          {advTab === "models" ? <ModelsPanel session={session} /> : <CredentialsPanel session={session} />}
        </div>
      )}
      </div>
    </div>
  );
}
