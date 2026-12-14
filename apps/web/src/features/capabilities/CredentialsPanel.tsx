"use client";

import { useQuery } from "@tanstack/react-query";
import { KeyRound, Loader2, Plus, RefreshCw, ShieldOff } from "lucide-react";
import React, { useState } from "react";

import { SelectMenu } from "@/components/ui/select-menu";
import { type AuthSession, type CredentialItem, credentialsApi } from "@/lib/api";

export function CredentialsPanel({
  session,
  scopeFilter = "all",
}: {
  session: AuthSession | null;
  scopeFilter?: "personal" | "all";
}) {
  const [creating, setCreating] = useState(false);
  const [name, setName] = useState("");
  const [scope, setScope] = useState<CredentialItem["scope"]>("personal");
  const [credType, setCredType] = useState<CredentialItem["credential_type"]>("api_key");
  const [secretValue, setSecretValue] = useState("");
  const [rotatingId, setRotatingId] = useState<string | null>(null);
  const [rotateValue, setRotateValue] = useState("");
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState<string | null>(null);

  const { data: allCreds = [], isLoading, refetch } = useQuery({
    queryKey: ["credentials", session?.tenantId],
    queryFn: () => credentialsApi(session!).list(),
    enabled: !!session,
  });

  const creds = scopeFilter === "personal" ? allCreds.filter((c) => c.scope === "personal") : allCreds;
  const effectiveScope: CredentialItem["scope"] = scopeFilter === "personal" ? "personal" : scope;

  if (!session) return <div className="py-6 text-center text-xs text-muted-foreground">请先登录</div>;

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim() || !secretValue.trim()) return;
    setBusy(true);
    setFeedback(null);
    try {
      const keyName = credType === "oauth_token" ? "access_token" : "api_key";
      await credentialsApi(session).create({
        name: name.trim(),
        credential_type: credType,
        scope: effectiveScope,
        secret_payload: { [keyName]: secretValue.trim() },
      });
      setCreating(false);
      setName("");
      setSecretValue("");
      await refetch();
      setFeedback("凭证已加密写入 OpenBao（仅支持使用，不返回明文）");
    } catch (err) {
      setFeedback(err instanceof Error ? err.message : "创建失败");
    } finally {
      setBusy(false);
    }
  };

  const handleRotate = async (cred: CredentialItem) => {
    if (!rotateValue.trim()) return;
    setBusy(true);
    setFeedback(null);
    try {
      const keyName = cred.credential_type === "oauth_token" ? "access_token" : "api_key";
      await credentialsApi(session).rotate(cred.credential_id, { [keyName]: rotateValue.trim() });
      setRotatingId(null);
      setRotateValue("");
      await refetch();
      setFeedback("密钥轮换完成");
    } catch (err) {
      setFeedback(err instanceof Error ? err.message : "轮换失败");
    } finally {
      setBusy(false);
    }
  };

  const handleRevoke = async (credentialId: string) => {
    setFeedback(null);
    try {
      await credentialsApi(session).revoke(credentialId);
      await refetch();
      setFeedback("凭证已撤销并销毁 OpenBao 密文");
    } catch (err) {
      setFeedback(err instanceof Error ? err.message : "撤销失败");
    }
  };

  return (
    <div className="space-y-3" data-testid="credentials-panel">
      <div className="flex items-center justify-between gap-2">
        <div className="text-xs text-muted-foreground">密文由 OpenBao 托管，Use / Reveal 严格分离</div>
        <button
          type="button"
          onClick={() => setCreating((v) => !v)}
          className="inline-flex shrink-0 items-center gap-1 rounded-lg bg-foreground px-2.5 py-1.5 text-xs font-medium text-background"
        >
          <Plus className="size-3.5" />
          {creating ? "取消" : "新增凭证"}
        </button>
      </div>

      {feedback && (
        <div className="rounded-lg border border-border bg-muted/60 px-3 py-1.5 text-xs text-foreground">
          {feedback}
        </div>
      )}

      {creating && (
        <form onSubmit={handleCreate} className="space-y-2.5 rounded-xl border border-border bg-muted/20 p-3">
          <div className={`grid grid-cols-1 gap-2 ${scopeFilter === "personal" ? "sm:grid-cols-2" : "sm:grid-cols-3"}`}>
            <input
              required
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="凭证名称"
              className="rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs outline-none focus:ring-1 focus:ring-ring"
            />
            <SelectMenu
              ariaLabel="凭证类型"
              value={credType}
              onChange={(v) => setCredType(v as CredentialItem["credential_type"])}
              options={[
                { value: "api_key", label: "API Key / Bearer" },
                { value: "oauth_token", label: "OAuth Token" },
                { value: "service_account", label: "服务账号" },
              ]}
            />
            {scopeFilter !== "personal" && (
              <SelectMenu
                ariaLabel="凭证范围"
                value={scope}
                onChange={(v) => setScope(v as CredentialItem["scope"])}
                options={[
                  { value: "personal", label: "个人" },
                  { value: "organization", label: "组织" },
                ]}
              />
            )}
          </div>
          <div className="flex items-center gap-2">
            <input
              required
              type="password"
              value={secretValue}
              onChange={(e) => setSecretValue(e.target.value)}
              placeholder="密钥值（提交后不可查看明文）"
              className="min-w-0 flex-1 rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs outline-none focus:ring-1 focus:ring-ring"
            />
            <button
              type="submit"
              disabled={busy}
              className="inline-flex shrink-0 items-center gap-1 rounded-lg bg-foreground px-3 py-1.5 text-xs font-medium text-background disabled:opacity-50"
            >
              {busy && <Loader2 className="size-3.5 animate-spin" />}
              保存
            </button>
          </div>
        </form>
      )}

      {isLoading ? (
        <div className="py-6 text-center text-xs text-muted-foreground">加载中...</div>
      ) : creds.length === 0 ? (
        <div className="rounded-xl border border-dashed border-border py-6 text-center text-xs text-muted-foreground">
          暂无凭证
        </div>
      ) : (
        <div className="max-h-72 space-y-2 overflow-y-auto pr-1">
          {creds.map((cred) => (
            <div key={cred.credential_id} className="space-y-2 rounded-xl border border-border/80 px-3 py-2.5">
              <div className="flex items-center justify-between gap-2">
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <KeyRound className="size-3.5 shrink-0 text-muted-foreground" />
                    <span className="truncate text-sm font-medium">{cred.name}</span>
                    <span className="rounded-md bg-muted px-1.5 py-0.5 text-[10px] text-muted-foreground">
                      {cred.scope === "organization" ? "组织" : "个人"}
                    </span>
                    <span className="rounded-md bg-muted px-1.5 py-0.5 text-[10px] text-muted-foreground">
                      v{cred.version ?? 1}
                    </span>
                    {cred.is_revoked && (
                      <span className="rounded-md bg-destructive/15 px-1.5 py-0.5 text-[10px] text-destructive">
                        已撤销
                      </span>
                    )}
                  </div>
                  <div className="mt-0.5 text-[11px] text-muted-foreground">
                    {cred.credential_type} · ••••••••
                  </div>
                </div>
                {!cred.is_revoked && (
                  <div className="flex shrink-0 items-center gap-1">
                    <button
                      type="button"
                      onClick={() => {
                        setRotatingId(rotatingId === cred.credential_id ? null : cred.credential_id);
                        setRotateValue("");
                      }}
                      className="inline-flex items-center gap-1 rounded-lg border border-border px-2 py-1 text-xs hover:bg-muted"
                    >
                      <RefreshCw className="size-3" />
                      轮换
                    </button>
                    <button
                      type="button"
                      aria-label={`撤销 ${cred.name}`}
                      onClick={() => void handleRevoke(cred.credential_id)}
                      className="inline-flex items-center gap-1 rounded-lg border border-border px-2 py-1 text-xs text-destructive hover:bg-destructive/10"
                    >
                      <ShieldOff className="size-3" />
                      撤销
                    </button>
                  </div>
                )}
              </div>

              {rotatingId === cred.credential_id && (
                <div className="flex items-center gap-2 pt-1">
                  <input
                    type="password"
                    value={rotateValue}
                    onChange={(e) => setRotateValue(e.target.value)}
                    placeholder="输入新密钥值"
                    className="min-w-0 flex-1 rounded-lg border border-border bg-background px-2.5 py-1 text-xs outline-none focus:ring-1 focus:ring-ring"
                  />
                  <button
                    type="button"
                    disabled={busy || !rotateValue.trim()}
                    onClick={() => void handleRotate(cred)}
                    className="rounded-lg bg-foreground px-2.5 py-1 text-xs font-medium text-background disabled:opacity-50"
                  >
                    确认轮换
                  </button>
                </div>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
