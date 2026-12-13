"use client";

export interface UserSettings {
  defaultGlobalMemory: boolean;
  defaultPermissionMode: "ask" | "allow";
}

export const DEFAULT_USER_SETTINGS: UserSettings = {
  defaultGlobalMemory: true,
  defaultPermissionMode: "ask",
};

const STORAGE_KEY = "dap:user-settings:v1";

function normalizeSettings(raw: unknown): UserSettings {
  if (!raw || typeof raw !== "object") return { ...DEFAULT_USER_SETTINGS };
  const record = raw as Record<string, unknown>;
  return {
    defaultGlobalMemory:
      typeof record.defaultGlobalMemory === "boolean"
        ? record.defaultGlobalMemory
        : DEFAULT_USER_SETTINGS.defaultGlobalMemory,
    defaultPermissionMode:
      record.defaultPermissionMode === "allow" || record.defaultPermissionMode === "ask"
        ? record.defaultPermissionMode
        : DEFAULT_USER_SETTINGS.defaultPermissionMode,
  };
}

export function loadUserSettings(): UserSettings {
  if (typeof window === "undefined") return { ...DEFAULT_USER_SETTINGS };
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return { ...DEFAULT_USER_SETTINGS };
    return normalizeSettings(JSON.parse(raw));
  } catch {
    return { ...DEFAULT_USER_SETTINGS };
  }
}

export function saveUserSettings(next: Partial<UserSettings>): UserSettings {
  const merged = normalizeSettings({ ...loadUserSettings(), ...next });
  if (typeof window !== "undefined") {
    try {
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify(merged));
    } catch {
      // Storage may be unavailable in restricted contexts; in-memory state still updates.
    }
  }
  return merged;
}

export function resetUserSettings(): UserSettings {
  return saveUserSettings(DEFAULT_USER_SETTINGS);
}
