"use client";

import React, { useState } from "react";

import type { ModalComponentProps } from "@/components/modal/ModalHost";

export function CreateGroupModal({ resolve, dismiss }: ModalComponentProps<string>) {
  const [name, setName] = useState("");
  return (
    <form
      className="space-y-4"
      onSubmit={(e) => {
        e.preventDefault();
        const clean = name.trim();
        if (clean) resolve(clean);
      }}
    >
      <div className="space-y-1">
        <h2 className="text-base font-semibold text-neutral-900 dark:text-neutral-100">新建协作群组</h2>
        <p className="text-xs text-muted-foreground">
          邀请组织成员并配置持久化 Agent，仅使用群组显式授权的组织共享资料。
        </p>
      </div>
      <input
        type="text"
        autoFocus
        value={name}
        onChange={(e) => setName(e.target.value)}
        placeholder="例如：后端发布协同群"
        className="w-full rounded-xl border border-neutral-200 bg-white px-3 py-2 text-sm outline-none focus:border-neutral-400 dark:border-neutral-800 dark:bg-neutral-900"
      />
      <div className="flex justify-end gap-2">
        <button
          type="button"
          onClick={dismiss}
          className="rounded-xl px-3.5 py-1.5 text-sm text-neutral-600 hover:bg-neutral-100 dark:text-neutral-300 dark:hover:bg-neutral-800"
        >
          取消
        </button>
        <button
          type="submit"
          disabled={!name.trim()}
          className="rounded-xl bg-neutral-900 px-4 py-1.5 text-sm font-medium text-white disabled:opacity-40 dark:bg-neutral-100 dark:text-neutral-900"
        >
          创建
        </button>
      </div>
    </form>
  );
}
