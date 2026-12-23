"use client";

import { GalleryVerticalEnd, Loader2 } from "lucide-react";
import { useRouter, useSearchParams } from "next/navigation";
import React, { useEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  clearStoredAuthToken,
  loginWithPassword,
  refreshSessionFromCookie,
  registerWithPassword,
} from "@/lib/api";
import { useWorkspaceStore } from "@/lib/store";
import { useOptionalTheme } from "@/lib/theme";

type AuthMode = "login" | "register";

export function sanitizeNextPath(raw: string | null): string {
  if (!raw) return "/chat/new";
  const trimmed = raw.trim();
  if (!trimmed.startsWith("/") || trimmed.startsWith("//") || trimmed.startsWith("/login")) {
    return "/chat/new";
  }
  return trimmed;
}

export function AuthScreen() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const nextPath = sanitizeNextPath(searchParams.get("next"));
  const setSession = useWorkspaceStore((s) => s.setSession);
  const themeCtx = useOptionalTheme();
  const theme = themeCtx?.theme ?? "light";

  const [mode, setMode] = useState<AuthMode>("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [checkingExisting, setCheckingExisting] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    refreshSessionFromCookie()
      .then((session) => {
        if (cancelled) return;
        setSession(session);
        router.replace(nextPath);
      })
      .catch(() => {
        if (cancelled) return;
        clearStoredAuthToken();
        setCheckingExisting(false);
      });
    return () => {
      cancelled = true;
    };
  }, [nextPath, router, setSession]);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (submitting) return;
    setError(null);

    const cleanEmail = email.trim();
    if (!cleanEmail) {
      setError("请输入邮箱地址");
      return;
    }
    if (mode === "register" && password.length < 8) {
      setError("密码长度至少需要 8 位");
      return;
    }
    if (mode === "register" && !displayName.trim()) {
      setError("请输入显示名称");
      return;
    }

    setSubmitting(true);
    try {
      const session =
        mode === "register"
          ? await registerWithPassword(cleanEmail, password, displayName.trim())
          : await loginWithPassword(cleanEmail, password);
      setSession(session);
      router.replace(nextPath);
    } catch (err) {
      setError(err instanceof Error ? err.message : mode === "register" ? "注册失败" : "登录失败");
      setSubmitting(false);
    }
  };

  if (checkingExisting) {
    return (
      <main className="flex min-h-svh items-center justify-center bg-background text-foreground">
        <Loader2 className="size-5 animate-spin text-muted-foreground" />
      </main>
    );
  }

  return (
    <main
      data-testid="auth-screen"
      className="grid min-h-svh bg-background text-foreground lg:grid-cols-2"
    >
      {/* Left column (shadcn login-02 layout) */}
      <div className="flex flex-col gap-4 p-6 md:p-10">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2 font-medium text-foreground">
            <div className="flex size-6 items-center justify-center rounded-md bg-primary text-primary-foreground">
              <GalleryVerticalEnd className="size-4" />
            </div>
            <span className="tracking-tight">Deep Agent</span>
          </div>

          {themeCtx && (
            <button
              type="button"
              aria-label="切换主题"
              title={theme === "dark" ? "切换浅色模式" : "切换深色模式"}
              data-testid="auth-theme-toggle"
              onClick={() => themeCtx.setTheme(theme === "dark" ? "light" : "dark")}
              className="flex size-8 cursor-pointer items-center justify-center rounded-lg text-muted-foreground transition-colors hover:bg-muted hover:text-foreground active:scale-95 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
            >
              <svg
                xmlns="http://www.w3.org/2000/svg"
                width="18"
                height="18"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="2"
                strokeLinecap="round"
                strokeLinejoin="round"
                className="size-[18px]"
              >
                <path stroke="none" d="M0 0h24v24H0z" fill="none" />
                <path d="M12 12m-9 0a9 9 0 1 0 18 0a9 9 0 1 0 -18 0" />
                <path d="M12 3l0 18" />
                <path d="M12 9l4.65 -4.65" />
                <path d="M12 14.3l7.37 -7.37" />
                <path d="M12 19.6l8.85 -8.85" />
              </svg>
            </button>
          )}
        </div>

        <div className="flex flex-1 items-center justify-center">
          <div className="w-full max-w-xs">
            <form onSubmit={(e) => void handleSubmit(e)} className="flex flex-col gap-6" noValidate>
              <div className="flex flex-col items-center gap-2 text-center">
                <h1 className="text-2xl font-bold tracking-tight text-foreground">
                  {mode === "register" ? "创建账号" : "登录账号"}
                </h1>
                <p className="text-sm text-balance text-muted-foreground">
                  {mode === "register" ? "填写邮箱与密码以创建个人工作空间" : "输入邮箱和密码以继续"}
                </p>
              </div>

              <div className="grid gap-4">
                {mode === "register" && (
                  <div className="grid gap-2">
                    <label htmlFor="auth-display-name" className="text-sm leading-none font-medium text-foreground">
                      显示名称
                    </label>
                    <Input
                      id="auth-display-name"
                      type="text"
                      autoComplete="name"
                      required
                      value={displayName}
                      onChange={(e) => setDisplayName(e.target.value)}
                      placeholder="例如：张三"
                      aria-label="显示名称"
                    />
                  </div>
                )}

                <div className="grid gap-2">
                  <label htmlFor="auth-email" className="text-sm leading-none font-medium text-foreground">
                    邮箱
                  </label>
                  <Input
                    id="auth-email"
                    type="email"
                    autoComplete="email"
                    required
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    placeholder="name@example.com"
                    aria-label="邮箱"
                  />
                </div>

                <div className="grid gap-2">
                  <label htmlFor="auth-password" className="text-sm leading-none font-medium text-foreground">
                    密码
                  </label>
                  <Input
                    id="auth-password"
                    type="password"
                    autoComplete={mode === "register" ? "new-password" : "current-password"}
                    required
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    placeholder={mode === "register" ? "至少 8 位密码" : "请输入密码"}
                    aria-label="密码"
                  />
                </div>

                {error && (
                  <p
                    role="alert"
                    data-testid="auth-error"
                    className="rounded-lg border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive"
                  >
                    {error}
                  </p>
                )}

                <Button
                  type="submit"
                  disabled={submitting}
                  data-testid="auth-submit-btn"
                  className="w-full cursor-pointer"
                >
                  {submitting && <Loader2 className="size-4 animate-spin" />}
                  <span>{mode === "register" ? "注册" : "登录"}</span>
                </Button>
              </div>

              <div className="text-center text-sm text-muted-foreground">
                {mode === "login" ? (
                  <>
                    还没有账号？{" "}
                    <button
                      type="button"
                      data-testid="auth-tab-register"
                      onClick={() => {
                        setMode("register");
                        setError(null);
                      }}
                      className="cursor-pointer underline underline-offset-4 transition-colors hover:text-foreground"
                    >
                      立即注册
                    </button>
                  </>
                ) : (
                  <>
                    已有账号？{" "}
                    <button
                      type="button"
                      data-testid="auth-tab-login"
                      onClick={() => {
                        setMode("login");
                        setError(null);
                      }}
                      className="cursor-pointer underline underline-offset-4 transition-colors hover:text-foreground"
                    >
                      去登录
                    </button>
                  </>
                )}
              </div>
            </form>
          </div>
        </div>
      </div>

      {/* Right column cover panel using existing platform palette */}
      <div className="relative hidden overflow-hidden bg-[#ebebeb] dark:bg-muted/60 lg:block">
        <div
          aria-hidden="true"
          className="absolute inset-0"
          style={{
            backgroundImage: "radial-gradient(var(--wf-canvas-dot-base) 1.25px, transparent 1.25px)",
            backgroundSize: "24px 24px",
          }}
        />
        <svg
          aria-hidden="true"
          viewBox="0 0 800 900"
          fill="none"
          className="absolute inset-0 h-full w-full text-foreground/[0.06] dark:text-foreground/[0.07]"
          preserveAspectRatio="xMidYMid slice"
        >
          <circle cx="620" cy="180" r="240" stroke="currentColor" strokeWidth="1.2" />
          <circle cx="620" cy="180" r="150" stroke="currentColor" strokeWidth="1.2" />
          <circle cx="210" cy="700" r="280" stroke="currentColor" strokeWidth="1.2" />
          <circle cx="210" cy="700" r="175" stroke="currentColor" strokeWidth="1.2" />
          <rect
            x="230"
            y="290"
            width="340"
            height="320"
            rx="36"
            stroke="currentColor"
            strokeWidth="1.2"
          />
          <path d="M230 390H570M230 490H570M400 290V610" stroke="currentColor" strokeWidth="1.2" />
        </svg>
      </div>
    </main>
  );
}
