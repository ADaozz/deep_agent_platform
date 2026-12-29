"use client";

import {
  AlertCircle,
  ChevronRight,
  Download,
  ExternalLink,
  FileText,
  KeyRound,
  Loader2,
  Paperclip,
  RefreshCw,
  RotateCcw,
  ShieldAlert,
  ShieldCheck,
  Terminal,
  Wrench,
  X,
} from "lucide-react";
import React, { useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import type { WorkflowDSL } from "@/lib/api";
import {
  parseIncomingAttachments,
  parseInteractionFields,
  parseUpstreamPreviewEntries,
  type RuntimeInteractionAttachment,
  type RuntimeInteractionKind,
  type UpstreamPreviewEntry,
  type WorkflowRuntimeInteraction,
} from "./runtimeInteraction";

export interface RuntimeReviewFormState {
  fieldValues: Record<string, string>;
  comment: string;
  attachments: RuntimeInteractionAttachment[];
  uploadingAttachment: boolean;
  validationError: string | null;
  invalidFieldKeys: ReadonlySet<string>;
  commentInvalid: boolean;
  onFieldChange: (key: string, value: string) => void;
  onCommentChange: (value: string) => void;
  onUploadFiles: (files: FileList | null) => Promise<void> | void;
  onRemoveAttachment: (fileId: string) => void;
  onSubmitReview: (
    approved: boolean,
    action: "approve" | "reject" | "skip",
  ) => Promise<void> | void;
}

export interface RuntimeInteractionRendererContext {
  interaction: WorkflowRuntimeInteraction;
  activeDsl: WorkflowDSL | null;
  busy: string | null;
  canSaveRecoveryToDraft: boolean;
  saveRecoveryToDraft: boolean;
  onSaveRecoveryToDraftChange: (checked: boolean) => void;
  review: RuntimeReviewFormState;
  onDownloadFile: (fileId: string, filename?: string) => Promise<void> | void;
  onRecoverCredential: (
    nodeId: string,
    pending: Record<string, unknown>,
    openWizard: boolean,
  ) => Promise<void> | void;
  onResumeFailed: (nodeId?: string) => Promise<void> | void;
  onInspectNodeExecution: (nodeId: string) => void;
}

export interface RuntimeInteractionRenderer {
  icon: React.ComponentType<{ className?: string }>;
  renderBody: (ctx: RuntimeInteractionRendererContext) => React.ReactNode;
  renderFooter: (ctx: RuntimeInteractionRendererContext) => React.ReactNode;
}

function SectionHeading({
  children,
  meta,
}: {
  children: React.ReactNode;
  meta?: React.ReactNode;
}) {
  return (
    <div className="mb-1.5 flex items-center justify-between gap-2">
      <h4 className="text-[11px] font-medium tracking-wide text-muted-foreground">{children}</h4>
      {meta}
    </div>
  );
}

function UpstreamPreviewSection({ entries }: { entries: UpstreamPreviewEntry[] }) {
  const totalKvRows = entries.reduce((sum, e) => sum + (e.kv?.length ?? 1), 0);
  const [expanded, setExpanded] = useState(totalKvRows <= 8);

  if (entries.length === 0) return null;

  return (
    <section data-testid="runtime-interaction-upstream">
      <div className="overflow-hidden rounded-md border border-border bg-background">
        <button
          type="button"
          aria-expanded={expanded}
          onClick={() => setExpanded((v) => !v)}
          className="flex w-full cursor-pointer items-center justify-between gap-2 px-3 py-2 text-left text-[11.5px] font-medium text-foreground/90 transition-colors duration-150 hover:bg-muted/50"
        >
          <span className="inline-flex items-center gap-1.5">
            <ChevronRight
              className={`size-3.5 text-muted-foreground transition-transform duration-150 motion-reduce:transition-none ${
                expanded ? "rotate-90" : ""
              }`}
            />
            <span>上游参考数据</span>
            <span className="font-mono text-[10.5px] font-normal tabular-nums text-muted-foreground">
              ({entries.length})
            </span>
          </span>
          <span className="text-[11px] font-normal text-muted-foreground">
            {expanded ? "收起" : "展开"}
          </span>
        </button>

        {expanded && (
          <div className="space-y-2.5 border-t border-border px-3 py-2.5">
            {entries.map((entry) => (
              <div key={entry.key} className="space-y-1">
                <div className="text-[10.5px] font-medium text-muted-foreground">{entry.label}</div>
                {entry.kv ? (
                  <dl className="divide-y divide-border/60 rounded-md border border-border/75 bg-card">
                    {entry.kv.map(([fk, fv]) => (
                      <div
                        key={fk}
                        className="grid grid-cols-[minmax(88px,124px)_1fr] gap-2.5 px-2.5 py-1.5 text-[11.5px]"
                      >
                        <dt className="truncate font-mono text-[11px] text-muted-foreground" title={fk}>
                          {fk}
                        </dt>
                        <dd className="min-w-0 break-words font-mono text-[11px] tabular-nums text-foreground">
                          {fv}
                        </dd>
                      </div>
                    ))}
                  </dl>
                ) : (
                  <pre className="max-h-40 overflow-y-auto whitespace-pre-wrap break-words rounded-md border border-border/75 bg-card p-2.5 font-mono text-[11px] leading-relaxed text-foreground/90">
                    {entry.text}
                  </pre>
                )}
              </div>
            ))}
          </div>
        )}
      </div>
    </section>
  );
}

function ApprovalOrHumanInputBody({ ctx }: { ctx: RuntimeInteractionRendererContext }) {
  const { interaction, activeDsl, busy, review, onDownloadFile } = ctx;
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const pending = interaction.rawPending;
  const prompt = typeof pending.prompt === "string" ? pending.prompt.trim() : "";
  const upstreamEntries = parseUpstreamPreviewEntries(pending.upstream_preview, activeDsl);
  const customFields = parseInteractionFields(pending);
  const incomingAttachments = parseIncomingAttachments(pending);
  const allowResponseAttachments = pending.allow_response_attachments !== false;
  const requireRejectReason = Boolean(pending.require_reason_on_reject);
  const hasAttachmentSection =
    incomingAttachments.length > 0 || allowResponseAttachments || review.attachments.length > 0;

  return (
    <div className="space-y-4">
      {/* 2. 审批说明 */}
      {prompt && (
        <section data-testid="runtime-interaction-prompt">
          <SectionHeading>审批说明</SectionHeading>
          <p className="whitespace-pre-wrap text-[12.5px] leading-relaxed text-foreground/90">
            {prompt}
          </p>
        </section>
      )}

      {/* 3. 上游参考数据 */}
      <UpstreamPreviewSection entries={upstreamEntries} />

      {/* 4. 动态表单 */}
      {customFields.length > 0 && (
        <section data-testid="runtime-interaction-fields" className="space-y-3">
          <SectionHeading>填写信息</SectionHeading>
          <div className="space-y-2.5">
            {customFields.map((field) => {
              const inputId = `runtime-field-${interaction.nodeRunId}-${field.key}`;
              const isInvalid = review.invalidFieldKeys.has(field.key);
              return (
                <div key={field.key} className="space-y-1.5">
                  <Label
                    htmlFor={inputId}
                    className="text-[11.5px] font-medium text-foreground/90"
                  >
                    <span>{field.label}</span>
                    {field.required && (
                      <span className="text-destructive" aria-hidden="true">
                        *
                      </span>
                    )}
                  </Label>
                  <Input
                    id={inputId}
                    type="text"
                    value={review.fieldValues[field.key] ?? ""}
                    aria-invalid={isInvalid || undefined}
                    onChange={(e) => review.onFieldChange(field.key, e.target.value)}
                    placeholder={field.placeholder}
                    className="h-8 rounded-md bg-background text-xs placeholder:text-muted-foreground/70 md:text-xs"
                  />
                </div>
              );
            })}
          </div>
        </section>
      )}

      {/* 5. 审批意见 */}
      <section data-testid="runtime-interaction-comment" className="space-y-1.5">
        <div className="flex items-center justify-between gap-2">
          <Label
            htmlFor={`runtime-comment-${interaction.nodeRunId}`}
            className="text-[11.5px] font-medium text-foreground/90"
          >
            审批意见
          </Label>
          <span className="text-[10.5px] text-muted-foreground">
            {requireRejectReason ? "拒绝时必填原因" : "可选"}
          </span>
        </div>
        <Textarea
          id={`runtime-comment-${interaction.nodeRunId}`}
          rows={3}
          value={review.comment}
          aria-invalid={review.commentInvalid || undefined}
          onChange={(e) => review.onCommentChange(e.target.value)}
          placeholder={
            requireRejectReason ? "填写审核意见（拒绝时必填原因）" : "填写审核意见或补充说明（可选）"
          }
          className="min-h-[76px] resize-y rounded-md bg-background text-xs leading-relaxed placeholder:text-muted-foreground/70 md:text-xs"
        />
      </section>

      {/* 6. 附件区域 */}
      {hasAttachmentSection && (
        <section data-testid="runtime-interaction-attachments" className="space-y-2.5">
          <SectionHeading>附件</SectionHeading>

          {incomingAttachments.length > 0 && (
            <div className="space-y-1.5" data-testid="workflow-review-incoming-attachments">
              <div className="text-[10.5px] text-muted-foreground">待审核附件</div>
              <div className="flex flex-wrap gap-1.5">
                {incomingAttachments.map((att) => (
                  <Button
                    key={att.fileId}
                    type="button"
                    variant="outline"
                    size="xs"
                    onClick={() => void onDownloadFile(att.fileId, att.filename)}
                    className="max-w-full rounded-md text-[11px] font-normal"
                  >
                    <Download className="size-3 shrink-0 text-muted-foreground" />
                    <span className="max-w-[210px] truncate">{att.filename}</span>
                  </Button>
                ))}
              </div>
            </div>
          )}

          {review.attachments.length > 0 && (
            <div className="space-y-1.5" data-testid="workflow-review-response-attachments">
              <div className="text-[10.5px] text-muted-foreground">已附回传文件</div>
              <div className="flex flex-wrap gap-1.5">
                {review.attachments.map((att) => (
                  <span
                    key={att.fileId}
                    className="inline-flex max-w-full items-center gap-1 rounded-md border border-border bg-background px-2 py-1 text-[11px] text-foreground"
                  >
                    <Paperclip className="size-3 shrink-0 text-muted-foreground" />
                    <span className="max-w-[190px] truncate">{att.filename}</span>
                    <button
                      type="button"
                      aria-label={`移除回传附件 ${att.filename}`}
                      onClick={() => review.onRemoveAttachment(att.fileId)}
                      className="cursor-pointer rounded p-0.5 text-muted-foreground transition-colors hover:text-destructive"
                    >
                      <X className="size-3" />
                    </button>
                  </span>
                ))}
              </div>
            </div>
          )}

          {allowResponseAttachments && (
            <div>
              <input
                ref={fileInputRef}
                type="file"
                multiple
                className="hidden"
                onChange={(e) => {
                  void review.onUploadFiles(e.target.files);
                  e.target.value = "";
                }}
              />
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={busy !== null || review.uploadingAttachment}
                onClick={() => fileInputRef.current?.click()}
                data-testid="runtime-interaction-upload-btn"
                className="h-7 rounded-md text-[11.5px] font-medium text-muted-foreground hover:text-foreground"
              >
                {review.uploadingAttachment ? (
                  <Loader2 className="size-3 animate-spin motion-reduce:animate-none" />
                ) : (
                  <Paperclip className="size-3" />
                )}
                {review.uploadingAttachment ? "上传中…" : "附带文件"}
              </Button>
            </div>
          )}
        </section>
      )}
    </div>
  );
}

function ApprovalOrHumanInputFooter({ ctx }: { ctx: RuntimeInteractionRendererContext }) {
  const { interaction, busy, review } = ctx;
  const pending = interaction.rawPending;
  const allowSkip = Boolean(pending.allow_skip);
  const onRejectContinue = String(pending.on_reject ?? "cancel") === "continue";
  const submitting = busy === "review";

  return (
    <div className="space-y-2.5">
      {review.validationError && (
        <div
          role="alert"
          data-testid="runtime-interaction-error"
          className="flex items-start gap-1.5 rounded-md border border-destructive/35 bg-background px-2.5 py-1.5 text-[11px] leading-snug text-destructive"
        >
          <AlertCircle className="mt-0.5 size-3.5 shrink-0" />
          <span>{review.validationError}</span>
        </div>
      )}

      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="text-[11px] text-muted-foreground">
          {onRejectContinue ? "拒绝后继续执行后续分支" : "拒绝将终止本次运行"}
        </span>

        <div className="flex items-center gap-2">
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={busy !== null}
            data-testid="runtime-interaction-reject-btn"
            onClick={() => void review.onSubmitReview(false, "reject")}
            className="h-8 rounded-md px-3 text-xs font-medium text-foreground hover:border-destructive/45 hover:bg-destructive/5 hover:text-destructive"
          >
            拒绝
          </Button>
          {allowSkip && (
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={busy !== null}
              data-testid="runtime-interaction-skip-btn"
              onClick={() => void review.onSubmitReview(true, "skip")}
              className="h-8 rounded-md px-3 text-xs font-medium"
            >
              跳过
            </Button>
          )}
          <Button
            type="button"
            variant="default"
            size="sm"
            disabled={busy !== null}
            data-testid="runtime-interaction-approve-btn"
            onClick={() => void review.onSubmitReview(true, "approve")}
            className="h-8 rounded-md px-3.5 text-xs font-medium"
          >
            {submitting && <Loader2 className="size-3 animate-spin motion-reduce:animate-none" />}
            确认通过
          </Button>
        </div>
      </div>
    </div>
  );
}

function CredentialRecoveryBody({ ctx }: { ctx: RuntimeInteractionRendererContext }) {
  const {
    interaction,
    canSaveRecoveryToDraft,
    saveRecoveryToDraft,
    onSaveRecoveryToDraftChange,
  } = ctx;
  const pending = interaction.rawPending;
  const message = String(
    pending.message ||
      "该节点缺少可用凭证或登录态已过期，更新凭证并通过测试后将原地续跑，无需重跑上游已完成节点。",
  );
  const loginUrl = pending.login_url ? String(pending.login_url) : null;
  const domains = Array.isArray(pending.allowed_domains)
    ? (pending.allowed_domains as unknown[]).map((d) => String(d)).filter(Boolean)
    : [];

  const metaRows: Array<[string, string]> = [];
  if (pending.connector_name) metaRows.push(["连接器", String(pending.connector_name)]);
  if (pending.transport) {
    metaRows.push([
      "认证方式",
      String(pending.transport) === "http_session" ? "Chrome 登录态" : "HTTP 凭证",
    ]);
  }
  if (pending.target_url) metaRows.push(["请求地址", String(pending.target_url)]);
  if (pending.status_code) metaRows.push(["响应状态", `HTTP ${String(pending.status_code)}`]);
  if (domains.length > 0) metaRows.push(["允许域名", domains.join(", ")]);

  return (
    <div className="space-y-4">
      <section data-testid="runtime-interaction-prompt">
        <SectionHeading>诊断说明</SectionHeading>
        <p className="whitespace-pre-wrap text-[12.5px] leading-relaxed text-foreground/90">
          {message}
        </p>
      </section>

      {metaRows.length > 0 && (
        <section>
          <SectionHeading>连接上下文</SectionHeading>
          <dl className="divide-y divide-border/60 rounded-md border border-border bg-background">
            {metaRows.map(([k, v]) => (
              <div
                key={k}
                className="grid grid-cols-[88px_1fr] gap-2.5 px-2.5 py-1.5 text-[11.5px]"
              >
                <dt className="text-muted-foreground">{k}</dt>
                <dd className="min-w-0 break-all font-mono text-[11px] text-foreground">{v}</dd>
              </div>
            ))}
          </dl>
        </section>
      )}

      {loginUrl && (
        <section>
          <a
            href={loginUrl}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex h-8 items-center gap-1.5 rounded-md border border-border bg-background px-3 text-xs font-medium text-foreground transition-colors duration-150 hover:bg-muted"
          >
            <span>前往站点登录</span>
            <ExternalLink className="size-3.5 text-muted-foreground" />
          </a>
        </section>
      )}

      {canSaveRecoveryToDraft && (
        <section className="flex items-center gap-2 rounded-md border border-border bg-background px-3 py-2">
          <Checkbox
            id={`runtime-save-draft-${interaction.nodeRunId}`}
            checked={saveRecoveryToDraft}
            onCheckedChange={(checked) => onSaveRecoveryToDraftChange(Boolean(checked))}
          />
          <Label
            htmlFor={`runtime-save-draft-${interaction.nodeRunId}`}
            className="cursor-pointer text-xs font-normal text-foreground/90"
          >
            同时更新到草稿默认凭证
          </Label>
        </section>
      )}
    </div>
  );
}

function CredentialRecoveryFooter({ ctx }: { ctx: RuntimeInteractionRendererContext }) {
  const { interaction, busy, onRecoverCredential } = ctx;
  const pending = interaction.rawPending;
  const isBrowser = String(pending.transport || "") === "http_session";
  const hasConnectorId = Boolean(pending.connector_id);

  return (
    <div className="flex flex-wrap items-center justify-end gap-2">
      {hasConnectorId && (
        <Button
          type="button"
          variant="outline"
          size="sm"
          disabled={busy !== null}
          data-testid="runtime-interaction-recheck-credential-btn"
          onClick={() => void onRecoverCredential(interaction.nodeId, pending, false)}
          className="h-8 rounded-md px-3 text-xs font-medium"
        >
          直接校验续跑
        </Button>
      )}
      <Button
        type="button"
        variant="default"
        size="sm"
        disabled={busy !== null}
        data-testid="runtime-interaction-recover-credential-btn"
        onClick={() => void onRecoverCredential(interaction.nodeId, pending, true)}
        className="h-8 rounded-md px-3.5 text-xs font-medium"
      >
        {busy === "recover" ? (
          <Loader2 className="size-3.5 animate-spin motion-reduce:animate-none" />
        ) : (
          <RefreshCw className="size-3.5" />
        )}
        {isBrowser ? "刷新 Chrome 登录态并续跑" : "添加 / 更新凭证并续跑"}
      </Button>
    </div>
  );
}

function ErrorRecoveryBody({ ctx }: { ctx: RuntimeInteractionRendererContext }) {
  const { interaction } = ctx;
  const logs = interaction.nodeRun.logs ?? [];
  const recentLogs = logs.slice(-8);

  return (
    <div className="space-y-4">
      <section data-testid="runtime-interaction-error-summary">
        <SectionHeading>异常原因</SectionHeading>
        <div className="rounded-md border border-destructive/35 bg-background px-3 py-2.5 text-xs leading-relaxed text-destructive">
          {interaction.summary}
        </div>
      </section>

      {recentLogs.length > 0 && (
        <section>
          <SectionHeading
            meta={
              <span className="font-mono text-[10.5px] tabular-nums text-muted-foreground">
                最近 {recentLogs.length} 条
              </span>
            }
          >
            关键执行日志
          </SectionHeading>
          <div className="max-h-56 space-y-1 overflow-y-auto rounded-md border border-border bg-background p-2.5 font-mono text-[11px]">
            {recentLogs.map((entry, idx) => (
              <div
                key={`${entry.ts}-${idx}`}
                className={`leading-relaxed break-words ${
                  entry.level === "error"
                    ? "text-destructive"
                    : entry.level === "warn"
                      ? "text-amber-700 dark:text-amber-400"
                      : "text-foreground/85"
                }`}
              >
                <span className="mr-1.5 text-muted-foreground">
                  {entry.ts ? entry.ts.slice(11, 19) : "--:--:--"}
                </span>
                <span>{entry.message}</span>
              </div>
            ))}
          </div>
        </section>
      )}
    </div>
  );
}

function ErrorRecoveryFooter({ ctx }: { ctx: RuntimeInteractionRendererContext }) {
  const { interaction, busy, onInspectNodeExecution, onResumeFailed } = ctx;
  const retrying = busy === "resume";

  return (
    <div className="flex items-center justify-end gap-2">
      <Button
        type="button"
        variant="outline"
        size="sm"
        onClick={() => onInspectNodeExecution(interaction.nodeId)}
        className="h-8 rounded-md px-3 text-xs font-medium"
      >
        <Terminal className="size-3.5" />
        查看完整日志
      </Button>
      <Button
        type="button"
        variant="default"
        size="sm"
        disabled={busy !== null}
        data-testid="runtime-interaction-retry-node-btn"
        onClick={() => void onResumeFailed(interaction.nodeId)}
        className="h-8 rounded-md px-3.5 text-xs font-medium"
      >
        {retrying ? (
          <Loader2 className="size-3.5 animate-spin motion-reduce:animate-none" />
        ) : (
          <RotateCcw className="size-3.5" />
        )}
        重试该节点
      </Button>
    </div>
  );
}

const approvalRenderer: RuntimeInteractionRenderer = {
  icon: ShieldCheck,
  renderBody: (ctx) => <ApprovalOrHumanInputBody ctx={ctx} />,
  renderFooter: (ctx) => <ApprovalOrHumanInputFooter ctx={ctx} />,
};

export const RUNTIME_INTERACTION_RENDERERS: Record<
  RuntimeInteractionKind,
  RuntimeInteractionRenderer
> = {
  approval: approvalRenderer,
  human_input: approvalRenderer,
  credential_recovery: {
    icon: KeyRound,
    renderBody: (ctx) => <CredentialRecoveryBody ctx={ctx} />,
    renderFooter: (ctx) => <CredentialRecoveryFooter ctx={ctx} />,
  },
  error_recovery: {
    icon: AlertCircle,
    renderBody: (ctx) => <ErrorRecoveryBody ctx={ctx} />,
    renderFooter: (ctx) => <ErrorRecoveryFooter ctx={ctx} />,
  },
  // Extensible built-in slots reusing the exact same 3-part runtime panel shell:
  tool_authorization: {
    icon: Wrench,
    renderBody: (ctx) => <ApprovalOrHumanInputBody ctx={ctx} />,
    renderFooter: (ctx) => <ApprovalOrHumanInputFooter ctx={ctx} />,
  },
  file_confirmation: {
    icon: FileText,
    renderBody: (ctx) => <ApprovalOrHumanInputBody ctx={ctx} />,
    renderFooter: (ctx) => <ApprovalOrHumanInputFooter ctx={ctx} />,
  },
  sensitive_action: {
    icon: ShieldAlert,
    renderBody: (ctx) => <ApprovalOrHumanInputBody ctx={ctx} />,
    renderFooter: (ctx) => <ApprovalOrHumanInputFooter ctx={ctx} />,
  },
};
