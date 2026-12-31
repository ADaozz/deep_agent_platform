"use client";

import { Check, Copy, Maximize2, Minimize2, Upload } from "lucide-react";
import React, { useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";

const PY_KEYWORDS = new Set([
  "and",
  "as",
  "assert",
  "async",
  "await",
  "break",
  "class",
  "continue",
  "def",
  "del",
  "elif",
  "else",
  "except",
  "False",
  "finally",
  "for",
  "from",
  "global",
  "if",
  "import",
  "in",
  "is",
  "lambda",
  "None",
  "nonlocal",
  "not",
  "or",
  "pass",
  "raise",
  "return",
  "True",
  "try",
  "while",
  "with",
  "yield",
]);

const PY_BUILTINS = new Set([
  "abs",
  "all",
  "any",
  "bool",
  "collections",
  "datetime",
  "dict",
  "enumerate",
  "filter",
  "float",
  "int",
  "isinstance",
  "itertools",
  "json",
  "len",
  "list",
  "map",
  "math",
  "max",
  "min",
  "print",
  "range",
  "re",
  "round",
  "set",
  "sorted",
  "statistics",
  "str",
  "sum",
  "tuple",
  "type",
  "zip",
]);

const PY_TOKEN_RE =
  /(#[^\n]*)|([fFrRbBuU]{0,2}(?:"""[\s\S]*?"""|'''[\s\S]*?'''|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'))|(@[A-Za-z_][A-Za-z0-9_.]*)|(\bdef\s+)([A-Za-z_][A-Za-z0-9_]*)|(\b0x[0-9a-fA-F]+\b|\b\d+(?:\.\d+)?\b)|(\b[A-Za-z_][A-Za-z0-9_]*\b)/g;

function highlightPython(code: string): React.ReactNode[] {
  if (!code) return [];
  const out: React.ReactNode[] = [];
  let lastIndex = 0;
  let key = 0;
  PY_TOKEN_RE.lastIndex = 0;

  let match: RegExpExecArray | null;
  while ((match = PY_TOKEN_RE.exec(code)) !== null) {
    if (match.index > lastIndex) {
      out.push(code.slice(lastIndex, match.index));
    }
    const [full, comment, strLit, decorator, defPrefix, fnName, numLit, ident] = match;
    if (comment) {
      out.push(
        <span key={key++} className="italic text-neutral-500 dark:text-neutral-400">
          {comment}
        </span>,
      );
    } else if (strLit) {
      out.push(
        <span key={key++} className="text-emerald-700 dark:text-emerald-400">
          {strLit}
        </span>,
      );
    } else if (decorator) {
      out.push(
        <span key={key++} className="text-cyan-600 dark:text-cyan-400">
          {decorator}
        </span>,
      );
    } else if (defPrefix && fnName) {
      out.push(
        <span key={key++} className="font-medium text-violet-600 dark:text-violet-400">
          {defPrefix}
        </span>,
      );
      out.push(
        <span key={key++} className="font-medium text-amber-600 dark:text-amber-300">
          {fnName}
        </span>,
      );
    } else if (numLit) {
      out.push(
        <span key={key++} className="text-orange-600 dark:text-orange-300">
          {numLit}
        </span>,
      );
    } else if (ident) {
      if (PY_KEYWORDS.has(ident)) {
        out.push(
          <span key={key++} className="font-medium text-violet-600 dark:text-violet-400">
            {ident}
          </span>,
        );
      } else if (PY_BUILTINS.has(ident)) {
        out.push(
          <span key={key++} className="text-sky-600 dark:text-sky-400">
            {ident}
          </span>,
        );
      } else {
        out.push(ident);
      }
    } else {
      out.push(full);
    }
    lastIndex = match.index + full.length;
  }

  if (lastIndex < code.length) {
    out.push(code.slice(lastIndex));
  }
  return out;
}

async function readTextFile(file: File): Promise<string> {
  if (typeof file.text === "function") {
    return file.text();
  }
  return new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result ?? ""));
    reader.onerror = () => reject(reader.error ?? new Error("读取文件失败"));
    reader.readAsText(file, "utf-8");
  });
}

export interface PythonCodeEditorProps {
  value: string;
  onChange: (next: string) => void;
  disabled?: boolean;
  hasError?: boolean;
  placeholder?: string;
}

export function PythonCodeEditor({
  value,
  onChange,
  disabled = false,
  hasError = false,
  placeholder = `def main(inputs, nodes, state):\n    return {"valid": True, "output": ""}`,
}: PythonCodeEditorProps) {
  const gutterRef = useRef<HTMLDivElement | null>(null);
  const preRef = useRef<HTMLPreElement | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [importedName, setImportedName] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const [expanded, setExpanded] = useState(false);

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(value);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    } catch {
      // Ignore clipboard permission errors cleanly.
    }
  };

  const lineCount = useMemo(() => Math.max(1, value.split("\n").length), [value]);
  const highlighted = useMemo(() => highlightPython(value), [value]);

  const syncScroll = () => {
    const ta = textareaRef.current;
    if (!ta) return;
    if (gutterRef.current) gutterRef.current.scrollTop = ta.scrollTop;
    if (preRef.current) {
      preRef.current.scrollTop = ta.scrollTop;
      preRef.current.scrollLeft = ta.scrollLeft;
    }
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Tab" && !disabled) {
      e.preventDefault();
      const ta = e.currentTarget;
      const start = ta.selectionStart ?? 0;
      const end = ta.selectionEnd ?? 0;
      const next = `${value.slice(0, start)}    ${value.slice(end)}`;
      onChange(next);
      requestAnimationFrame(() => {
        ta.selectionStart = start + 4;
        ta.selectionEnd = start + 4;
      });
    }
  };

  const handleFileImport = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    try {
      const text = await readTextFile(file);
      onChange(text);
      setImportedName(file.name);
      window.setTimeout(() => setImportedName(null), 2500);
    } catch {
      // Ignore unreadable file errors cleanly.
    }
  };

  const editorCard = (
    <div
      data-testid="python-code-editor"
      className={`flex flex-col overflow-hidden rounded-xl border bg-muted/20 transition-colors focus-within:border-[#155EEF]/60 dark:bg-[#1a1c21] ${
        expanded ? "h-[min(82vh,680px)] w-[min(92vw,860px)] shadow-2xl" : ""
      } ${hasError ? "border-destructive/75" : "border-border/80 dark:border-white/[0.08]"}`}
    >
      {/* Dify-style editor header bar: Python3 badge left, import / copy / expand right */}
      <div className="flex shrink-0 items-center justify-between border-b border-border/60 bg-muted/35 px-3 py-2 text-[11px] text-muted-foreground dark:border-white/[0.07] dark:bg-white/[0.03]">
        <div className="flex items-center gap-2">
          <span className="font-mono text-xs font-semibold text-foreground/90">Python3</span>
          {importedName && (
            <span className="truncate text-emerald-600 dark:text-emerald-400">已导入 {importedName}</span>
          )}
        </div>
        <div className="flex items-center gap-1">
          <input
            ref={fileInputRef}
            type="file"
            accept=".py,text/x-python"
            disabled={disabled}
            data-testid="code-import-py-input"
            onChange={(e) => void handleFileImport(e)}
            className="hidden"
          />
          <button
            type="button"
            disabled={disabled}
            title="导入 .py 文件"
            aria-label="导入 .py"
            data-testid="code-import-py-btn"
            onClick={() => fileInputRef.current?.click()}
            className="inline-flex size-6 cursor-pointer items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:cursor-not-allowed disabled:opacity-40"
          >
            <Upload className="size-3.5" />
          </button>
          <button
            type="button"
            title="复制代码"
            aria-label="复制代码"
            data-testid="code-copy-btn"
            onClick={() => void handleCopy()}
            className="inline-flex size-6 cursor-pointer items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
          >
            {copied ? <Check className="size-3.5 text-emerald-500" /> : <Copy className="size-3.5" />}
          </button>
          <button
            type="button"
            title={expanded ? "退出全屏" : "展开编辑"}
            aria-label={expanded ? "退出全屏" : "展开编辑"}
            data-testid="code-expand-btn"
            onClick={() => setExpanded((v) => !v)}
            className="inline-flex size-6 cursor-pointer items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
          >
            {expanded ? <Minimize2 className="size-3.5" /> : <Maximize2 className="size-3.5" />}
          </button>
        </div>
      </div>

      {/* Editor Body: Line numbers gutter + syntax highlight layer + transparent editable textarea */}
      <div
        className={`relative flex overflow-hidden font-mono text-[11.5px] leading-[1.65] ${
          expanded ? "min-h-0 flex-1" : "h-[240px] min-h-[180px] resize-y"
        }`}
      >
        <div
          ref={gutterRef}
          aria-hidden="true"
          data-testid="python-code-line-numbers"
          className="w-9 shrink-0 select-none overflow-hidden py-2.5 pr-2 text-right tabular-nums text-[11.5px] leading-[1.65] text-muted-foreground/55"
        >
          {Array.from({ length: Math.max(lineCount, 6) }, (_, idx) => (
            <div key={idx}>{idx + 1}</div>
          ))}
        </div>

        <div className="relative min-w-0 flex-1 overflow-hidden">
          <pre
            ref={preRef}
            aria-hidden="true"
            data-testid="python-code-highlight"
            className="pointer-events-none absolute inset-0 m-0 overflow-hidden whitespace-pre p-2.5 font-mono text-[11.5px] leading-[1.65] text-foreground [tab-size:4]"
          >
            {value ? (
              <>
                {highlighted}
                {value.endsWith("\n") ? " " : ""}
              </>
            ) : (
              <span className="text-muted-foreground/45">{placeholder}</span>
            )}
          </pre>

          <textarea
            ref={textareaRef}
            aria-label="Python 代码"
            spellCheck={false}
            autoCapitalize="off"
            autoCorrect="off"
            disabled={disabled}
            value={value}
            onChange={(e) => onChange(e.target.value)}
            onScroll={syncScroll}
            onKeyDown={handleKeyDown}
            className="relative z-10 h-full w-full resize-none overflow-auto whitespace-pre border-0 bg-transparent p-2.5 font-mono text-[11.5px] leading-[1.65] text-transparent caret-foreground outline-none selection:bg-indigo-500/25 [tab-size:4] disabled:cursor-not-allowed"
          />
        </div>
      </div>
    </div>
  );

  if (expanded && typeof document !== "undefined") {
    return createPortal(
      <div
        className="fixed inset-0 z-[140] flex items-center justify-center bg-black/55 p-4 backdrop-blur-[2px]"
        onClick={() => setExpanded(false)}
      >
        <div onClick={(e) => e.stopPropagation()}>{editorCard}</div>
      </div>,
      document.body,
    );
  }
  return editorCard;
}
