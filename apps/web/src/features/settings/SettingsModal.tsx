"use client";

import { Boxes, Brain, Cpu, KeyRound, Plug, RotateCcw, Settings, SlidersHorizontal } from "lucide-react";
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

export type SettingsTab = "defaults" | "memory" | "models" | "credentials" | "skills" | "connectors";

const TABS: Array<{ id: SettingsTab; label: string; icon: React.ComponentType<{ className?: string }> }> = [
  { id: "defaults", label: "默认设置", icon: SlidersHorizontal },
  { id: "memory", label: "长期记忆", icon: Brain },
  { id: "models", label: "模型服务", icon: Cpu },
  { id: "credentials", label: "凭证管理", icon: KeyRound },
  { id: "skills", label: "技能中心", icon: Boxes },
  { id: "connectors", label: "连接器", icon: Plug },
];

export function SettingsModal({
  session,
  initialTab = "defaults",
  onSettingsChange,
}: {
  session: AuthSession | null;
  initialTab?: SettingsTab;
  onSettingsChange?: (settings: UserSettings) => void;
} & ModalComponentProps<void>) {
  const [tab, setTab] = useState<SettingsTab>(initialTab);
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
    <div className="space-y-4" data-testid="settings-modal">
      <div className="flex items-center gap-2 pr-8">
        <Settings className="size-4 text-muted-foreground" />
        <h2 className="text-base font-semibold">设置与能力中心</h2>
      </div>

      <div
        role="tablist"
        aria-label="设置分组"
        className="grid grid-cols-3 gap-1 rounded-xl bg-muted p-1 text-xs font-medium sm:grid-cols-6"
      >
        {TABS.map(({ id, label, icon: Icon }) => (
          <button
            key={id}
            type="button"
            role="tab"
            aria-selected={tab === id}
            onClick={() => setTab(id)}
            className={cn(
              "inline-flex items-center justify-center gap-1 rounded-lg px-2 py-1.5 whitespace-nowrap transition-colors",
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

      {tab === "models" && (
        <div role="tabpanel">
          <ModelsPanel session={session} />
        </div>
      )}

      {tab === "credentials" && (
        <div role="tabpanel">
          <CredentialsPanel session={session} />
        </div>
      )}

      {tab === "skills" && (
        <div role="tabpanel">
          <SkillsPanel session={session} />
        </div>
      )}

      {tab === "connectors" && (
        <div role="tabpanel">
          <ConnectorsPanel session={session} />
        </div>
      )}
    </div>
  );
}
