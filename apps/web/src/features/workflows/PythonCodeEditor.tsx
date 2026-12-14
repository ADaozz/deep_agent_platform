"use client";

import { Upload } from "lucide-react";
import React, { useMemo, useRef, useState } from "react";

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

  return (
    <div
      data-testid="python-code-editor"
      className={`overflow-hidden rounded-xl border bg-muted/20 transition-colors focus-within:border-indigo-500/60 dark:bg-[#16171a] ${
        hasError ? "border-destructive/75" : "border-border/80"
      }`}
    >
      {/* Compact editor bar with language badge, line count & .py import */}
      <div className="flex items-center justify-between border-b border-border/60 bg-muted/35 px-2.5 py-1.5 text-[10.5px] text-muted-foreground dark:bg-white/[0.03]">
        <div className="flex items-center gap-2">
          <span className="font-mono font-medium text-foreground/85">Python</span>
          <span className="tabular-nums opacity-70">{lineCount} 行</span>
          {importedName && (
            <span className="truncate text-emerald-600 dark:text-emerald-400">已导入 {importedName}</span>
          )}
        </div>
        <div className="flex items-center gap-1.5">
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
            data-testid="code-import-py-btn"
            onClick={() => fileInputRef.current?.click()}
            className="inline-flex cursor-pointer items-center gap-1 rounded-md border border-border/70 bg-background/80 px-2 py-0.5 text-[10.5px] font-medium text-foreground/85 transition-colors hover:bg-muted disabled:cursor-not-allowed disabled:opacity-40"
          >
            <Upload className="size-3" />
            <span>导入 .py</span>
          </button>
        </div>
      </div>

      {/* Editor Body: Line numbers gutter + syntax highlight layer + transparent editable textarea */}
      <div className="relative flex h-[280px] min-h-[220px] resize-y overflow-hidden font-mono text-[11.5px] leading-[1.65]">
        <div
          ref={gutterRef}
          aria-hidden="true"
          data-testid="python-code-line-numbers"
          className="w-10 shrink-0 select-none overflow-hidden border-r border-border/50 bg-muted/25 py-2.5 pr-2 text-right tabular-nums text-[10.5px] leading-[1.65] text-muted-foreground/60 dark:bg-white/[0.02]"
        >
          {Array.from({ length: lineCount }, (_, idx) => (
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
}
