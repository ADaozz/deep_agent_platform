"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertCircle,
  Check,
  Code2,
  Copy,
  KeyRound,
  Loader2,
  Paperclip,
  Plus,
  Shield,
  Trash2,
  Upload,
} from "lucide-react";
import React, { useMemo, useState } from "react";
import type { ModalComponentProps } from "@/components/modal/ModalHost";
import { SelectMenu } from "@/components/ui/select-menu";
import {
  type AuthSession,
  type WorkflowApiKeyItem,
  type WorkflowDSL,
  type WorkflowVersionContractSchema,
  type WorkflowVersionItem,
  workflowsApi,
} from "@/lib/api";
import { fieldClass } from "./WorkflowFields";

function shortHashOf(ver: Pick<WorkflowVersionItem, "dsl_hash" | "short_hash">): string {
  return ver.short_hash || (ver.dsl_hash || "").slice(0, 12);
}

function versionRefOf(ver: Pick<WorkflowVersionItem, "version_num" | "dsl_hash" | "short_hash" | "version_ref">): string {
  return ver.version_ref || `v${ver.version_num}-${shortHashOf(ver)}`;
}

function endpointPathOf(ver: WorkflowVersionItem): string {
  return ver.endpoint_path || `/api/v1/workflows/${ver.workflow_id}/versions/${versionRefOf(ver)}/invoke`;
}

function resolveApiBaseOrigin(): string {
  if (typeof window === "undefined") return "http://127.0.0.1:28000";
  const envBase = process.env.NEXT_PUBLIC_API_BASE_URL?.trim();
  if (envBase && envBase.startsWith("http")) return envBase.replace(/\/+$/, "");
  return window.location.origin;
}

function CopyButton({ text, label = "复制", testId }: { text: string; label?: string; testId?: string }) {
  const [copied, setCopied] = useState(false);
  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      // Fallback ignored in headless environments without clipboard permission
    }
  };
  return (
    <button
      type="button"
      data-testid={testId}
      onClick={() => void handleCopy()}
      className="inline-flex shrink-0 cursor-pointer items-center gap-1 rounded-md border border-border bg-background px-2 py-1 text-[11px] font-medium text-foreground transition-colors hover:bg-muted"
    >
      {copied ? <Check className="size-3 text-emerald-600 dark:text-emerald-400" /> : <Copy className="size-3 text-muted-foreground" />}
      <span>{copied ? "已复制" : label}</span>
    </button>
  );
}

export function WorkflowPublishConfirmModal({
  dsl,
  nextVersionNum,
  resolve,
  dismiss,
}: {
  dsl: WorkflowDSL;
  nextVersionNum: number;
} & ModalComponentProps<{ name: string }>) {
  const [versionName, setVersionName] = useState("");

  const inputCount = Object.keys(dsl.inputs ?? {}).length;
  const inputFmt = (dsl.input_contract?.format ?? "json").toUpperCase();
  const inputCarryFiles = Boolean(dsl.input_contract?.carry_files);

  const outputNodes = dsl.nodes.filter((n) => n.type === "output");
  const primaryOutput = outputNodes[outputNodes.length - 1];
  const outputCount = Object.keys(primaryOutput?.output_fields ?? {}).length;
  const outputFmt = (primaryOutput?.output_contract?.format ?? "json").toUpperCase();
  const outputCarryFiles = Boolean(primaryOutput?.output_contract?.carry_files);

  const maskingNodes = dsl.nodes.filter((n) => n.masking_policy?.enabled);
  const reviewNodes = dsl.nodes.filter((n) => n.type === "human_review");

  return (
    <form
      data-testid="workflow-publish-confirm-modal"
      className="space-y-4 text-xs"
      onSubmit={(e) => {
        e.preventDefault();
        resolve({ name: versionName.trim() });
      }}
    >
      <div className="pr-6">
        <div className="flex items-center gap-2">
          <h3 className="text-sm font-semibold text-foreground">发布固定版本</h3>
          <span className="rounded-md border border-border bg-muted/60 px-1.5 py-0.5 font-mono text-[11px] font-medium tabular-nums text-foreground">
            v{nextVersionNum}
          </span>
        </div>
        <p className="mt-1 text-[11px] text-muted-foreground">
          发布后将生成不可变快照与带版本号和 SHA-256 哈希的固定调用接口，确保业务系统后端入参出参契约稳定。
        </p>
      </div>

      <label className="block space-y-1">
        <span className="text-[11px] font-medium text-foreground">版本名称（可选）</span>
        <input
          type="text"
          autoFocus
          maxLength={120}
          data-testid="publish-version-name-input"
          placeholder={`例如：逐级审批正式版 v${nextVersionNum}`}
          value={versionName}
          onChange={(e) => setVersionName(e.target.value)}
          className={fieldClass}
        />
      </label>

      <div className="space-y-2 rounded-xl border border-border/80 bg-muted/25 p-3">
        <div className="text-[11px] font-medium text-foreground">本次固化的接口契约摘要</div>
        <div className="grid grid-cols-2 gap-2 text-[11px]">
          <div className="rounded-lg border border-border/70 bg-background px-2.5 py-2">
            <div className="text-[10px] text-muted-foreground">输入协议</div>
            <div className="mt-0.5 flex items-center gap-1.5 font-mono font-medium text-foreground">
              <span>{inputFmt}</span>
              <span className="text-muted-foreground">·</span>
              <span>{inputCount} 字段</span>
            </div>
            <div className="mt-0.5 text-[10px] text-muted-foreground">
              {inputCarryFiles ? `携带文件 (${dsl.input_contract?.file_transfer_mode ?? "multipart"})` : "不携带文件"}
            </div>
          </div>

          <div className="rounded-lg border border-border/70 bg-background px-2.5 py-2">
            <div className="text-[10px] text-muted-foreground">输出协议</div>
            <div className="mt-0.5 flex items-center gap-1.5 font-mono font-medium text-foreground">
              <span>{outputFmt}</span>
              <span className="text-muted-foreground">·</span>
              <span>{outputCount > 0 ? `${outputCount} 字段` : "默认文本"}</span>
            </div>
            <div className="mt-0.5 text-[10px] text-muted-foreground">
              {outputCarryFiles ? `携带文件 (${primaryOutput?.output_contract?.file_transfer_mode ?? "file_id"})` : "不携带文件"}
            </div>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2 pt-1 text-[10.5px] text-muted-foreground">
          <span>共 {dsl.nodes.length} 个节点</span>
          {reviewNodes.length > 0 && (
            <span className="rounded border border-border/75 bg-background px-1.5 py-0.5 text-foreground/85">
              含 {reviewNodes.length} 个审批节点（遇挂起自动返回 202）
            </span>
          )}
          {maskingNodes.length > 0 && (
            <span className="inline-flex items-center gap-1 rounded border border-border/75 bg-background px-1.5 py-0.5 text-foreground/85">
              <Shield className="size-3" /> {maskingNodes.length} 个节点已启用脱敏
            </span>
          )}
        </div>
      </div>

      <div className="flex items-center justify-end gap-2 pt-1">
        <button
          type="button"
          onClick={dismiss}
          className="cursor-pointer rounded-lg border border-border px-3 py-1.5 text-xs text-muted-foreground hover:bg-muted hover:text-foreground"
        >
          取消
        </button>
        <button
          type="submit"
          data-testid="publish-confirm-submit-btn"
          className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg bg-foreground px-3.5 py-1.5 text-xs font-medium text-background hover:opacity-90"
        >
          <Upload className="size-3.5" />
          发布并生成接口
        </button>
      </div>
    </form>
  );
}

function buildSnippets(
  fullUrl: string,
  schema: WorkflowVersionContractSchema | undefined,
  apiKeyPlaceholder: string,
): { curl: string; python: string; java: string } {
  const inFmt = schema?.input_contract?.format ?? "json";
  const carryFiles = Boolean(schema?.input_contract?.carry_files);
  const fileMode = schema?.input_contract?.file_transfer_mode ?? "multipart";
  const sampleReq = schema?.sample_request || (inFmt === "xml" ? "<request />" : "{}");
  const ctype = inFmt === "xml" ? "application/xml" : "application/json";

  if (carryFiles && fileMode === "multipart") {
    const escapedSample = sampleReq.replace(/'/g, "'\\''");
    return {
      curl: `curl -X POST "${fullUrl}?mode=sync&wait_seconds=30" \\
  -H "X-Workflow-Api-Key: ${apiKeyPlaceholder}" \\
  -F 'payload=${escapedSample}' \\
  -F "files=@/path/to/attachment.pdf"`,
      python: `import requests

url = "${fullUrl}"
headers = {"X-Workflow-Api-Key": "${apiKeyPlaceholder}"}
payload = '''${sampleReq}'''

with open("attachment.pdf", "rb") as f:
    resp = requests.post(
        url,
        params={"mode": "sync", "wait_seconds": 30},
        headers=headers,
        data={"payload": payload},
        files={"files": ("attachment.pdf", f, "application/pdf")},
        timeout=35,
    )
print(resp.status_code, resp.text)`,
      java: `// Spring RestTemplate / WebClient (Multipart)
MultiValueMap<String, Object> body = new LinkedMultiValueMap<>();
body.add("payload", ${JSON.stringify(sampleReq)});
body.add("files", new FileSystemResource("/path/to/attachment.pdf"));

HttpHeaders headers = new HttpHeaders();
headers.set("X-Workflow-Api-Key", "${apiKeyPlaceholder}");
headers.setContentType(MediaType.MULTIPART_FORM_DATA);

ResponseEntity<String> resp = restTemplate.postForEntity(
    "${fullUrl}?mode=sync&wait_seconds=30",
    new HttpEntity<>(body, headers),
    String.class
);`,
    };
  }

  const taskCompleteUrl = fullUrl.replace(/\/invoke$/, "/tasks/{task_id}/complete");
  return {
    curl: `curl -X POST "${fullUrl}?mode=sync&wait_seconds=8" \\
  -H "X-Workflow-Api-Key: ${apiKeyPlaceholder}" \\
  -H "Idempotency-Key: req-unique-001" \\
  -H "X-Business-Key: OA-2026-0001" \\
  -H "Content-Type: ${ctype}" \\
  -d '${sampleReq.replace(/'/g, "'\\''")}'`,
    python: `import requests

url = "${fullUrl}"
headers = {
    "X-Workflow-Api-Key": "${apiKeyPlaceholder}",
    "Idempotency-Key": "req-unique-001",
    "X-Business-Key": "OA-2026-0001",
    "Content-Type": "${ctype}",
}
body = '''${sampleReq}'''

resp = requests.post(url, params={"mode": "sync", "wait_seconds": 8}, headers=headers, data=body.encode("utf-8"), timeout=15)
# 200: 已完成; 202: 挂起等待审批，返回 status_text / next_tasks / commands
print(resp.status_code, resp.text)`,
    java: `// Java 8 + Spring Boot 2（零回调、零 SDK、零反射）
HttpHeaders headers = new HttpHeaders();
headers.set("X-Workflow-Api-Key", "${apiKeyPlaceholder}");
headers.set("Idempotency-Key", "req-" + orderId);
headers.set("X-Business-Key", orderId);
headers.set("Content-Type", "${ctype}");

String payload = ${JSON.stringify(sampleReq)};
ResponseEntity<Map> resp = restTemplate.postForEntity(
    "${fullUrl}?mode=sync&wait_seconds=8",
    new HttpEntity<>(payload, headers),
    Map.class
);
// 200 => COMPLETED, 202 => WAITING_APPROVAL (直接读取 status_text / next_tasks / commands)

// OA 审批后同步推进（传外部脱敏审批人标识，本平台不存通讯录）:
headers.set("X-External-Actor-Id", currentUser.getEmpNo());
headers.set("X-External-Actor-Label", currentUser.getName());
ResponseEntity<Map> next = restTemplate.postForEntity(
    "${taskCompleteUrl}?mode=sync&wait_seconds=8".replace("{task_id}", taskId),
    new HttpEntity<>("{\\"action\\":\\"approve\\",\\"comment\\":\\"同意\\"}", headers),
    Map.class
);`,
  };
}

export function WorkflowApiIntegrationModal({
  session,
  workflowId,
  version,
  canManageKeys = true,
  justPublished = false,
  dismiss,
}: {
  session: AuthSession;
  workflowId: string;
  version: WorkflowVersionItem;
  canManageKeys?: boolean;
  justPublished?: boolean;
} & ModalComponentProps<void>) {
  const queryClient = useQueryClient();
  const [activeTab, setActiveTab] = useState<"contract" | "snippets" | "keys">("contract");
  const [snippetLang, setSnippetLang] = useState<"curl" | "python" | "java">("curl");

  // API key creation state
  const [keyName, setKeyName] = useState(`v${version.version_num} 后端接入密钥`);
  const [pinToVersion, setPinToVersion] = useState(true);
  const [expiresDays, setExpiresDays] = useState<string>("");
  const [creatingKey, setCreatingKey] = useState(false);
  const [revokingId, setRevokingId] = useState<string | null>(null);
  const [createdKeySecret, setCreatedKeySecret] = useState<string | null>(null);
  const [keyError, setKeyError] = useState<string | null>(null);

  const versionRef = versionRefOf(version);
  const shortHash = shortHashOf(version);
  const endpointPath = endpointPathOf(version);
  const baseOrigin = resolveApiBaseOrigin();
  const fullUrl = `${baseOrigin}${endpointPath}`;

  const schemaQuery = useQuery({
    queryKey: ["workflow-version-schema", session.tenantId, workflowId, session.principalId, versionRef],
    queryFn: ({ signal }) => workflowsApi(session).getVersionSchema(workflowId, versionRef, signal),
  });

  const keysQuery = useQuery({
    queryKey: ["workflow-api-keys", session.tenantId, workflowId, session.principalId],
    queryFn: ({ signal }) => workflowsApi(session).listApiKeys(workflowId, signal),
  });

  // Never inject live plaintext secrets into copyable snippets; always use a safe placeholder.
  const snippets = useMemo(
    () => buildSnippets(fullUrl, schemaQuery.data, "dap_wf_YOUR_API_KEY"),
    [fullUrl, schemaQuery.data],
  );

  const handleCreateKey = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!keyName.trim()) {
      setKeyError("请填写密钥名称");
      return;
    }
    setCreatingKey(true);
    setKeyError(null);
    try {
      const created = await workflowsApi(session).createApiKey(workflowId, {
        name: keyName.trim(),
        pinned_version_id: pinToVersion ? version.version_id : null,
        expires_in_days: expiresDays ? Number(expiresDays) : null,
      });
      setCreatedKeySecret(created.api_key ?? null);
      setKeyName("");
      await queryClient.invalidateQueries({ queryKey: ["workflow-api-keys", session.tenantId, workflowId] });
    } catch (err) {
      setKeyError(err instanceof Error ? err.message : "创建 API Key 失败");
    } finally {
      setCreatingKey(false);
    }
  };

  const handleRevokeKey = async (item: WorkflowApiKeyItem) => {
    setRevokingId(item.api_key_id);
    setKeyError(null);
    try {
      await workflowsApi(session).revokeApiKey(workflowId, item.api_key_id);
      await queryClient.invalidateQueries({ queryKey: ["workflow-api-keys", session.tenantId, workflowId] });
    } catch (err) {
      setKeyError(err instanceof Error ? err.message : "吊销 API Key 失败");
    } finally {
      setRevokingId(null);
    }
  };

  const schema = schemaQuery.data;
  const activeKeys = keysQuery.data ?? [];

  return (
    <div
      data-testid="workflow-api-integration-modal"
      className="flex max-h-[84vh] flex-col gap-3.5 text-xs"
    >
      {/* Header */}
      <div className="border-b border-border/75 pb-3 pr-7">
        <div className="flex flex-wrap items-center gap-2">
          <Code2 className="size-4 text-foreground/80" />
          <h3 className="text-sm font-semibold text-foreground">
            {justPublished ? "固定版本已发布 · 业务系统 API 接入" : "固定版本业务 API 接入"}
          </h3>
          <span className="rounded-md border border-border bg-muted/60 px-1.5 py-0.5 font-mono text-[11px] font-medium tabular-nums">
            v{version.version_num}
          </span>
          <span
            title={`完整 SHA-256：${version.dsl_hash}`}
            data-testid="api-modal-version-hash"
            className="rounded-md border border-border/75 bg-background px-1.5 py-0.5 font-mono text-[10.5px] text-muted-foreground"
          >
            #{shortHash}
          </span>
          {version.name?.trim() && (
            <span className="truncate text-[11px] text-muted-foreground">{version.name.trim()}</span>
          )}
        </div>
        <p className="mt-1 text-[11px] text-muted-foreground">
          此接口强校验版本号与 DSL 哈希，发布后入参出参契约永久锁定，可直接嵌入业务系统后端代码。
        </p>
      </div>

      {/* Fixed Version Endpoint Card */}
      <div className="space-y-2 rounded-xl border border-border/80 bg-muted/25 p-3">
        <div className="flex items-center justify-between gap-2">
          <span className="text-[11px] font-medium text-foreground">固定版本调用地址（Invoke Endpoint）</span>
          <span className="font-mono text-[10px] text-muted-foreground">
            {schema ? `${schema.input_contract.format.toUpperCase()} → ${schema.output_contract.format.toUpperCase()}` : ""}
          </span>
        </div>
        <div className="flex items-center gap-2">
          <span className="shrink-0 rounded-md bg-foreground px-2 py-1 font-mono text-[10.5px] font-semibold text-background">
            POST
          </span>
          <input
            type="text"
            readOnly
            data-testid="api-modal-endpoint-url"
            value={fullUrl}
            className={`${fieldClass} h-8 min-w-0 flex-1 bg-background font-mono text-[11px]`}
          />
          <CopyButton text={fullUrl} testId="api-modal-copy-url-btn" />
        </div>
        {schema && (
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1 pt-0.5 font-mono text-[10px] text-muted-foreground">
            <span>查询状态：GET {schema.run_status_path}</span>
            <span>回传审批：POST {schema.review_respond_path}</span>
          </div>
        )}
      </div>

      {/* Navigation Tabs */}
      <div className="flex items-center gap-1 border-b border-border/75 pb-2">
        {(
          [
            ["contract", "报文契约与示例"],
            ["snippets", "后端接入代码"],
            ["keys", `API Key (${activeKeys.filter((k) => !k.revoked_at).length})`],
          ] as const
        ).map(([id, label]) => (
          <button
            key={id}
            type="button"
            data-testid={`api-modal-tab-${id}`}
            onClick={() => setActiveTab(id)}
            className={`cursor-pointer rounded-lg px-2.5 py-1 text-[11.5px] font-medium transition-colors ${
              activeTab === id
                ? "bg-foreground text-background"
                : "text-muted-foreground hover:bg-muted hover:text-foreground"
            }`}
          >
            {label}
          </button>
        ))}
      </div>

      {/* Scrollable Body */}
      <div className="min-h-0 flex-1 overflow-y-auto pr-0.5">
        {activeTab === "contract" && (
          <div className="space-y-3">
            {schemaQuery.isLoading ? (
              <div className="flex items-center gap-2 py-8 text-muted-foreground">
                <Loader2 className="size-4 animate-spin" /> 正在加载固定版本契约…
              </div>
            ) : schemaQuery.error ? (
              <div className="flex items-center gap-2 rounded-lg border border-destructive/30 bg-destructive/5 p-3 text-destructive">
                <AlertCircle className="size-4 shrink-0" />
                <span>{(schemaQuery.error as Error).message}</span>
              </div>
            ) : schema ? (
              <>
                {/* Input & Output field summaries */}
                <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
                  <div className="space-y-2 rounded-xl border border-border/80 bg-background p-3">
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-medium text-foreground">入参契约 ({schema.input_contract.format.toUpperCase()})</span>
                      {schema.input_contract.carry_files && (
                        <span className="inline-flex items-center gap-1 rounded bg-muted px-1.5 py-0.5 text-[10px] text-foreground">
                          <Paperclip className="size-3" /> {schema.input_contract.file_transfer_mode}
                        </span>
                      )}
                    </div>
                    {Object.keys(schema.inputs).length === 0 ? (
                      <p className="text-[11px] text-muted-foreground">无显式输入字段</p>
                    ) : (
                      <div className="space-y-1">
                        {Object.entries(schema.inputs).map(([k, spec]) => (
                          <div key={k} className="flex items-center justify-between gap-2 rounded bg-muted/40 px-2 py-1 text-[11px]">
                            <span className="font-mono font-medium text-foreground">
                              {k}
                              {spec.required && <span className="ml-0.5 text-destructive">*</span>}
                            </span>
                            <span className="font-mono text-[10px] text-muted-foreground">{spec.type ?? "string"}</span>
                          </div>
                        ))}
                      </div>
                    )}
                    <div className="pt-1">
                      <div className="mb-1 flex items-center justify-between text-[10.5px] text-muted-foreground">
                        <span>请求体样例</span>
                        <CopyButton text={schema.sample_request} label="复制样例" />
                      </div>
                      <pre className="max-h-40 overflow-auto rounded-lg border border-border/70 bg-muted/30 p-2 font-mono text-[10.5px] text-foreground">
                        {schema.sample_request}
                      </pre>
                    </div>
                  </div>

                  <div className="space-y-2 rounded-xl border border-border/80 bg-background p-3">
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-medium text-foreground">出参契约 ({schema.output_contract.format.toUpperCase()})</span>
                      {schema.output_contract.carry_files && (
                        <span className="inline-flex items-center gap-1 rounded bg-muted px-1.5 py-0.5 text-[10px] text-foreground">
                          <Paperclip className="size-3" /> {schema.output_contract.file_transfer_mode}
                        </span>
                      )}
                    </div>
                    {Object.keys(schema.output_fields).length === 0 ? (
                      <p className="text-[11px] text-muted-foreground">未配置结构化输出字段，默认返回 data.output</p>
                    ) : (
                      <div className="space-y-1">
                        {Object.entries(schema.output_fields).map(([k, spec]) => (
                          <div key={k} className="flex items-center justify-between gap-2 rounded bg-muted/40 px-2 py-1 text-[11px]">
                            <span className="font-mono font-medium text-foreground">
                              {k}
                              {spec.required !== false && <span className="ml-0.5 text-destructive">*</span>}
                            </span>
                            <span className="font-mono text-[10px] text-muted-foreground">{spec.type ?? "string"}</span>
                          </div>
                        ))}
                      </div>
                    )}
                    <div className="pt-1">
                      <div className="mb-1 flex items-center justify-between text-[10.5px] text-muted-foreground">
                        <span>响应体样例</span>
                        <CopyButton text={schema.sample_response} label="复制样例" />
                      </div>
                      <pre className="max-h-40 overflow-auto rounded-lg border border-border/70 bg-muted/30 p-2 font-mono text-[10.5px] text-foreground">
                        {schema.sample_response}
                      </pre>
                    </div>
                  </div>
                </div>

                {schema.masking_nodes.length > 0 && (
                  <div className="rounded-xl border border-border/80 bg-muted/20 p-2.5">
                    <div className="flex items-center gap-1.5 font-medium text-foreground">
                      <Shield className="size-3.5 text-muted-foreground" />
                      已启用节点级数据脱敏（{schema.masking_nodes.length} 个节点）
                    </div>
                    <div className="mt-1.5 flex flex-wrap gap-1.5">
                      {schema.masking_nodes.map((mn) => (
                        <span
                          key={mn.node_id}
                          className="rounded-md border border-border/75 bg-background px-2 py-0.5 text-[10.5px] text-foreground/85"
                        >
                          {mn.title} · {mn.apply_to.join("/")}
                        </span>
                      ))}
                    </div>
                  </div>
                )}
              </>
            ) : null}
          </div>
        )}

        {activeTab === "snippets" && (
          <div className="space-y-2.5">
            <div className="flex items-center justify-between gap-2">
              <div className="inline-flex rounded-lg border border-border/80 bg-muted/30 p-0.5">
                {(
                  [
                    ["curl", "cURL"],
                    ["python", "Python"],
                    ["java", "Java (Spring)"],
                  ] as const
                ).map(([lang, label]) => (
                  <button
                    key={lang}
                    type="button"
                    onClick={() => setSnippetLang(lang)}
                    className={`cursor-pointer rounded-md px-2.5 py-1 text-[11px] font-medium transition-colors ${
                      snippetLang === lang
                        ? "bg-background text-foreground shadow-2xs"
                        : "text-muted-foreground hover:text-foreground"
                    }`}
                  >
                    {label}
                  </button>
                ))}
              </div>
              <CopyButton text={snippets[snippetLang]} label="复制代码" testId="api-modal-copy-snippet-btn" />
            </div>
            <pre className="max-h-72 overflow-auto rounded-xl border border-border/80 bg-muted/30 p-3 font-mono text-[11px] leading-relaxed text-foreground">
              {snippets[snippetLang]}
            </pre>
            <p className="text-[11px] text-muted-foreground">
              提示：若流程包含人工审批节点（如逐级审批），首次调用遇到审批挂起时会立即返回 HTTP 202 与 <code className="font-mono">run_id</code>，随后可通过查询接口轮询或回传审批接口推进流程。
            </p>
          </div>
        )}

        {activeTab === "keys" && (
          <div className="space-y-3" data-testid="api-modal-keys-pane">
            {createdKeySecret && (
              <div
                data-testid="api-key-created-secret-banner"
                className="space-y-1.5 rounded-xl border border-foreground/30 bg-muted/40 p-3"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-medium text-foreground">新 API Key 已生成（仅展示一次，请立即保存）</span>
                  <CopyButton text={createdKeySecret} label="复制密钥" testId="api-key-copy-secret-btn" />
                </div>
                <div className="break-all rounded-lg border border-border bg-background px-2.5 py-1.5 font-mono text-[11px] text-foreground">
                  {createdKeySecret}
                </div>
              </div>
            )}

            {canManageKeys && (
              <form onSubmit={handleCreateKey} className="space-y-2.5 rounded-xl border border-border/80 bg-muted/20 p-3">
                <div className="flex items-center gap-1.5 font-medium text-foreground">
                  <KeyRound className="size-3.5 text-muted-foreground" />
                  <span>创建工作流级 API Key</span>
                </div>
                <div className="grid grid-cols-1 gap-2 sm:grid-cols-[minmax(0,1fr)_130px]">
                  <input
                    type="text"
                    data-testid="api-key-name-input"
                    placeholder="密钥名称（例如：ERP 报销审批后端）"
                    value={keyName}
                    onChange={(e) => setKeyName(e.target.value)}
                    className={`${fieldClass} h-8`}
                  />
                  <SelectMenu
                    ariaLabel="密钥有效期"
                    value={expiresDays}
                    onChange={setExpiresDays}
                    options={[
                      { value: "", label: "永不过期" },
                      { value: "30", label: "30 天有效" },
                      { value: "90", label: "90 天有效" },
                      { value: "365", label: "365 天有效" },
                    ]}
                    className="h-8 w-full text-xs"
                  />
                </div>
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <label className="inline-flex cursor-pointer items-center gap-1.5 text-[11px] text-muted-foreground">
                    <input
                      type="checkbox"
                      checked={pinToVersion}
                      onChange={(e) => setPinToVersion(e.target.checked)}
                      className="size-3.5 accent-foreground"
                    />
                    <span>仅锁定调用当前固定版本 v{version.version_num}（#{shortHash}）</span>
                  </label>
                  <button
                    type="submit"
                    disabled={creatingKey}
                    data-testid="api-key-create-submit-btn"
                    className="inline-flex cursor-pointer items-center gap-1 rounded-lg bg-foreground px-3 py-1.5 text-[11px] font-medium text-background hover:opacity-90 disabled:opacity-45"
                  >
                    {creatingKey ? <Loader2 className="size-3 animate-spin" /> : <Plus className="size-3" />}
                    生成 API Key
                  </button>
                </div>
                {keyError && <p className="text-[11px] text-destructive">{keyError}</p>}
              </form>
            )}

            <div className="space-y-1.5">
              <div className="text-[11px] font-medium text-muted-foreground">已有密钥列表</div>
              {keysQuery.isLoading ? (
                <div className="py-4 text-center text-muted-foreground">加载中…</div>
              ) : activeKeys.length === 0 ? (
                <div className="rounded-xl border border-dashed border-border/80 py-5 text-center text-[11px] text-muted-foreground">
                  暂未创建 API Key，点击上方「生成 API Key」后即可供外部业务系统调用。
                </div>
              ) : (
                activeKeys.map((item) => {
                  const revoked = Boolean(item.revoked_at);
                  return (
                    <div
                      key={item.api_key_id}
                      data-testid={`api-key-row-${item.api_key_id}`}
                      className={`flex items-center justify-between gap-2 rounded-xl border border-border/75 bg-background px-3 py-2 ${
                        revoked ? "opacity-55" : ""
                      }`}
                    >
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="truncate font-medium text-foreground">{item.name}</span>
                          <span className="rounded bg-muted px-1.5 py-0.25 font-mono text-[10px] text-muted-foreground">
                            {item.key_prefix}…
                          </span>
                          {item.pinned_version_id && (
                            <span className="rounded border border-border/80 px-1.5 py-0.25 text-[10px] text-muted-foreground">
                              版本锁定
                            </span>
                          )}
                          {revoked && (
                            <span className="rounded bg-destructive/10 px-1.5 py-0.25 text-[10px] text-destructive">
                              已吊销
                            </span>
                          )}
                        </div>
                        <div className="mt-0.5 text-[10px] tabular-nums text-muted-foreground">
                          创建于 {new Date(item.created_at).toLocaleString()}
                          {item.last_used_at ? ` · 最近调用 ${new Date(item.last_used_at).toLocaleString()}` : " · 尚未使用"}
                        </div>
                      </div>
                      {canManageKeys && !revoked && (
                        <button
                          type="button"
                          disabled={revokingId === item.api_key_id}
                          onClick={() => void handleRevokeKey(item)}
                          className="inline-flex cursor-pointer items-center gap-1 rounded-lg border border-border px-2 py-1 text-[10.5px] text-muted-foreground hover:border-destructive/40 hover:text-destructive"
                        >
                          <Trash2 className="size-3" /> 吊销
                        </button>
                      )}
                    </div>
                  );
                })
              )}
            </div>
          </div>
        )}
      </div>

      {/* Footer */}
      <div className="flex items-center justify-end border-t border-border/75 pt-2.5">
        <button
          type="button"
          onClick={dismiss}
          className="cursor-pointer rounded-lg border border-border px-3.5 py-1.5 text-xs font-medium text-foreground hover:bg-muted"
        >
          完成
        </button>
      </div>
    </div>
  );
}
