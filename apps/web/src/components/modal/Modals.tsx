"use client";

import { Check, FileText, Search, ShieldAlert } from "lucide-react";
import React, { useEffect, useState } from "react";

import type { ModalComponentProps } from "@/components/modal/ModalHost";
import { useModalHost } from "@/components/modal/ModalHost";
import { DEFAULT_THEMES, ThemeSelector } from "@/components/ui/theme-selector";
import { type AuthSession, type LibraryFile, type PendingToolCall, fetchLibraryFiles } from "@/lib/api";
import { useTheme } from "@/lib/theme";

export type ApprovalResult = Array<{
  tool_call_id: string;
  decision: "approve" | "reject";
  message?: string;
}>;

export function ApprovalModal({
  pendingCalls,
  resolve,
  dismiss,
}: { pendingCalls: PendingToolCall[] } & ModalComponentProps<ApprovalResult>) {
  const [rejectReason, setRejectReason] = useState("");

  const submitAll = (decision: "approve" | "reject") => {
    resolve(
      pendingCalls.map((c) => ({
        tool_call_id: c.tool_call_id,
        decision,
        ...(decision === "reject" && rejectReason.trim() ? { message: rejectReason.trim() } : {}),
      })),
    );
  };

  return (
    <div className="space-y-4">
      <div className="flex items-center gap-2.5">
        <ShieldAlert className="size-5 text-amber-600" />
        <h2 className="text-base font-semibold text-neutral-900 dark:text-neutral-100">确认执行操作</h2>
      </div>
      <div className="space-y-2">
        {pendingCalls.map((call) => (
          <div
            key={call.tool_call_id}
            className="rounded-xl border border-neutral-200 bg-neutral-50 px-3.5 py-2.5 text-sm text-neutral-800 dark:border-neutral-800 dark:bg-neutral-900 dark:text-neutral-200"
          >
            <div className="font-medium">{call.description || call.name}</div>
          </div>
        ))}
      </div>
      <input
        type="text"
        value={rejectReason}
        onChange={(e) => setRejectReason(e.target.value)}
        placeholder="拒绝原因（可选）"
        className="w-full rounded-xl border border-neutral-200 bg-white px-3 py-2 text-sm outline-none focus:border-neutral-400 dark:border-neutral-800 dark:bg-neutral-900"
      />
      <div className="flex justify-end gap-2">
        <button
          type="button"
          onClick={dismiss}
          className="rounded-xl px-3.5 py-2 text-sm text-neutral-600 hover:bg-neutral-100 dark:text-neutral-300 dark:hover:bg-neutral-800"
        >
          稍后处理
        </button>
        <button
          type="button"
          onClick={() => submitAll("reject")}
          className="rounded-xl border border-neutral-300 px-3.5 py-2 text-sm font-medium text-neutral-800 hover:bg-neutral-100 dark:border-neutral-700 dark:text-neutral-200 dark:hover:bg-neutral-800"
        >
          拒绝
        </button>
        <button
          type="button"
          onClick={() => submitAll("approve")}
          className="rounded-xl bg-neutral-900 px-4 py-2 text-sm font-medium text-white hover:bg-neutral-800 dark:bg-neutral-100 dark:text-neutral-900 dark:hover:bg-neutral-200"
        >
          允许执行
        </button>
      </div>
    </div>
  );
}

export function HumanInputModal({
  prompt,
  resolve,
  dismiss,
}: { prompt: Record<string, unknown> } & ModalComponentProps<Record<string, string>>) {
  const question = String(prompt.question ?? prompt.prompt ?? "请补充继续任务所需的信息");
  const [text, setText] = useState("");

  return (
    <div className="space-y-4">
      <h2 className="text-base font-semibold text-neutral-900 dark:text-neutral-100">需要补充输入</h2>
      <p className="text-sm text-neutral-600 dark:text-neutral-300">{question}</p>
      <textarea
        rows={3}
        value={text}
        onChange={(e) => setText(e.target.value)}
        placeholder="输入你的回复..."
        className="w-full rounded-xl border border-neutral-200 bg-white p-3 text-sm outline-none focus:border-neutral-400 dark:border-neutral-800 dark:bg-neutral-900"
      />
      <div className="flex justify-end gap-2">
        <button
          type="button"
          onClick={dismiss}
          className="rounded-xl px-3.5 py-2 text-sm text-neutral-600 hover:bg-neutral-100 dark:text-neutral-300 dark:hover:bg-neutral-800"
        >
          取消
        </button>
        <button
          type="button"
          disabled={!text.trim()}
          onClick={() => resolve({ text: text.trim() })}
          className="rounded-xl bg-neutral-900 px-4 py-2 text-sm font-medium text-white disabled:opacity-40 dark:bg-neutral-100 dark:text-neutral-900"
        >
          提交
        </button>
      </div>
    </div>
  );
}

export function LibraryPickerModal({
  session,
  resolve,
  dismiss,
}: { session: AuthSession } & ModalComponentProps<LibraryFile[]>) {
  const [query, setQuery] = useState("");
  const [files, setFiles] = useState<LibraryFile[]>([]);
  const [selected, setSelected] = useState<Set<string>>(new Set());

  useEffect(() => {
    let active = true;
    fetchLibraryFiles(session, query)
      .then((list) => {
        if (active) setFiles(list);
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, [session, query]);

  const toggle = (id: string) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  return (
    <div className="space-y-4">
      <h2 className="text-base font-semibold text-neutral-900 dark:text-neutral-100">从文件库选择</h2>
      <div className="flex items-center gap-2 rounded-xl border border-neutral-200 bg-neutral-50 px-3 py-2 dark:border-neutral-800 dark:bg-neutral-900">
        <Search className="size-4 text-neutral-400" />
        <input
          type="text"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="搜索文件名..."
          className="w-full bg-transparent text-sm outline-none"
        />
      </div>
      <div className="max-h-64 space-y-1.5 overflow-y-auto">
        {files.length === 0 ? (
          <div className="py-8 text-center text-sm text-neutral-500">暂无可复用文件</div>
        ) : (
          files.map((f) => {
            const isSelected = selected.has(f.file_id);
            return (
              <button
                key={f.file_id}
                type="button"
                onClick={() => toggle(f.file_id)}
                className={`flex w-full items-center justify-between rounded-xl border px-3 py-2 text-left text-sm transition-colors ${
                  isSelected
                    ? "border-neutral-900 bg-neutral-100 dark:border-neutral-200 dark:bg-neutral-800"
                    : "border-transparent hover:bg-neutral-50 dark:hover:bg-neutral-900"
                }`}
              >
                <span className="flex min-w-0 items-center gap-2">
                  <FileText className="size-4 shrink-0 text-neutral-500" />
                  <span className="truncate font-medium">{f.filename}</span>
                </span>
                {isSelected && <Check className="size-4 shrink-0" />}
              </button>
            );
          })
        )}
      </div>
      <div className="flex justify-end gap-2">
        <button
          type="button"
          onClick={dismiss}
          className="rounded-xl px-3.5 py-2 text-sm text-neutral-600 hover:bg-neutral-100 dark:text-neutral-300 dark:hover:bg-neutral-800"
        >
          取消
        </button>
        <button
          type="button"
          disabled={selected.size === 0}
          onClick={() => resolve(files.filter((f) => selected.has(f.file_id)))}
          className="rounded-xl bg-neutral-900 px-4 py-2 text-sm font-medium text-white disabled:opacity-40 dark:bg-neutral-100 dark:text-neutral-900"
        >
          添加所选（{selected.size}）
        </button>
      </div>
    </div>
  );
}

export function ThemeModal({ dismiss }: ModalComponentProps<void>) {
  const { theme, setTheme } = useTheme();
  const themes = DEFAULT_THEMES.map((item) =>
    item.value === "dark" ? { ...item, label: "深色" } : item.value === "light" ? { ...item, label: "浅色" } : item,
  );

  return (
    <div className="space-y-4">
      <h2 className="text-base font-semibold text-neutral-900 dark:text-neutral-100">外观</h2>
      <ThemeSelector
        themes={themes}
        value={theme}
        onChange={(value) => setTheme(value === "dark" ? "dark" : "light")}
        className="gap-4"
        itemClassName="w-[124px] sm:w-40"
      />
      <div className="flex justify-end">
        <button
          type="button"
          onClick={dismiss}
          className="rounded-xl bg-neutral-900 px-4 py-1.5 text-sm font-medium text-white dark:bg-neutral-100 dark:text-neutral-900"
        >
          完成
        </button>
      </div>
    </div>
  );
}

export function AboutModal({ dismiss }: ModalComponentProps<void>) {
  const modal = useModalHost();
  return (
    <div className="space-y-3">
      <h2 className="text-base font-semibold text-neutral-900 dark:text-neutral-100">Deep Agent Platform</h2>
      <p className="text-sm text-neutral-600 dark:text-neutral-300">
        Agent-native Workspace · One Harness, Multiple Surfaces.
      </p>
      <div className="rounded-xl border border-neutral-200 bg-neutral-50 p-3 text-xs text-neutral-600 dark:border-neutral-800 dark:bg-neutral-900 dark:text-neutral-300">
        UI components powered by{" "}
        <a
          href="https://www.rareui.com"
          target="_blank"
          rel="noopener noreferrer"
          className="font-medium text-neutral-900 underline dark:text-neutral-100"
        >
          Rare UI
        </a>
        {" & "}Streamdown.
      </div>
      <div className="flex justify-end gap-2">
        <button
          type="button"
          onClick={() => {
            void modal.open(ThemeModal, {});
            dismiss();
          }}
          className="rounded-xl border border-neutral-200 px-4 py-1.5 text-sm font-medium text-neutral-700 hover:bg-neutral-100 dark:border-neutral-800 dark:text-neutral-200 dark:hover:bg-neutral-900"
        >
          外观
        </button>
        <button
          type="button"
          onClick={dismiss}
          className="rounded-xl bg-neutral-900 px-4 py-1.5 text-sm font-medium text-white dark:bg-neutral-100 dark:text-neutral-900"
        >
          关闭
        </button>
      </div>
    </div>
  );
}
