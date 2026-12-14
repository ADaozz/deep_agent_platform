"use client";

import { useEffect, useState } from "react";

export type AvatarColorId = "indigo" | "sky" | "emerald" | "amber" | "rose" | "violet" | "slate";

export interface AvatarColorOption {
  id: AvatarColorId;
  label: string;
  bgClass: string;
  swatchHex: string;
}

export const AVATAR_COLOR_OPTIONS: readonly AvatarColorOption[] = [
  { id: "indigo", label: "靛蓝", bgClass: "bg-[#6366F1] text-white", swatchHex: "#6366F1" },
  { id: "sky", label: "天蓝", bgClass: "bg-[#0ea5e9] text-white", swatchHex: "#0ea5e9" },
  { id: "emerald", label: "翠绿", bgClass: "bg-[#10b981] text-white", swatchHex: "#10b981" },
  { id: "amber", label: "琥珀", bgClass: "bg-[#f59e0b] text-white", swatchHex: "#f59e0b" },
  { id: "rose", label: "玫瑰", bgClass: "bg-[#f43f5e] text-white", swatchHex: "#f43f5e" },
  { id: "violet", label: "紫罗兰", bgClass: "bg-[#8b5cf6] text-white", swatchHex: "#8b5cf6" },
  { id: "slate", label: "石墨", bgClass: "bg-[#475569] text-white", swatchHex: "#475569" },
];

export interface UserProfilePrefs {
  avatarColor: AvatarColorId;
  avatarImage?: string;
  bio: string;
}

export const DEFAULT_USER_PROFILE: UserProfilePrefs = {
  avatarColor: "indigo",
  bio: "",
};

const STORAGE_PREFIX = "dap:user-profile:v1:";
const listeners = new Set<() => void>();

function storageKey(principalId?: string | null): string {
  return `${STORAGE_PREFIX}${principalId || "default"}`;
}

function isValidAvatarColor(val: unknown): val is AvatarColorId {
  return typeof val === "string" && AVATAR_COLOR_OPTIONS.some((o) => o.id === val);
}

function normalizeProfile(raw: unknown): UserProfilePrefs {
  if (!raw || typeof raw !== "object") return { ...DEFAULT_USER_PROFILE };
  const record = raw as Record<string, unknown>;
  return {
    avatarColor: isValidAvatarColor(record.avatarColor) ? record.avatarColor : DEFAULT_USER_PROFILE.avatarColor,
    avatarImage:
      typeof record.avatarImage === "string" && record.avatarImage.startsWith("data:image/")
        ? record.avatarImage
        : undefined,
    bio: typeof record.bio === "string" ? record.bio.slice(0, 200) : "",
  };
}

export function loadUserProfile(principalId?: string | null): UserProfilePrefs {
  if (typeof window === "undefined") return { ...DEFAULT_USER_PROFILE };
  try {
    const raw = window.localStorage.getItem(storageKey(principalId));
    if (!raw) return { ...DEFAULT_USER_PROFILE };
    return normalizeProfile(JSON.parse(raw));
  } catch {
    return { ...DEFAULT_USER_PROFILE };
  }
}

export function saveUserProfile(
  principalId: string | null | undefined,
  patch: Partial<UserProfilePrefs>,
): UserProfilePrefs {
  const merged = normalizeProfile({ ...loadUserProfile(principalId), ...patch });
  if (typeof window !== "undefined") {
    try {
      window.localStorage.setItem(storageKey(principalId), JSON.stringify(merged));
    } catch {
      // Storage may be unavailable in restricted environments.
    }
  }
  for (const listener of listeners) listener();
  return merged;
}

export function useUserProfile(principalId?: string | null): UserProfilePrefs {
  const [profile, setProfile] = useState<UserProfilePrefs>(() => loadUserProfile(principalId));

  useEffect(() => {
    setProfile(loadUserProfile(principalId));
    const onChange = () => setProfile(loadUserProfile(principalId));
    listeners.add(onChange);
    return () => {
      listeners.delete(onChange);
    };
  }, [principalId]);

  return profile;
}

export function getAvatarColorOption(colorId?: AvatarColorId): AvatarColorOption {
  return AVATAR_COLOR_OPTIONS.find((o) => o.id === colorId) ?? AVATAR_COLOR_OPTIONS[0];
}

/**
 * Unified initials helper used across the entire app (sidebar, group header, messages, drawers, profile).
 * - Multi-word Latin names: first letter of first two words ("Workspace User" -> "WU")
 * - Single-word or CJK names: first two characters ("Alice" -> "AL", "张三" -> "张三")
 */
export function getUserInitials(name: string): string {
  const cleaned = (name || "").trim();
  if (!cleaned) return "U";
  const parts = cleaned.split(/\s+/).filter(Boolean);
  if (parts.length >= 2) {
    return `${parts[0][0] ?? ""}${parts[1][0] ?? ""}`.toUpperCase();
  }
  return cleaned.slice(0, 2).toUpperCase();
}

export function getTimeGreeting(date: Date = new Date()): string {
  const hour = date.getHours();
  if (hour < 6) return "夜深了";
  if (hour < 11) return "上午好";
  if (hour < 14) return "中午好";
  if (hour < 18) return "下午好";
  return "晚上好";
}
