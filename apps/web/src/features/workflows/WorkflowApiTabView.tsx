"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Check,
  Code2,
  Copy,
  KeyRound,
  Play,
  Plus,
  RefreshCw,
  ShieldAlert,
  Trash2,
} from "lucide-react";
import React, { useMemo, useState } from "react";

import { SelectMenu } from "@/components/ui/select-menu";
import {
  type AuthSession,
  type WorkflowApiKeyItem,
  type WorkflowItem,
  type WorkflowVersionItem,
  workflowsApi,
} from "@/lib/api";
import { workflowQueries } from "./workflowQueries";

function versionRefOf(ver: WorkflowVersionItem): string {
  if (ver.version_ref) return ver.version_ref;
  return `v${ver.version_num}-${(ver.short_hash || ver.dsl_hash || "").slice(0, 12)}`;
}

function resolveOrigin(): string {
  if (typeof window !== "undefined" && window.location?.origin) return window.location.origin;
  return "http://127.0.0.1:28000";
}

export function WorkflowApiTabView({
  session,
  workflow,
  initialVersionId = null,
  onPublishRequested,
}: {
  session: AuthSession;
  workflow: WorkflowItem;
  initialVersionId?: string | null;
  onPublishRequested?: () => void;
}) {
  const queryClient = useQueryClient();
  const versions = workflow.versions ?? [];
  const defaultVer =
    versions.find((v) => v.version_id === initialVersionId) ??
    versions.find((v) => v.version_id === workflow.published_version_id) ??
    versions[0] ??
    null;

  const [selectedVersionId, setSelectedVersionId] = useState<string>(defaultVer?.version_id ?? "");
  const [selectedEnv, setSelectedEnv] = useState<"test" | "prod">("test");
  const [selectedAppId, setSelectedAppId] = useState<string>("");
  // Only 2 views: 快速接入 (default) and 接口文档 (contract, events cursor, approvals, reconcile, online test)
  const [viewMode, setViewMode] = useState<"quickstart" | "docs">("quickstart");
  const [snippetLang, setSnippetLang] = useState<"curl" | "python" | "java">("curl");
  const [copiedId, setCopiedId] = useState<string | null>(null);

  const [keyName, setKeyName] = useState("");
  const [includeReadEvents, setIncludeReadEvents] = useState(true);
  const [includeRespondReview, setIncludeRespondReview] = useState(false);
  const [createdSecret, setCreatedSecret] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const [tryInputsJson, setTryInputsJson] = useState<string>('{\n  "title": "采购单联调",\n  "amount": 65000\n}');
  const [tryBusinessKey, setTryBusinessKey] = useState<string>("OA-TEST-001");
  const [tryResult, setTryResult] = useState<string | null>(null);

  const activeVersion = versions.find((v) => v.version_id === selectedVersionId) ?? defaultVer;
  const versionRef = activeVersion ? versionRefOf(activeVersion) : "";

  const schemaQuery = useQuery({
    ...workflowQueries(session, workflow.workflow_id).versionSchema(versionRef),
    enabled: Boolean(versionRef),
  });
  const appsQuery = useQuery({
    ...workflowQueries(session, workflow.workflow_id).applications,
    retry: false,
  });
  const deploymentsQuery = useQuery({
    ...workflowQueries(session, workflow.workflow_id).deployments,
    retry: false,
  });
  const keysQuery = useQuery({
    ...workflowQueries(session, workflow.workflow_id).apiKeys,
    retry: false,
  });

  const apps = appsQuery.data ?? [];
  const deployments = deploymentsQuery.data ?? [];
  const keys = keysQuery.data ?? [];

  const activeDeployment = useMemo(
    () =>
      deployments.find(
        (d) =>
          d.version_id === activeVersion?.version_id &&
          d.environment === selectedEnv &&
          d.status === "active",
      ) ?? null,
    [deployments, activeVersion?.version_id, selectedEnv],
  );

  const effectiveAppId = selectedAppId || apps[0]?.application_id || "";
  const origin = resolveOrigin();
  const basePath = activeVersion
    ? `/api/v1/workflows/${workflow.workflow_id}/versions/${versionRef}`
    : "";
  const invokeUrl = `${origin}${basePath}/invoke?mode=async`;

  const visibleKeys = useMemo(() => {
    const active = keys.filter((k) => !k.revoked_at);
    const matched = active.filter(
      (k) =>
        (!k.environment || k.environment === selectedEnv) &&
        (!activeVersion || !k.pinned_version_id || k.pinned_version_id === activeVersion.version_id),
    );
    return matched.length > 0 ? matched : active;
  }, [keys, selectedEnv, activeVersion]);

  const copyText = async (id: string, text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedId(id);
      setTimeout(() => setCopiedId((prev) => (prev === id ? null : prev)), 1600);
    } catch {
      // Ignore clipboard failures.
    }
  };

  const handleEnsureDeployment = async () => {
    if (!activeVersion) return;
    setBusy("deploy");
    setErrorMsg(null);
    try {
      let appId = effectiveAppId;
      if (!appId) {
        const createdApp = await workflowsApi(session).createApplication(workflow.workflow_id, {
          name: `${selectedEnv.toUpperCase()} 业务应用`,
        });
        appId = createdApp.application_id;
        setSelectedAppId(appId);
      }
      if (!activeDeployment) {
        await workflowsApi(session).createDeployment(workflow.workflow_id, {
          version_id: activeVersion.version_id,
          environment: selectedEnv,
          application_ids: [appId],
        });
      }
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["workflow-applications", session.tenantId, workflow.workflow_id] }),
        queryClient.invalidateQueries({ queryKey: ["workflow-deployments", session.tenantId, workflow.workflow_id] }),
      ]);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "绑定部署失败");
    } finally {
      setBusy(null);
    }
  };

  const handleCreateKey = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeVersion) return;
    setBusy("create-key");
    setErrorMsg(null);
    try {
      let depId = activeDeployment?.deployment_id ?? null;
      let appId = effectiveAppId || null;
      if (!appId) {
        const createdApp = await workflowsApi(session).createApplication(workflow.workflow_id, {
          name: "业务接入应用",
        });
        appId = createdApp.application_id;
        setSelectedAppId(appId);
      }
      if (!depId) {
        const createdDep = await workflowsApi(session).createDeployment(workflow.workflow_id, {
          version_id: activeVersion.version_id,
          environment: selectedEnv,
          application_ids: appId ? [appId] : [],
        });
        depId = createdDep.deployment_id;
      }
      const scopes = ["invoke", "read_run"];
      if (includeReadEvents) scopes.push("read_events");
      if (includeRespondReview) scopes.push("respond_review");
      const created = await workflowsApi(session).createApiKey(workflow.workflow_id, {
        name: keyName.trim() || `${selectedEnv.toUpperCase()} v${activeVersion.version_num} 密钥`,
        pinned_version_id: activeVersion.version_id,
        deployment_id: depId,
        application_id: appId,
        environment: selectedEnv,
        scopes,
      });
      setCreatedSecret(created.api_key ?? null);
      setKeyName("");
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["workflow-api-keys", session.tenantId, workflow.workflow_id] }),
        queryClient.invalidateQueries({ queryKey: ["workflow-deployments", session.tenantId, workflow.workflow_id] }),
        queryClient.invalidateQueries({ queryKey: ["workflow-applications", session.tenantId, workflow.workflow_id] }),
      ]);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "创建 API Key 失败");
    } finally {
      setBusy(null);
    }
  };

  const handleRotateKey = async (key: WorkflowApiKeyItem) => {
    setBusy(`rotate:${key.api_key_id}`);
    setErrorMsg(null);
    try {
      const created = await workflowsApi(session).rotateApiKey(workflow.workflow_id, key.api_key_id, {});
      setCreatedSecret(created.api_key ?? null);
      await queryClient.invalidateQueries({ queryKey: ["workflow-api-keys", session.tenantId, workflow.workflow_id] });
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "轮换密钥失败");
    } finally {
      setBusy(null);
    }
  };

  const handleRevokeKey = async (key: WorkflowApiKeyItem) => {
    setBusy(`revoke:${key.api_key_id}`);
    setErrorMsg(null);
    try {
      await workflowsApi(session).revokeApiKey(workflow.workflow_id, key.api_key_id);
      await queryClient.invalidateQueries({ queryKey: ["workflow-api-keys", session.tenantId, workflow.workflow_id] });
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "吊销密钥失败");
    } finally {
      setBusy(null);
    }
  };

  const handleOnlineTestInvoke = async () => {
    if (!activeVersion || selectedEnv !== "test") return;
    setBusy("try");
    setErrorMsg(null);
    setTryResult(null);
    try {
      const parsed = JSON.parse(tryInputsJson);
      const run = await workflowsApi(session).startRun(workflow.workflow_id, {
        trigger_type: "manual",
        environment: "test",
        version_id: activeVersion.version_id,
        deployment_id: activeDeployment?.deployment_id ?? null,
        inputs: parsed,
        business_key: tryBusinessKey.trim() || null,
      });
      setTryResult(JSON.stringify(run, null, 2));
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "测试环境调用失败");
    } finally {
      setBusy(null);
    }
  };

  const sampleBody = schemaQuery.data?.sample_request || '{"amount": 65000}';
  const syncInvokeUrl = `${origin}${basePath}/invoke?mode=sync&wait_seconds=8`;
  const taskCompleteUrl = `${origin}${basePath}/tasks/{task_id}/complete?mode=sync&wait_seconds=8`;
  const curlInvokeExample = `# 1) 提交单据（短同步推进，遇审批立即返回 202 + status_text + next_tasks + commands）
curl -X POST "${syncInvokeUrl}" \\
  -H "X-Workflow-Api-Key: dap_wf_YOUR_API_KEY" \\
  -H "Idempotency-Key: req-unique-001" \\
  -H "X-Business-Key: OA-2026-0001" \\
  -H "Content-Type: application/json" \\
  -d '${sampleBody}'

# 2) OA 审批通过后推进（零通讯录同步，直接传 OA 外部审批人标识）
curl -X POST "${taskCompleteUrl}" \\
  -H "X-Workflow-Api-Key: dap_wf_YOUR_API_KEY" \\
  -H "X-External-Actor-Id: emp_102" \\
  -H "X-External-Actor-Label: 王会计" \\
  -H "Idempotency-Key: approve-001" \\
  -H "Content-Type: application/json" \\
  -d '{"action":"approve","comment":"同意"}'`;

  const pythonInvokeExample = `import requests

# 1) 提交单据（同步推进至首个审批节点或完成）
resp = requests.post(
    "${syncInvokeUrl}",
    headers={
        "X-Workflow-Api-Key": "dap_wf_YOUR_API_KEY",
        "Idempotency-Key": "req-unique-001",
        "X-Business-Key": "OA-2026-0001",
    },
    json=${sampleBody},
    timeout=15,
)
data = resp.json()
print(data["status"], data["status_text"], data["next_tasks"], data["commands"])`;

  const javaInvokeExample = `// Java 8 + Spring Boot 2（零回调、零 SDK、零反射）
// 1) 提交单据 -> 直接拿到 status_text / next_tasks / commands
HttpHeaders headers = new HttpHeaders();
headers.set("X-Workflow-Api-Key", "dap_wf_YOUR_API_KEY");
headers.set("Idempotency-Key", "req-" + orderId);
headers.set("X-Business-Key", orderId);
headers.setContentType(MediaType.APPLICATION_JSON);

Map<String, Object> res = restTemplate.postForObject(
    "${syncInvokeUrl}",
    new HttpEntity<>(${JSON.stringify(sampleBody)}, headers),
    Map.class
);
// OA 本地事务内：更新 status_text、按 next_tasks[].assignee_policy 建待办、
// 通过 Spring Map<String, BizCommandHandler> 执行 res.get("commands")

// 2) OA 审批通过后 -> 单次请求同步拿到 closed_task_ids + 下一级待办或终态
headers.set("X-External-Actor-Id", currentUser.getEmpNo());
headers.set("X-External-Actor-Label", currentUser.getName());
headers.set("Idempotency-Key", "complete-" + taskId + "-" + currentUser.getEmpNo());
Map<String, Object> next = restTemplate.postForObject(
    "${taskCompleteUrl}".replace("{task_id}", taskId),
    new HttpEntity<>("{\\"action\\":\\"approve\\",\\"comment\\":\\"同意\\"}", headers),
    Map.class
);`;

  const curlEventsExample = `curl -X GET "${origin}${basePath}/events?cursor=OPAQUE_CURSOR&limit=100" \\
  -H "X-Workflow-Api-Key: dap_wf_YOUR_API_KEY"`;

  if (!activeVersion) {
    return (
      <div
        data-testid="workflow-api-tab"
        className="flex min-h-0 flex-1 flex-col items-center justify-center gap-3 p-10 text-sm text-muted-foreground"
      >
        <Code2 className="size-8 opacity-45" />
        <p>请先发布一个版本，发布后即可获取固定接口地址与 API Key。</p>
        {onPublishRequested && (
          <button
            type="button"
            onClick={onPublishRequested}
            className="cursor-pointer rounded-lg bg-foreground px-4 py-2 text-xs font-medium text-background hover:opacity-90"
          >
            前往编排并发布
          </button>
        )}
      </div>
    );
  }

  return (
    <div data-testid="workflow-api-tab" className="flex min-h-0 flex-1 flex-col overflow-y-auto p-5 text-xs">
      <div className="space-y-5">
        {/* Top Row: Version + Environment + Application + View Switch */}
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div className="flex flex-wrap items-end gap-3">
            <div className="w-44 space-y-1">
              <label className="text-xs text-muted-foreground">版本</label>
              <SelectMenu
                ariaLabel="选择发布版本"
                value={activeVersion.version_id}
                onChange={setSelectedVersionId}
                options={versions.map((v) => ({
                  value: v.version_id,
                  label: `v${v.version_num}${v.name ? ` · ${v.name}` : ""}`,
                }))}
                className="h-8 w-full text-xs"
              />
            </div>
            <div className="w-28 space-y-1">
              <label className="text-xs text-muted-foreground">环境</label>
              <SelectMenu
                ariaLabel="选择部署环境"
                value={selectedEnv}
                onChange={(v) => setSelectedEnv(v as "test" | "prod")}
                options={[
                  { value: "test", label: "测试 (TEST)" },
                  { value: "prod", label: "生产 (PROD)" },
                ]}
                className="h-8 w-full text-xs"
              />
            </div>
            <div className="w-44 space-y-1">
              <label className="text-xs text-muted-foreground">应用</label>
              <SelectMenu
                ariaLabel="选择业务应用"
                value={effectiveAppId || "__new__"}
                onChange={(v) => setSelectedAppId(v === "__new__" ? "" : v)}
                options={[
                  ...apps.map((a) => ({ value: a.application_id, label: a.name })),
                  { value: "__new__", label: "+ 自动新建应用" },
                ]}
                className="h-8 w-full text-xs"
              />
            </div>
            {!activeDeployment && (
              <button
                type="button"
                disabled={busy === "deploy"}
                onClick={() => void handleEnsureDeployment()}
                className="inline-flex h-8 cursor-pointer items-center gap-1 rounded-lg border border-border px-2.5 text-xs font-medium text-foreground hover:bg-muted disabled:opacity-50"
              >
                <Plus className="size-3.5" /> 启用部署
              </button>
            )}
          </div>

          <div className="inline-flex rounded-lg border border-border/80 bg-muted/30 p-0.5 text-xs">
            <button
              type="button"
              data-testid="api-subtab-quickstart"
              onClick={() => setViewMode("quickstart")}
              className={`cursor-pointer rounded-md px-3 py-1 transition-colors ${
                viewMode === "quickstart"
                  ? "bg-background font-medium text-foreground shadow-2xs"
                  : "text-muted-foreground hover:text-foreground"
              }`}
            >
              快速接入
            </button>
            <button
              type="button"
              data-testid="api-subtab-docs"
              onClick={() => setViewMode("docs")}
              className={`cursor-pointer rounded-md px-3 py-1 transition-colors ${
                viewMode === "docs"
                  ? "bg-background font-medium text-foreground shadow-2xs"
                  : "text-muted-foreground hover:text-foreground"
              }`}
            >
              接口文档
            </button>
          </div>
        </div>

        {errorMsg && (
          <div role="alert" className="rounded-lg border border-destructive/30 bg-destructive/10 px-3 py-2 text-destructive">
            {errorMsg}
          </div>
        )}

        {createdSecret && (
          <div
            data-testid="api-key-one-time-secret"
            className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-emerald-500/35 bg-emerald-500/[0.07] px-3.5 py-2.5"
          >
            <div className="min-w-0 flex-1 space-y-0.5">
              <div className="text-xs font-medium text-emerald-700 dark:text-emerald-300">
                新密钥仅显示一次，请立即复制保存
              </div>
              <code className="block truncate font-mono text-xs text-foreground">{createdSecret}</code>
            </div>
            <button
              type="button"
              onClick={() => void copyText("secret", createdSecret)}
              className="inline-flex h-8 cursor-pointer items-center gap-1 rounded-lg border border-emerald-500/40 bg-background px-2.5 text-xs font-medium"
            >
              {copiedId === "secret" ? <Check className="size-3.5 text-emerald-500" /> : <Copy className="size-3.5" />}
              复制密钥
            </button>
          </div>
        )}

        {viewMode === "quickstart" ? (
          <div data-testid="api-quickstart-view" className="space-y-5">
            {/* Endpoint URL */}
            <div className="space-y-1.5">
              <div className="text-[13px] font-medium text-foreground">接口地址</div>
              <div className="flex items-center justify-between gap-2 rounded-xl border border-border/80 bg-muted/20 px-3.5 py-2.5">
                <code className="min-w-0 flex-1 truncate font-mono text-xs text-foreground">
                  POST {invokeUrl}
                </code>
                <button
                  type="button"
                  onClick={() => void copyText("endpoint", invokeUrl)}
                  className="inline-flex h-7 shrink-0 cursor-pointer items-center gap-1 rounded-md border border-border bg-background px-2.5 text-xs hover:bg-muted"
                >
                  {copiedId === "endpoint" ? <Check className="size-3.5 text-emerald-500" /> : <Copy className="size-3.5" />}
                  复制
                </button>
              </div>
            </div>

            {/* API Key Management */}
            <div className="space-y-2.5">
              <div className="flex items-center justify-between">
                <span className="text-[13px] font-medium text-foreground">API Key 管理</span>
                <span className="text-xs text-muted-foreground">
                  绑定 {selectedEnv.toUpperCase()} · v{activeVersion.version_num}
                </span>
              </div>
              <form onSubmit={(e) => void handleCreateKey(e)} className="flex flex-wrap items-center gap-2">
                <input
                  type="text"
                  value={keyName}
                  onChange={(e) => setKeyName(e.target.value)}
                  placeholder={`密钥名称（如 ${selectedEnv.toUpperCase()} 接入密钥）`}
                  className="h-8 min-w-[200px] flex-1 rounded-lg border border-border bg-background px-3 text-xs text-foreground outline-none focus:border-foreground/40"
                />
                <label className="inline-flex cursor-pointer items-center gap-1 text-xs text-muted-foreground">
                  <input
                    type="checkbox"
                    checked={includeReadEvents}
                    onChange={(e) => setIncludeReadEvents(e.target.checked)}
                  />
                  订阅事件
                </label>
                <label className="inline-flex cursor-pointer items-center gap-1 text-xs text-muted-foreground">
                  <input
                    type="checkbox"
                    checked={includeRespondReview}
                    onChange={(e) => setIncludeRespondReview(e.target.checked)}
                  />
                  审批回写
                </label>
                <button
                  type="submit"
                  disabled={busy === "create-key"}
                  className="inline-flex h-8 cursor-pointer items-center gap-1.5 rounded-lg bg-foreground px-3 text-xs font-medium text-background hover:opacity-90 disabled:opacity-50"
                >
                  <KeyRound className="size-3.5" /> 创建密钥
                </button>
              </form>

              {visibleKeys.length === 0 ? (
                <div className="rounded-xl border border-dashed border-border/75 py-5 text-center text-xs text-muted-foreground">
                  暂无可用 API Key，点击上方创建
                </div>
              ) : (
                <div className="divide-y divide-border/60 rounded-xl border border-border/75">
                  {visibleKeys.map((k) => (
                    <div
                      key={k.api_key_id}
                      className="flex flex-wrap items-center justify-between gap-2 px-3.5 py-2.5"
                    >
                      <div className="min-w-0 space-y-0.5">
                        <div className="flex flex-wrap items-center gap-2 text-[13px] font-medium text-foreground">
                          <span>{k.name}</span>
                          <code className="rounded bg-muted px-1.5 py-0.5 font-mono text-[11px] font-normal text-muted-foreground">
                            {k.key_prefix}…
                          </code>
                          {k.environment && (
                            <span className="font-mono text-[11px] uppercase text-muted-foreground">
                              {k.environment}
                            </span>
                          )}
                        </div>
                        <div className="text-xs text-muted-foreground">
                          {k.last_used_at
                            ? `最近调用 ${new Date(k.last_used_at).toLocaleString()}`
                            : "尚未使用"}
                        </div>
                      </div>
                      <div className="flex items-center gap-1.5">
                        <button
                          type="button"
                          disabled={busy !== null}
                          onClick={() => void handleRotateKey(k)}
                          className="inline-flex h-7 cursor-pointer items-center gap-1 rounded-md border border-border px-2 text-xs hover:bg-muted disabled:opacity-50"
                        >
                          <RefreshCw className="size-3" /> 轮换
                        </button>
                        <button
                          type="button"
                          disabled={busy !== null}
                          onClick={() => void handleRevokeKey(k)}
                          className="inline-flex h-7 cursor-pointer items-center gap-1 rounded-md border border-destructive/35 px-2 text-xs text-destructive hover:bg-destructive/10 disabled:opacity-50"
                        >
                          <Trash2 className="size-3" /> 吊销
                        </button>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>

            {/* Copyable Invocation Example */}
            <div className="space-y-2">
              <div className="flex items-center justify-between gap-2">
                <span className="text-[13px] font-medium text-foreground">调用示例</span>
                <div className="flex items-center gap-2">
                  <div className="inline-flex rounded-md border border-border/75 bg-muted/30 p-0.5 text-xs">
                    <button
                      type="button"
                      onClick={() => setSnippetLang("curl")}
                      className={`cursor-pointer rounded px-2 py-0.5 ${
                        snippetLang === "curl" ? "bg-background font-medium text-foreground" : "text-muted-foreground"
                      }`}
                    >
                      cURL
                    </button>
                    <button
                      type="button"
                      onClick={() => setSnippetLang("python")}
                      className={`cursor-pointer rounded px-2 py-0.5 ${
                        snippetLang === "python" ? "bg-background font-medium text-foreground" : "text-muted-foreground"
                      }`}
                    >
                      Python
                    </button>
                    <button
                      type="button"
                      data-testid="api-snippet-java-btn"
                      onClick={() => setSnippetLang("java")}
                      className={`cursor-pointer rounded px-2 py-0.5 ${
                        snippetLang === "java" ? "bg-background font-medium text-foreground" : "text-muted-foreground"
                      }`}
                    >
                      Java 8 (Spring)
                    </button>
                  </div>
                  <button
                    type="button"
                    onClick={() =>
                      void copyText(
                        "snippet",
                        snippetLang === "curl"
                          ? curlInvokeExample
                          : snippetLang === "python"
                            ? pythonInvokeExample
                            : javaInvokeExample,
                      )
                    }
                    className="inline-flex h-7 cursor-pointer items-center gap-1 rounded-md border border-border px-2.5 text-xs hover:bg-muted"
                  >
                    {copiedId === "snippet" ? <Check className="size-3.5 text-emerald-500" /> : <Copy className="size-3.5" />}
                    复制代码
                  </button>
                </div>
              </div>
              <pre className="overflow-auto rounded-xl border border-border/75 bg-muted/20 p-3.5 font-mono text-xs leading-relaxed text-foreground">
                {snippetLang === "curl"
                  ? curlInvokeExample
                  : snippetLang === "python"
                    ? pythonInvokeExample
                    : javaInvokeExample}
              </pre>
            </div>
          </div>
        ) : (
          /* 接口文档 View: Full Contract, Event Polling, Idempotency, Approvals, Reconcile & TEST Runner */
          <div data-testid="api-docs-view" className="space-y-5">
            <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
              <div className="space-y-2">
                <div className="text-[13px] font-medium text-foreground">
                  请求体契约（{schemaQuery.data?.input_contract?.format?.toUpperCase() || "JSON"}）
                </div>
                <pre className="max-h-64 overflow-auto rounded-xl border border-border/70 bg-muted/20 p-3 font-mono text-xs text-foreground">
                  {sampleBody}
                </pre>
              </div>
              <div className="space-y-2">
                <div className="text-[13px] font-medium text-foreground">完整端点清单</div>
                <ul className="space-y-1.5 rounded-xl border border-border/70 bg-muted/20 p-3 font-mono text-[11.5px] leading-relaxed text-muted-foreground">
                  <li>GET {basePath}/schema</li>
                  <li>POST {basePath}/invoke?mode=sync&amp;wait_seconds=8 (默认短同步推进 + 202 降级异步)</li>
                  <li>GET {basePath}/runs/&#123;run_id&#125;?view=summary</li>
                  <li>GET {basePath}/runs/&#123;run_id&#125;/approvals</li>
                  <li>GET {basePath}/tasks &amp; POST {basePath}/tasks/&#123;task_id&#125;/complete?mode=sync (支持 X-External-Actor-Id)</li>
                  <li>GET {basePath}/events?cursor=…&amp;limit=100 (游标轮询 / 410 对账)</li>
                  <li>GET {basePath}/reconcile?limit=100</li>
                </ul>
              </div>
            </div>

            <div className="space-y-2">
              <div className="flex items-center justify-between">
                <span className="text-[13px] font-medium text-foreground">事件游标轮询示例</span>
                <button
                  type="button"
                  onClick={() => void copyText("curl-events", curlEventsExample)}
                  className="inline-flex h-7 cursor-pointer items-center gap-1 rounded-md border border-border px-2 text-xs hover:bg-muted"
                >
                  {copiedId === "curl-events" ? <Check className="size-3.5 text-emerald-500" /> : <Copy className="size-3.5" />}
                  复制
                </button>
              </div>
              <pre className="overflow-auto rounded-xl border border-border/70 bg-muted/20 p-3 font-mono text-xs text-foreground">
                {curlEventsExample}
              </pre>
              <div className="grid grid-cols-1 gap-2 text-xs text-muted-foreground sm:grid-cols-3">
                <div className="rounded-lg border border-border/60 px-3 py-2">
                  <span className="font-medium text-foreground">幂等提交：</span>同应用 + 部署 + Idempotency-Key 重试返回原实例，异参返回 409。
                </div>
                <div className="rounded-lg border border-border/60 px-3 py-2">
                  <span className="font-medium text-foreground">审批回调：</span>需显式提交 action 与 expected_revision，冲突返回 409。
                </div>
                <div className="rounded-lg border border-border/60 px-3 py-2">
                  <span className="font-medium text-foreground">异常补偿：</span>游标过期返回 410，调用 /reconcile 获取高水位后继续补拉。
                </div>
              </div>
            </div>

            {/* Online TEST Runner (strictly guarded from PROD) */}
            <div className="space-y-2.5 border-t border-border/60 pt-4">
              <div className="text-[13px] font-medium text-foreground">在线联调（仅限测试环境）</div>
              {selectedEnv === "prod" ? (
                <div
                  data-testid="api-prod-guard-notice"
                  className="flex items-center gap-2 rounded-lg border border-amber-500/35 bg-amber-500/[0.06] px-3 py-2.5 text-xs text-amber-700 dark:text-amber-300"
                >
                  <ShieldAlert className="size-4 shrink-0" />
                  <span>在线联调仅支持 TEST 环境，请先在上方将环境切换为「测试 (TEST)」。</span>
                </div>
              ) : (
                <div className="space-y-2.5">
                  <input
                    type="text"
                    value={tryBusinessKey}
                    onChange={(e) => setTryBusinessKey(e.target.value)}
                    placeholder="业务单号（X-Business-Key）"
                    className="h-8 w-full max-w-xs rounded-lg border border-border bg-background px-3 font-mono text-xs"
                  />
                  <textarea
                    value={tryInputsJson}
                    onChange={(e) => setTryInputsJson(e.target.value)}
                    rows={4}
                    spellCheck={false}
                    className="w-full rounded-xl border border-border bg-muted/20 p-2.5 font-mono text-xs"
                  />
                  <button
                    type="button"
                    disabled={busy === "try"}
                    onClick={() => void handleOnlineTestInvoke()}
                    className="inline-flex h-8 cursor-pointer items-center gap-1.5 rounded-lg bg-foreground px-3.5 text-xs font-medium text-background hover:opacity-90 disabled:opacity-50"
                  >
                    <Play className="size-3.5" /> 发起测试调用
                  </button>
                  {tryResult && (
                    <pre className="max-h-56 overflow-auto rounded-xl border border-border/70 bg-muted/20 p-3 font-mono text-xs">
                      {tryResult}
                    </pre>
                  )}
                </div>
              )}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
