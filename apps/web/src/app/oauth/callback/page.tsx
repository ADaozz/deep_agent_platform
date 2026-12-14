"use client";

import { CheckCircle2, Loader2, XCircle } from "lucide-react";
import Link from "next/link";
import React, { useEffect, useState } from "react";

import { type AuthSession, connectorsApi } from "@/lib/api";

interface PendingOAuthState {
  installationId: string;
  state: string;
  tenantId: string;
  token: string;
  principalId?: string;
  workspaceId?: string;
  displayName?: string;
  email?: string;
}

/**
 * Browser OAuth 2.0 + PKCE Callback Handler:
 * - Reads authorization `code` and `state` from query parameters.
 * - Verifies matching state stored in `sessionStorage`, then posts to the backend
 *   `/api/v1/connectors/installations/{id}/oauth/callback` endpoint.
 * - Tokens are exchanged strictly server-side and persisted ONLY in OpenBao;
 *   NEVER exposed in URL, DOM, or localStorage.
 */
export default function OAuthCallbackPage() {
  const [status, setStatus] = useState<"loading" | "ok" | "error">("loading");
  const [message, setMessage] = useState("正在完成安全授权验证…");

  useEffect(() => {
    let cancelled = false;
    const finish = async () => {
      const params = new URLSearchParams(window.location.search);
      const oauthError = params.get("error");
      if (oauthError) {
        if (!cancelled) {
          setStatus("error");
          setMessage(`授权未完成：${params.get("error_description") || oauthError}`);
        }
        return;
      }

      const code = params.get("code")?.trim() ?? "";
      const state = params.get("state")?.trim() ?? "";
      if (!code || !state) {
        if (!cancelled) {
          setStatus("error");
          setMessage("回调参数缺失（缺少授权码或校验状态），请返回设置页重试。");
        }
        return;
      }

      const raw = window.sessionStorage.getItem("dap.oauth.pending");
      window.sessionStorage.removeItem("dap.oauth.pending");
      if (!raw) {
        if (!cancelled) {
          setStatus("error");
          setMessage("未找到对应的授权会话，请返回设置页重新发起授权。");
        }
        return;
      }

      let pending: PendingOAuthState;
      try {
        pending = JSON.parse(raw) as PendingOAuthState;
      } catch {
        if (!cancelled) {
          setStatus("error");
          setMessage("授权会话状态异常，请重试。");
        }
        return;
      }

      if (pending.state !== state || !pending.installationId || !pending.token || !pending.tenantId) {
        if (!cancelled) {
          setStatus("error");
          setMessage("安全状态（state）不匹配，已拦截本次回调。");
        }
        return;
      }

      const session: AuthSession = {
        token: pending.token,
        tenantId: pending.tenantId,
        principalId: pending.principalId ?? "",
        workspaceId: pending.workspaceId ?? "",
        email: pending.email ?? "",
        displayName: pending.displayName ?? "",
      };

      try {
        const redirectUri = `${window.location.origin}/oauth/callback`;
        await connectorsApi(session).completeOAuth(pending.installationId, {
          code,
          state,
          redirect_uri: redirectUri,
        });
        // Strip query parameters from browser history immediately
        window.history.replaceState({}, document.title, "/oauth/callback");
        if (!cancelled) {
          setStatus("ok");
          setMessage("连接器 OAuth 授权成功，令牌已安全托管于密钥库。");
        }
      } catch (err) {
        if (!cancelled) {
          setStatus("error");
          setMessage(err instanceof Error ? err.message : "OAuth 令牌交换失败，请重试。");
        }
      }
    };

    void finish();
    return () => {
      cancelled = true;
    };
  }, []);

  return (
    <main className="grid min-h-dvh place-items-center bg-background p-6 text-foreground">
      <div className="w-full max-w-sm space-y-4 rounded-2xl border border-border bg-background p-6 text-center shadow-sm">
        <div className="flex justify-center">
          {status === "loading" ? (
            <Loader2 className="size-8 animate-spin text-indigo-500" />
          ) : status === "ok" ? (
            <CheckCircle2 className="size-8 text-emerald-600 dark:text-emerald-400" />
          ) : (
            <XCircle className="size-8 text-destructive" />
          )}
        </div>
        <h1 className="text-base font-semibold">
          {status === "loading" ? "正在完成连接器授权" : status === "ok" ? "授权已完成" : "授权失败"}
        </h1>
        <p className="text-xs leading-relaxed text-muted-foreground">{message}</p>
        <div className="pt-2">
          <Link
            href="/"
            className="inline-flex items-center justify-center rounded-xl bg-neutral-900 px-4 py-2 text-xs font-medium text-white hover:bg-neutral-800 dark:bg-neutral-100 dark:text-neutral-900 dark:hover:bg-neutral-200"
          >
            返回工作台
          </Link>
        </div>
      </div>
    </main>
  );
}
