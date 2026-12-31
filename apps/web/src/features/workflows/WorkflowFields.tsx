"use client";

import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Braces, Plus, Search, X } from "lucide-react";
import { useModalHost, type ModalComponentProps } from "@/components/modal/ModalHost";
import { conditionPath } from "./workflowConditions";
import type { WorkflowVariable } from "./workflowGraph";

export const WorkflowReadOnlyContext = React.createContext(false);
export function useWorkflowReadOnly(): boolean {
  return React.useContext(WorkflowReadOnlyContext);
}

const fieldBaseClass =
  "block min-w-0 w-full rounded-lg border px-2.5 py-2 text-xs leading-5 text-foreground outline-none transition-colors focus:border-indigo-500/70 focus:ring-2 focus:ring-indigo-500/10 disabled:opacity-60";
export const fieldClass = `${fieldBaseClass} border-border bg-background placeholder:text-muted-foreground/70`;
export const transparentFieldClass = `${fieldBaseClass} border-foreground/15 bg-transparent placeholder:text-foreground/50`;
export const smallButton =
  "inline-flex shrink-0 items-center justify-center gap-1 rounded-lg px-2 py-1.5 text-xs font-medium text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:opacity-40";
export const iconButton =
  "inline-flex size-7 shrink-0 items-center justify-center rounded-lg text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:opacity-40";

export function FormActions({
  dismiss,
  action = "确定",
  disabled = false,
}: {
  dismiss: () => void;
  action?: string;
  disabled?: boolean;
}) {
  return (
    <div className="flex items-center justify-end gap-2 pt-2">
      <button type="button" className={smallButton} onClick={dismiss}>
        取消
      </button>
      <button
        type="submit"
        disabled={disabled}
        className="rounded-lg bg-foreground px-4 py-2 text-xs font-medium text-background disabled:opacity-40"
      >
        {action}
      </button>
    </div>
  );
}

export function Section({
  title,
  required = false,
  hint,
  error,
  children,
  actions,
}: {
  title: string;
  required?: boolean;
  hint?: string;
  error?: string;
  children: React.ReactNode;
  actions?: React.ReactNode;
}) {
  return (
    <section className="min-w-0 space-y-1.5">
      <div className="flex min-h-5 items-center justify-between gap-1">
        <h4 className="flex items-center gap-1 text-xs font-medium text-foreground">
          <span>{title}</span>
          {required && (
            <span className="text-destructive" aria-hidden="true">
              *
            </span>
          )}
        </h4>
        {actions}
      </div>
      {hint && <p className="text-[11px] leading-relaxed text-muted-foreground">{hint}</p>}
      {children}
      {error && (
        <p role="alert" className="text-[11px] text-destructive">
          {error}
        </p>
      )}
    </section>
  );
}

const kinds: Record<string, string> = {
  string: "文本",
  boolean: "布尔值",
  number: "数字",
  json: "JSON",
  file: "文件",
  date_range: "日期范围",
  secret: "Secret",
  llm: "LLM",
};

const TEMPLATE_VAR_RE = /\{\{\s*([a-zA-Z0-9_.\-"'[\]]+)\s*\}\}/g;

function chipToneClasses(path: string): { box: string; glyph: string; badgeText: string } {
  if (path.startsWith("sys.")) {
    return {
      box: "border-amber-500/35 bg-amber-500/12 text-amber-700 dark:border-amber-400/35 dark:bg-amber-500/15 dark:text-amber-300",
      glyph: "text-amber-500",
      badgeText: "x",
    };
  }
  if (path.startsWith("env.")) {
    return {
      box: "border-emerald-500/35 bg-emerald-500/12 text-emerald-700 dark:border-emerald-400/35 dark:bg-emerald-500/15 dark:text-emerald-300",
      glyph: "text-emerald-500",
      badgeText: "ENV",
    };
  }
  return {
    box: "border-blue-500/30 bg-blue-500/12 text-blue-700 dark:border-blue-400/30 dark:bg-blue-500/15 dark:text-blue-300",
    glyph: "text-blue-500 dark:text-blue-400",
    badgeText: "{x}",
  };
}

function formatChipDisplay(path: string, varMap: Map<string, WorkflowVariable>): { group?: string; name: string } {
  const meta = varMap.get(path);
  if (path.startsWith("sys.")) {
    return { group: "sys", name: path.slice(4) };
  }
  if (path.startsWith("env.")) {
    return { group: "env", name: path.slice(4) };
  }
  if (meta) {
    return { group: meta.group, name: meta.label };
  }
  const parts = path.split(".");
  if (parts.length >= 2) {
    return { group: parts[0], name: parts.slice(1).join(".") };
  }
  return { name: path };
}

function createChipElement(path: string, varMap: Map<string, WorkflowVariable>, readOnly = false): HTMLSpanElement {
  const span = document.createElement("span");
  span.setAttribute("data-wf-var", path);
  span.setAttribute("contenteditable", "false");
  span.setAttribute("title", `{{${path}}}`);
  const tone = chipToneClasses(path);
  span.className = `mx-0.5 my-0.5 inline-flex max-w-full select-none items-center gap-1 rounded-md border px-1.5 py-0.5 align-baseline font-mono text-[11px] font-medium leading-4 ${tone.box}`;

  const glyph = document.createElement("span");
  glyph.className = `shrink-0 text-[10px] font-semibold ${tone.glyph}`;
  glyph.textContent = tone.badgeText;
  span.appendChild(glyph);

  const disp = formatChipDisplay(path, varMap);
  if (disp.group) {
    const grp = document.createElement("span");
    grp.className = "truncate opacity-70";
    grp.textContent = `${disp.group} /`;
    span.appendChild(grp);
  }
  const lbl = document.createElement("span");
  lbl.className = "truncate";
  lbl.textContent = disp.name;
  span.appendChild(lbl);

  if (!readOnly) {
    const rm = document.createElement("button");
    rm.type = "button";
    rm.setAttribute("data-wf-var-remove", "true");
    rm.setAttribute("aria-label", `移除变量 ${path}`);
    rm.className =
      "ml-0.5 inline-flex size-3.5 shrink-0 cursor-pointer items-center justify-center rounded-sm opacity-65 transition-opacity hover:bg-black/10 hover:opacity-100 dark:hover:bg-white/15";
    rm.textContent = "×";
    span.appendChild(rm);
  }

  return span;
}

function buildFragmentFromValue(value: string, varMap: Map<string, WorkflowVariable>, readOnly = false): DocumentFragment {
  const frag = document.createDocumentFragment();
  const appendTextWithNewlines = (text: string) => {
    if (!text) return;
    const lines = text.split("\n");
    lines.forEach((line, i) => {
      if (line) frag.appendChild(document.createTextNode(line));
      if (i < lines.length - 1) frag.appendChild(document.createElement("br"));
    });
  };

  let lastIdx = 0;
  TEMPLATE_VAR_RE.lastIndex = 0;
  let match: RegExpExecArray | null;
  while ((match = TEMPLATE_VAR_RE.exec(value)) !== null) {
    if (match.index > lastIdx) {
      appendTextWithNewlines(value.slice(lastIdx, match.index));
    }
    frag.appendChild(createChipElement(match[1], varMap, readOnly));
    lastIdx = match.index + match[0].length;
  }
  if (lastIdx < value.length) {
    appendTextWithNewlines(value.slice(lastIdx));
  }
  return frag;
}

function serializeTemplateNode(node: Node): string {
  if (node.nodeType === Node.TEXT_NODE) {
    return (node.nodeValue ?? "").replace(/\u200B/g, "");
  }
  if (node.nodeType !== Node.ELEMENT_NODE) return "";
  const el = node as HTMLElement;
  const varPath = el.getAttribute("data-wf-var");
  if (varPath) {
    return `{{${varPath}}}`;
  }
  if (el.tagName === "BR") {
    return "\n";
  }
  let inner = "";
  el.childNodes.forEach((child) => {
    inner += serializeTemplateNode(child);
  });
  return inner;
}

function serializeTemplateRoot(root: HTMLElement): string {
  let out = "";
  const children = Array.from(root.childNodes);
  children.forEach((child, idx) => {
    if (
      child.nodeType === Node.ELEMENT_NODE &&
      ((child as HTMLElement).tagName === "DIV" || (child as HTMLElement).tagName === "P")
    ) {
      if (idx > 0 && !out.endsWith("\n")) out += "\n";
      const el = child as HTMLElement;
      // Ignore single sentinel <br> inside an empty browser-created <div>
      if (el.childNodes.length === 1 && el.firstChild?.nodeName === "BR") {
        out += "";
      } else {
        out += serializeTemplateNode(el);
      }
    } else if (
      child.nodeType === Node.ELEMENT_NODE &&
      (child as HTMLElement).tagName === "BR" &&
      idx === children.length - 1 &&
      out.endsWith("\n")
    ) {
      // Skip trailing sentinel <br>
    } else {
      out += serializeTemplateNode(child);
    }
  });
  return out;
}

function RichTemplateInput({
  label,
  value,
  onChange,
  variables,
  placeholder,
  rows,
  maxLength,
  error,
  pickerOpen,
  onRequestOpenPicker,
  onClosePicker,
  insertApiRef,
  disabled = false,
}: {
  label: string;
  value: string;
  onChange: (next: string) => void;
  variables: WorkflowVariable[];
  placeholder?: string;
  rows: number;
  maxLength: number;
  error?: string;
  pickerOpen: boolean;
  onRequestOpenPicker: (viaSlash?: boolean) => void;
  onClosePicker: () => void;
  insertApiRef: React.MutableRefObject<((variable: WorkflowVariable) => void) | null>;
  disabled?: boolean;
}) {
  const readOnly = disabled || useWorkflowReadOnly();
  const editorRef = useRef<HTMLDivElement | null>(null);
  const lastSerializedRef = useRef<string | null>(null);
  const lastReadOnlyRef = useRef<boolean | null>(null);
  const savedRangeRef = useRef<Range | null>(null);
  const composingRef = useRef(false);
  const slashTriggeredRef = useRef(false);

  const varMap = useMemo(() => {
    const map = new Map<string, WorkflowVariable>();
    for (const v of variables) map.set(v.path, v);
    return map;
  }, [variables]);

  // Rebuild DOM only when value or readOnly state changed externally
  useLayoutEffect(() => {
    const el = editorRef.current;
    if (!el) return;
    if (lastSerializedRef.current === value && lastReadOnlyRef.current === readOnly) return;
    el.innerHTML = "";
    el.appendChild(buildFragmentFromValue(value, varMap, readOnly));
    lastSerializedRef.current = value;
    lastReadOnlyRef.current = readOnly;
  }, [value, varMap, readOnly]);

  const emitFromDom = useCallback(() => {
    if (readOnly) return;
    const el = editorRef.current;
    if (!el) return;
    let serialized = serializeTemplateRoot(el);
    if (serialized.length > maxLength) {
      serialized = serialized.slice(0, maxLength);
    }
    lastSerializedRef.current = serialized;
    onChange(serialized);
  }, [maxLength, onChange, readOnly]);

  const saveCurrentRange = useCallback(() => {
    const el = editorRef.current;
    if (!el || typeof window === "undefined") return;
    const sel = window.getSelection();
    if (sel && sel.rangeCount > 0 && el.contains(sel.anchorNode)) {
      savedRangeRef.current = sel.getRangeAt(0).cloneRange();
    } else {
      const r = document.createRange();
      r.selectNodeContents(el);
      r.collapse(false);
      savedRangeRef.current = r;
    }
  }, []);

  const insertVariableChip = useCallback(
    (variable: WorkflowVariable) => {
      const el = editorRef.current;
      if (!el) {
        const token = `{{${variable.path}}}`;
        if (value.length + token.length <= maxLength) onChange(value + token);
        return;
      }
      const tokenLen = variable.path.length + 4;
      if (value.length + tokenLen > maxLength) return;

      el.focus();
      const sel = window.getSelection();
      let range = savedRangeRef.current;
      if (!range || !el.contains(range.startContainer)) {
        range = document.createRange();
        range.selectNodeContents(el);
        range.collapse(false);
      } else {
        const startEl =
          range.startContainer instanceof HTMLElement
            ? range.startContainer
            : range.startContainer.parentElement;
        const insideChip = startEl?.closest?.("[data-wf-var]");
        if (insideChip && el.contains(insideChip)) {
          range = document.createRange();
          range.setStartAfter(insideChip);
          range.collapse(true);
        }
      }

      // If opened via typing "/", remove the leading slash character if present right before caret
      if (slashTriggeredRef.current && range.collapsed && range.startContainer.nodeType === Node.TEXT_NODE) {
        const txt = range.startContainer.nodeValue ?? "";
        if (range.startOffset > 0 && txt[range.startOffset - 1] === "/") {
          range.setStart(range.startContainer, range.startOffset - 1);
          range.deleteContents();
        }
      }
      slashTriggeredRef.current = false;

      range.deleteContents();
      const chip = createChipElement(variable.path, varMap);
      const spacer = document.createTextNode("\u200B");
      range.insertNode(spacer);
      range.insertNode(chip);

      // Move caret immediately after the chip
      const after = document.createRange();
      after.setStartAfter(spacer);
      after.collapse(true);
      if (sel) {
        sel.removeAllRanges();
        sel.addRange(after);
      }
      savedRangeRef.current = after.cloneRange();
      emitFromDom();
    },
    [emitFromDom, maxLength, onChange, value, varMap],
  );

  useEffect(() => {
    insertApiRef.current = insertVariableChip;
    return () => {
      insertApiRef.current = null;
    };
  }, [insertApiRef, insertVariableChip]);

  const minHeightPx = Math.max(60, rows * 20 + 16);

  return (
    <div className="relative">
      {!value && (readOnly ? "未填写" : placeholder) && (
        <div
          aria-hidden="true"
          className="pointer-events-none absolute top-2 right-2.5 left-2.5 truncate text-xs leading-5 text-muted-foreground/65 select-none"
        >
          {readOnly ? "未填写" : placeholder}
        </div>
      )}
      <div
        ref={editorRef}
        role="textbox"
        aria-multiline="true"
        aria-readonly={readOnly || undefined}
        aria-label={label}
        data-testid="template-rich-editor"
        data-raw-value={value}
        contentEditable={!readOnly}
        suppressContentEditableWarning
        style={{ minHeight: `${minHeightPx}px` }}
        onCompositionStart={() => {
          if (readOnly) return;
          composingRef.current = true;
        }}
        onCompositionEnd={() => {
          if (readOnly) return;
          composingRef.current = false;
          emitFromDom();
        }}
        onInput={() => {
          if (readOnly || composingRef.current) return;
          emitFromDom();
        }}
        onFocus={() => {
          if (readOnly) return;
          if (pickerOpen) onClosePicker();
        }}
        onBlur={() => {
          if (readOnly) return;
          saveCurrentRange();
        }}
        onClick={(e) => {
          if (readOnly) return;
          const target = e.target as HTMLElement | null;
          const removeBtn = target?.closest?.("[data-wf-var-remove='true']");
          if (removeBtn) {
            e.preventDefault();
            e.stopPropagation();
            const chip = removeBtn.closest("[data-wf-var]");
            if (chip && editorRef.current?.contains(chip)) {
              chip.remove();
              emitFromDom();
            }
            return;
          }
          saveCurrentRange();
        }}
        onKeyUp={() => {
          if (!readOnly) saveCurrentRange();
        }}
        onKeyDown={(e) => {
          if (readOnly) return;
          if (e.nativeEvent.isComposing) return;
          if (e.key === "Backspace") {
            const sel = window.getSelection();
            if (sel && sel.rangeCount > 0 && sel.isCollapsed) {
              const r = sel.getRangeAt(0);
              // Check if caret sits right after a variable chip
              if (r.startContainer === editorRef.current && r.startOffset > 0) {
                const prev = editorRef.current.childNodes[r.startOffset - 1];
                if (prev instanceof HTMLElement && prev.hasAttribute("data-wf-var")) {
                  e.preventDefault();
                  prev.remove();
                  emitFromDom();
                  return;
                }
              } else if (r.startContainer.nodeType === Node.TEXT_NODE) {
                const textVal = r.startContainer.nodeValue ?? "";
                const beforeText = textVal.slice(0, r.startOffset).replace(/\u200B/g, "");
                if (beforeText.length === 0) {
                  const prev = r.startContainer.previousSibling;
                  if (prev instanceof HTMLElement && prev.hasAttribute("data-wf-var")) {
                    e.preventDefault();
                    prev.remove();
                    emitFromDom();
                    return;
                  }
                }
              }
            }
          }
          if (e.key === "Enter" && !e.shiftKey) {
            // Insert clean line break without submitting parent form
            e.preventDefault();
            const sel = window.getSelection();
            if (sel && sel.rangeCount > 0) {
              const range = sel.getRangeAt(0);
              range.deleteContents();
              const br = document.createElement("br");
              const zws = document.createTextNode("\u200B");
              range.insertNode(zws);
              range.insertNode(br);
              const nextRange = document.createRange();
              nextRange.setStartAfter(zws);
              nextRange.collapse(true);
              sel.removeAllRanges();
              sel.addRange(nextRange);
              saveCurrentRange();
              emitFromDom();
            }
            return;
          }
          if (
            e.key === "/" &&
            (e.ctrlKey || e.metaKey || variables.length > 0)
          ) {
            const sel = window.getSelection();
            const range = sel && sel.rangeCount > 0 ? sel.getRangeAt(0) : null;
            const atWordBoundary =
              !range ||
              (range.startContainer.nodeType === Node.TEXT_NODE
                ? /(^|\s)$/.test((range.startContainer.nodeValue ?? "").slice(0, range.startOffset).replace(/\u200B/g, ""))
                : true);
            if (e.ctrlKey || e.metaKey || atWordBoundary) {
              e.preventDefault();
              saveCurrentRange();
              slashTriggeredRef.current = false;
              onRequestOpenPicker(true);
            }
          }
        }}
        onPaste={(e) => {
          if (readOnly) {
            e.preventDefault();
            return;
          }
          e.preventDefault();
          const text = e.clipboardData.getData("text/plain");
          if (!text) return;
          const el = editorRef.current;
          const sel = window.getSelection();
          if (!el || !sel || sel.rangeCount === 0) return;
          const range = sel.getRangeAt(0);
          range.deleteContents();
          const frag = buildFragmentFromValue(text, varMap);
          const last = frag.lastChild;
          range.insertNode(frag);
          if (last) {
            const after = document.createRange();
            after.setStartAfter(last);
            after.collapse(true);
            sel.removeAllRanges();
            sel.addRange(after);
          }
          saveCurrentRange();
          emitFromDom();
        }}
        onCopy={(e) => {
          const sel = window.getSelection();
          if (!sel || sel.rangeCount === 0 || sel.isCollapsed) return;
          const container = document.createElement("div");
          container.appendChild(sel.getRangeAt(0).cloneContents());
          const plain = serializeTemplateRoot(container);
          e.clipboardData.setData("text/plain", plain);
          e.preventDefault();
        }}
        className={`${fieldClass} whitespace-pre-wrap break-words overflow-y-auto ${
          readOnly
            ? "cursor-default resize-none bg-muted/35 opacity-80"
            : "resize-y"
        } ${
          error ? "border-destructive/75 focus:border-destructive focus:ring-destructive/15" : ""
        }`}
      />
    </div>
  );
}

export function TemplateField({
  label,
  value,
  onChange,
  variables,
  placeholder,
  rows = 3,
  maxLength = 6000,
  expression = false,
  required = false,
  hint,
  error,
  disabled = false,
}: {
  label: string;
  value: string;
  onChange: (next: string) => void;
  variables: WorkflowVariable[];
  placeholder?: string;
  rows?: number;
  maxLength?: number;
  expression?: boolean;
  required?: boolean;
  hint?: string;
  error?: string;
  disabled?: boolean;
}) {
  const readOnly = disabled || useWorkflowReadOnly();
  const input = useRef<HTMLTextAreaElement>(null);
  const insertRichRef = useRef<((variable: WorkflowVariable) => void) | null>(null);
  const [range, setRange] = useState<[number, number] | null>(null);
  const [richPickerOpen, setRichPickerOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [index, setIndex] = useState(0);

  const filtered = variables.filter((v) =>
    [v.path, v.label, v.group].join(" ").toLowerCase().includes(query.toLowerCase()),
  );

  const pickerVisible = expression ? Boolean(range) : richPickerOpen;

  const openPicker = () => {
    setQuery("");
    setIndex(0);
    if (expression) {
      const el = input.current;
      if (!el) return;
      setRange(
        document.activeElement === el || el.selectionStart !== 0 || el.selectionEnd !== 0
          ? [el.selectionStart, el.selectionEnd]
          : [value.length, value.length],
      );
    } else {
      setRichPickerOpen(true);
    }
  };

  const closePicker = () => {
    setRange(null);
    setRichPickerOpen(false);
  };

  const select = (variable: WorkflowVariable) => {
    if (expression) {
      if (!range) return;
      const token = conditionPath(variable.path);
      const next = value.slice(0, range[0]) + token + value.slice(range[1]);
      if (next.length > maxLength) return;
      onChange(next);
      setRange(null);
      const offset = range[0] + token.length;
      requestAnimationFrame(() => {
        input.current?.focus();
        input.current?.setSelectionRange(offset, offset);
      });
      return;
    }
    setRichPickerOpen(false);
    insertRichRef.current?.(variable);
  };

  return (
    <Section
      title={label}
      required={required}
      hint={hint}
      error={error}
      actions={
        readOnly ? undefined : (
          <button
            type="button"
            className={smallButton + " text-indigo-600 dark:text-indigo-400"}
            aria-expanded={pickerVisible}
            onMouseDown={(e) => e.preventDefault()}
            onClick={() => (pickerVisible ? closePicker() : openPicker())}
          >
            <Braces className="size-3.5" />
            插入变量
          </button>
        )
      }
    >
      {expression ? (
        <textarea
          ref={input}
          aria-label={label}
          rows={rows}
          maxLength={maxLength}
          disabled={readOnly}
          readOnly={readOnly}
          placeholder={readOnly ? "未填写" : placeholder}
          value={value}
          className={
            fieldClass +
            " font-mono " +
            (readOnly ? "cursor-default resize-none bg-muted/35 opacity-80 " : "resize-y ") +
            (error ? "border-destructive/75 focus:border-destructive focus:ring-destructive/15" : "")
          }
          onChange={(e) => {
            if (!readOnly) onChange(e.target.value);
          }}
          onFocus={() => setRange(null)}
          onKeyDown={(e) => {
            if (readOnly) return;
            if (
              e.key === "/" &&
              (e.ctrlKey ||
                e.metaKey ||
                (variables.length && /(^|\s)$/.test(value.slice(0, e.currentTarget.selectionStart)))) &&
              !e.nativeEvent.isComposing
            ) {
              e.preventDefault();
              openPicker();
            }
          }}
        />
      ) : (
        <RichTemplateInput
          label={label}
          value={value}
          onChange={onChange}
          variables={variables}
          placeholder={placeholder}
          rows={rows}
          maxLength={maxLength}
          error={error}
          disabled={readOnly}
          pickerOpen={readOnly ? false : richPickerOpen}
          onRequestOpenPicker={() => {
            if (!readOnly) openPicker();
          }}
          onClosePicker={closePicker}
          insertApiRef={insertRichRef}
        />
      )}

      {!readOnly && pickerVisible && (
        <div
          data-testid="template-variable-picker"
          className="rounded-xl border border-border bg-popover p-1 shadow-md"
        >
          <div className="flex items-center gap-1 px-2">
            <Search className="size-3.5 shrink-0 text-muted-foreground" />
            <input
              autoFocus
              value={query}
              onChange={(e) => {
                setQuery(e.target.value);
                setIndex(0);
              }}
              className="min-w-0 flex-1 bg-transparent py-2 outline-none"
              placeholder="搜索输入、系统、环境或上游变量"
              aria-label="搜索变量"
              onKeyDown={(e) => {
                if (e.nativeEvent.isComposing) return;
                if (e.key === "Escape") {
                  e.preventDefault();
                  e.stopPropagation();
                  closePicker();
                  input.current?.focus();
                }
                if (e.key === "Enter") {
                  e.preventDefault();
                  if (filtered[index]) select(filtered[index]);
                }
                if ((e.key === "ArrowDown" || e.key === "ArrowUp") && filtered.length) {
                  e.preventDefault();
                  const i = (index + (e.key === "ArrowDown" ? 1 : -1) + filtered.length) % filtered.length;
                  setIndex(i);
                  e.currentTarget.parentElement?.nextElementSibling?.children[i]?.scrollIntoView({
                    block: "nearest",
                  });
                }
              }}
            />
            <button type="button" aria-label="关闭变量列表" className={iconButton} onClick={closePicker}>
              <X className="size-3.5" />
            </button>
          </div>
          <div className="max-h-48 overflow-y-auto">
            {filtered.map((v, i) => (
              <button
                type="button"
                title={v.path}
                key={v.path}
                onMouseEnter={() => setIndex(i)}
                onClick={() => select(v)}
                className={
                  "flex w-full cursor-pointer items-center justify-between gap-1 rounded-md px-2 py-1.5 text-left " +
                  (i === index ? "bg-muted" : "")
                }
              >
                <span className="min-w-0 truncate">
                  <span className="text-muted-foreground">{v.group} / </span>
                  {v.label}
                </span>
                <span className="shrink-0 font-mono text-[10px] text-muted-foreground">
                  {kinds[v.kind] ?? v.kind}
                </span>
              </button>
            ))}
            {!filtered.length && (
              <p className="px-2 py-3 text-muted-foreground">
                {variables.length ? "没有匹配的变量" : "暂无输入或上游变量"}
              </p>
            )}
          </div>
        </div>
      )}
    </Section>
  );
}

type Entry = [string, unknown];
function MappingDialog({
  variables,
  initial,
  keys,
  stringsOnly,
  resolve,
  dismiss,
}: {
  variables: WorkflowVariable[];
  initial?: Entry;
  keys: string[];
  stringsOnly: boolean;
} & ModalComponentProps<Entry>) {
  const [key, setKey] = useState(initial?.[0] ?? "");
  const original = initial?.[1];
  const [json, setJson] = useState(!stringsOnly && initial !== undefined && typeof original !== "string");
  const [value, setValue] = useState(json ? JSON.stringify(original, null, 2) : String(original ?? ""));
  const [error, setError] = useState("");
  return (
    <form
      className="space-y-4 text-xs"
      onSubmit={(e) => {
        e.preventDefault();
        const name = key.trim();
        if (!name || ["__proto__", "prototype", "constructor"].includes(name))
          return setError("请填写有效的参数名");
        if (name !== initial?.[0] && keys.includes(name)) return setError("已存在同名参数");
        try {
          resolve([name, json ? JSON.parse(value) : value]);
        } catch {
          setError("请填写有效的 JSON 值");
        }
      }}
    >
      <h3 className="text-sm font-semibold">
        {initial ? "编辑" : "添加"}
        {stringsOnly ? "输入映射" : "工具参数"}
      </h3>
      <label className="block space-y-1">
        参数名
        <input autoFocus className={fieldClass} value={key} onChange={(e) => setKey(e.target.value)} required />
      </label>
      {!stringsOnly && (
        <label className="flex items-center gap-2">
          <input type="checkbox" checked={json} onChange={(e) => setJson(e.target.checked)} />
          按 JSON 传入数字、布尔值、数组或对象
        </label>
      )}
      <TemplateField
        label={json ? "JSON 值" : "参数值"}
        value={value}
        onChange={setValue}
        variables={variables}
        rows={3}
        expression={json}
        placeholder={json ? '例如 10 或 ["a","b"]' : "输入文本或选择上游变量"}
      />
      {error && (
        <p role="alert" className="text-destructive">
          {error}
        </p>
      )}
      <FormActions dismiss={dismiss} />
    </form>
  );
}

export function MappingFields({
  title,
  values,
  variables,
  stringsOnly = false,
  onChange,
}: {
  title: string;
  values: Record<string, unknown>;
  variables: WorkflowVariable[];
  stringsOnly?: boolean;
  onChange: (next: Record<string, unknown>) => void;
}) {
  const readOnly = useWorkflowReadOnly();
  const modal = useModalHost();
  const edit = async (initial?: Entry) => {
    if (readOnly) return;
    const next = await modal.open(MappingDialog, {
      variables,
      initial,
      keys: Object.keys(values),
      stringsOnly,
    });
    if (!next) return;
    const entries = Object.entries(values);
    onChange(
      Object.fromEntries(initial ? entries.map((entry) => (entry[0] === initial[0] ? next : entry)) : [...entries, next]),
    );
  };
  return (
    <Section
      title={title}
      actions={
        readOnly ? undefined : (
          <button type="button" className={smallButton} onClick={() => void edit()}>
            <Plus className="size-3.5" />
            添加
          </button>
        )
      }
    >
      {Object.entries(values).map(([key, value]) => (
        <div className="flex items-center gap-1 rounded-lg bg-muted/60 p-1" key={key}>
          {readOnly ? (
            <div className="flex min-w-0 flex-1 items-center gap-2 px-1.5 py-1 text-left">
              <strong className="max-w-[42%] truncate font-medium">{key}</strong>
              <span className="min-w-0 truncate text-muted-foreground">
                {typeof value === "string" ? value : JSON.stringify(value)}
              </span>
            </div>
          ) : (
            <button
              type="button"
              onClick={() => void edit([key, value])}
              className="flex min-w-0 flex-1 items-center gap-2 px-1.5 py-1 text-left"
            >
              <strong className="max-w-[42%] truncate font-medium">{key}</strong>
              <span className="min-w-0 truncate text-muted-foreground">
                {typeof value === "string" ? value : JSON.stringify(value)}
              </span>
            </button>
          )}
          {!readOnly && (
            <button
              type="button"
              className={iconButton}
              aria-label={"删除参数 " + key}
              onClick={() =>
                onChange(Object.fromEntries(Object.entries(values).filter(([k]) => k !== key)))
              }
            >
              <X className="size-3.5" />
            </button>
          )}
        </div>
      ))}
    </Section>
  );
}
