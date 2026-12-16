"use client";

import React from "react";

import {
  type AvatarColorId,
  getAvatarColorOption,
  getUserInitials,
  useUserProfile,
} from "@/lib/profile";
import { cn } from "@/lib/utils";

const SIZE_CLASSES = {
  "2xs": "size-4 text-[8px] leading-none",
  xs: "size-6 text-[10px]",
  sm: "size-7 text-[11px]",
  md: "size-8 text-xs",
  lg: "size-11 text-sm",
  xl: "size-16 text-xl",
} as const;

export interface UserAvatarProps {
  name: string;
  principalId?: string | null;
  /** When true (or when principalId matches currentUserPrincipalId), renders the synced personal profile avatar. */
  isCurrentUser?: boolean;
  currentUserPrincipalId?: string | null;
  /** Optional explicit overrides (e.g. live preview inside ProfileModal). */
  colorOverride?: AvatarColorId;
  imageOverride?: string | null;
  size?: keyof typeof SIZE_CLASSES;
  title?: string;
  className?: string;
}

export function UserAvatar({
  name,
  principalId,
  isCurrentUser,
  currentUserPrincipalId,
  colorOverride,
  imageOverride,
  size = "md",
  title,
  className,
}: UserAvatarProps) {
  const selfMatch =
    Boolean(isCurrentUser) ||
    Boolean(principalId && currentUserPrincipalId && principalId === currentUserPrincipalId);

  const profile = useUserProfile(selfMatch ? (principalId ?? currentUserPrincipalId) : undefined);
  const initials = getUserInitials(name);

  const resolvedImage =
    imageOverride !== undefined ? imageOverride || undefined : selfMatch ? profile.avatarImage : undefined;

  const colorClass = selfMatch || colorOverride
    ? getAvatarColorOption(colorOverride ?? profile.avatarColor).bgClass
    : "bg-neutral-300/85 text-neutral-800 dark:bg-neutral-700 dark:text-neutral-100";

  return (
    <span
      title={title ?? name}
      data-user-avatar={selfMatch ? "self" : "other"}
      className={cn(
        "inline-flex shrink-0 items-center justify-center overflow-hidden rounded-full font-semibold tracking-tight select-none",
        SIZE_CLASSES[size],
        !resolvedImage && colorClass,
        className,
      )}
    >
      {resolvedImage ? (
        <img
          src={resolvedImage}
          alt={name}
          className="size-full object-cover"
        />
      ) : (
        initials
      )}
    </span>
  );
}
