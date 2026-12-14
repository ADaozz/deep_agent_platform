"use client";

import { Check, KeyRound, Loader2, Trash2, Upload, UserRound } from "lucide-react";
import React, { useState } from "react";

import type { ModalComponentProps } from "@/components/modal/ModalHost";
import { UserAvatar } from "@/components/ui/user-avatar";
import { CredentialsPanel } from "@/features/capabilities/CredentialsPanel";
import { type AuthSession, updateProfile } from "@/lib/api";
import {
  AVATAR_COLOR_OPTIONS,
  type AvatarColorId,
  loadUserProfile,
  saveUserProfile,
} from "@/lib/profile";
import { cn } from "@/lib/utils";

export type ProfileTab = "profile" | "credentials";

const TABS: Array<{ id: ProfileTab; label: string; icon: React.ComponentType<{ className?: string }> }> = [
  { id: "profile", label: "个人资料", icon: UserRound },
  { id: "credentials", label: "个人持久化凭证", icon: KeyRound },
];

function resizeImageToDataUrl(file: File, maxSize = 128): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error("读取图片失败"));
    reader.onload = () => {
      const src = typeof reader.result === "string" ? reader.result : "";
      if (!src) {
        reject(new Error("无效图片"));
        return;
      }
      const img = new Image();
      img.onerror = () => resolve(src);
      img.onload = () => {
        const scale = Math.min(1, maxSize / Math.max(img.width, img.height));
        const w = Math.max(1, Math.round(img.width * scale));
        const h = Math.max(1, Math.round(img.height * scale));
        const canvas = document.createElement("canvas");
        canvas.width = w;
        canvas.height = h;
        const ctx = canvas.getContext("2d");
        if (!ctx) {
          resolve(src);
          return;
        }
        ctx.drawImage(img, 0, 0, w, h);
        resolve(canvas.toDataURL("image/jpeg", 0.85));
      };
      img.src = src;
    };
    reader.readAsDataURL(file);
  });
}

export function ProfileModal({
  session,
  initialTab = "profile",
  onDisplayNameUpdated,
}: {
  session: AuthSession | null;
  initialTab?: ProfileTab;
  onDisplayNameUpdated?: (displayName: string) => void;
} & ModalComponentProps<void>) {
  const [tab, setTab] = useState<ProfileTab>(initialTab);
  const initialPrefs = loadUserProfile(session?.principalId);

  const [displayName, setDisplayName] = useState(session?.displayName ?? "");
  const [bio, setBio] = useState(initialPrefs.bio);
  const [avatarColor, setAvatarColor] = useState<AvatarColorId>(initialPrefs.avatarColor);
  const [avatarImage, setAvatarImage] = useState<string | undefined>(initialPrefs.avatarImage);
  const [saving, setSaving] = useState(false);
  const [feedback, setFeedback] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const handleSelectAvatarFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    if (!file.type.startsWith("image/")) {
      setError("请选择图片文件");
      return;
    }
    setError(null);
    try {
      const dataUrl = await resizeImageToDataUrl(file);
      setAvatarImage(dataUrl);
    } catch {
      setError("头像读取失败，请重试");
    }
  };

  const handleSaveProfile = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!session) return;
    const cleanedName = displayName.trim();
    if (!cleanedName) {
      setError("显示名称不能为空");
      return;
    }
    setSaving(true);
    setError(null);
    setFeedback(null);
    try {
      saveUserProfile(session.principalId, {
        avatarColor,
        avatarImage,
        bio: bio.trim(),
      });
      if (cleanedName !== session.displayName) {
        await updateProfile(session, { display_name: cleanedName });
        onDisplayNameUpdated?.(cleanedName);
      }
      setFeedback("个人资料已保存并全局生效");
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存失败，请重试");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="min-w-0 w-full space-y-4" data-testid="profile-modal">
      <div className="flex items-center gap-2 pr-8">
        <UserRound className="size-4 text-muted-foreground" />
        <h2 className="text-base font-semibold">个人信息管理</h2>
      </div>

      <div
        role="tablist"
        aria-label="个人信息分组"
        className="grid grid-cols-2 gap-1 rounded-xl bg-black/[0.06] p-1 text-xs font-medium dark:bg-muted"
      >
        {TABS.map(({ id, label, icon: Icon }) => (
          <button
            key={id}
            type="button"
            role="tab"
            aria-selected={tab === id}
            onClick={() => setTab(id)}
            className={cn(
              "inline-flex cursor-pointer items-center justify-center gap-1.5 rounded-lg px-2.5 py-1.5 whitespace-nowrap transition-colors",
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

      {tab === "profile" && (
        <form onSubmit={(e) => void handleSaveProfile(e)} className="space-y-4">
          {/* Avatar preview & customization */}
          <div className="flex flex-col gap-4 rounded-xl border border-border/80 bg-muted/20 p-4 sm:flex-row sm:items-center">
            <UserAvatar
              name={displayName || session?.displayName || "U"}
              principalId={session?.principalId}
              isCurrentUser
              colorOverride={avatarColor}
              imageOverride={avatarImage ?? null}
              size="xl"
              className="ring-2 ring-border"
            />
            <div className="min-w-0 flex-1 space-y-2.5">
              <div className="flex flex-wrap items-center gap-2">
                <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs font-medium text-foreground transition-colors hover:bg-muted">
                  <Upload className="size-3.5" />
                  <span>上传头像</span>
                  <input
                    type="file"
                    accept="image/*"
                    className="hidden"
                    onChange={(e) => void handleSelectAvatarFile(e)}
                  />
                </label>
                {avatarImage && (
                  <button
                    type="button"
                    onClick={() => setAvatarImage(undefined)}
                    className="inline-flex cursor-pointer items-center gap-1 rounded-lg border border-border px-2.5 py-1.5 text-xs text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
                  >
                    <Trash2 className="size-3.5" />
                    恢复字母头像
                  </button>
                )}
              </div>
              <div className="flex flex-wrap items-center gap-1.5" role="radiogroup" aria-label="头像配色">
                {AVATAR_COLOR_OPTIONS.map((opt) => {
                  const selected = avatarColor === opt.id && !avatarImage;
                  return (
                    <button
                      key={opt.id}
                      type="button"
                      role="radio"
                      aria-checked={selected}
                      aria-label={`头像颜色 ${opt.label}`}
                      title={opt.label}
                      onClick={() => {
                        setAvatarColor(opt.id);
                        setAvatarImage(undefined);
                      }}
                      style={{ backgroundColor: opt.swatchHex }}
                      className={cn(
                        "flex size-6 cursor-pointer items-center justify-center rounded-full transition-transform hover:scale-110",
                        selected && "ring-2 ring-foreground ring-offset-2 ring-offset-background",
                      )}
                    >
                      {selected && <Check className="size-3 text-white" strokeWidth={2.5} />}
                    </button>
                  );
                })}
              </div>
            </div>
          </div>

          {/* Profile fields */}
          <div className="space-y-3">
            <div>
              <label htmlFor="profile-display-name" className="mb-1 block text-xs font-medium text-foreground">
                显示名称
              </label>
              <input
                id="profile-display-name"
                type="text"
                required
                maxLength={80}
                value={displayName}
                onChange={(e) => setDisplayName(e.target.value)}
                placeholder="输入你的名称（将同步显示在首页问候与群聊中）"
                className="w-full rounded-xl border border-border bg-background px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-ring/40"
              />
            </div>

            <div>
              <label htmlFor="profile-bio" className="mb-1 block text-xs font-medium text-foreground">
                个人简介 / 角色说明
              </label>
              <textarea
                id="profile-bio"
                rows={2}
                maxLength={200}
                value={bio}
                onChange={(e) => setBio(e.target.value)}
                placeholder="例如：后端架构师 · 关注分布式系统与自动化测试"
                className="w-full resize-none rounded-xl border border-border bg-background px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-ring/40"
              />
            </div>

            <div className="grid grid-cols-1 gap-2 rounded-xl border border-border/70 bg-muted/20 px-3 py-2.5 text-xs sm:grid-cols-2">
              <div className="min-w-0">
                <div className="text-[11px] text-muted-foreground">登录邮箱</div>
                <div className="mt-0.5 truncate font-medium text-foreground">{session?.email || "—"}</div>
              </div>
              <div className="min-w-0">
                <div className="text-[11px] text-muted-foreground">用户标识</div>
                <div className="mt-0.5 truncate font-mono text-[11px] text-foreground/85">
                  {session?.principalId || "—"}
                </div>
              </div>
            </div>
          </div>

          {error && (
            <div role="alert" className="rounded-lg border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">
              {error}
            </div>
          )}
          {feedback && (
            <div className="rounded-lg border border-border bg-muted/60 px-3 py-2 text-xs text-foreground">
              {feedback}
            </div>
          )}

          <div className="flex justify-end">
            <button
              type="submit"
              disabled={saving || !displayName.trim()}
              className="inline-flex cursor-pointer items-center gap-1.5 rounded-xl bg-foreground px-4 py-2 text-xs font-medium text-background transition-opacity hover:opacity-90 disabled:opacity-40"
            >
              {saving && <Loader2 className="size-3.5 animate-spin" />}
              保存资料
            </button>
          </div>
        </form>
      )}

      {tab === "credentials" && (
        <div className="space-y-2">
          <p className="text-xs text-muted-foreground">
            管理属于你个人的持久化密钥与访问令牌（如第三方 API Key、OAuth Token），加密存储于 OpenBao。
          </p>
          <CredentialsPanel session={session} scopeFilter="personal" />
        </div>
      )}
    </div>
  );
}
