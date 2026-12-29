"use client";

import { AlertCircle, Eye, EyeOff, Loader2, Moon, Sun } from "lucide-react";
import { useRouter, useSearchParams } from "next/navigation";
import React, { useEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  InputGroup,
  InputGroupAddon,
  InputGroupButton,
  InputGroupInput,
} from "@/components/ui/input-group";
import {
  AnimatedDisclosure,
  AnimatedSegmentedTabs,
} from "@/components/ui/motion/animated-disclosure";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { LoginAgentShowcase } from "@/features/auth/LoginAgentShowcase";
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

function isBasicEmailFormat(value: string): boolean {
  const atIndex = value.indexOf("@");
  return atIndex > 0 && atIndex < value.length - 1 && !/\s/.test(value);
}

function BrandMark({ className }: { className?: string }) {
  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      viewBox="0 0 32 32"
      aria-hidden="true"
      className={className}
    >
      <rect width="32" height="32" rx="8" fill="#171717" />
      <path
        d="M10 8h6.5a8 8 0 0 1 0 16H10V8Zm4 4v8h2.5a4 4 0 0 0 0-8H14Z"
        fill="#fafafa"
      />
    </svg>
  );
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
  const [showPassword, setShowPassword] = useState(false);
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

  const handleModeChange = (nextMode: AuthMode) => {
    if (submitting || nextMode === mode) return;
    setMode(nextMode);
    setError(null);
    setShowPassword(false);
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (submitting) return;
    setError(null);

    const cleanEmail = email.trim();
    if (!cleanEmail) {
      setError("请输入邮箱地址");
      return;
    }
    if (!isBasicEmailFormat(cleanEmail)) {
      setError("请输入有效的邮箱地址");
      return;
    }
    if (mode === "login" && !password) {
      setError("请输入密码");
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
      <main
        role="status"
        aria-label="正在恢复会话"
        className="flex min-h-svh flex-col items-center justify-center gap-3 bg-background text-foreground"
      >
        <div className="flex size-8 items-center justify-center overflow-hidden rounded-lg ring-1 ring-black/5 dark:ring-white/15">
          <BrandMark className="size-8" />
        </div>
        <div className="flex items-center gap-2 text-xs text-muted-foreground">
          <Loader2
            className="size-3.5 animate-spin motion-reduce:animate-none"
            aria-hidden="true"
          />
          <span>正在恢复会话</span>
        </div>
      </main>
    );
  }

  const errorDescribedBy = error ? "auth-error-msg" : undefined;
  const authModeTabs = [
    { id: "login" as const, label: "登录", testId: "auth-tab-login", disabled: submitting },
    { id: "register" as const, label: "注册", testId: "auth-tab-register", disabled: submitting },
  ];

  return (
    <main
      data-testid="auth-screen"
      className="grid min-h-svh bg-background text-foreground lg:grid-cols-2"
    >
      {/* Left column: clean, focused authentication form */}
      <div className="flex min-h-svh flex-col px-5 py-6 sm:px-8 md:p-10">
        <header className="flex h-8 items-center justify-between gap-2">
          <div className="flex items-center gap-2.5 text-foreground">
            <div className="flex size-6 shrink-0 items-center justify-center overflow-hidden rounded-md ring-1 ring-black/5 dark:ring-white/15">
              <BrandMark className="size-6" />
            </div>
            <span className="text-sm font-semibold tracking-tight">Deep Agent</span>
          </div>

          {themeCtx && (
            <Tooltip>
              <TooltipTrigger
                type="button"
                aria-label="切换主题"
                data-testid="auth-theme-toggle"
                onClick={() => themeCtx.setTheme(theme === "dark" ? "light" : "dark")}
                className="flex size-8 cursor-pointer items-center justify-center rounded-lg border border-transparent text-muted-foreground transition-colors duration-150 ease-out hover:border-border hover:bg-muted/70 hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
              >
                {theme === "dark" ? (
                  <Sun className="size-4" aria-hidden="true" />
                ) : (
                  <Moon className="size-4" aria-hidden="true" />
                )}
              </TooltipTrigger>
              <TooltipContent side="bottom" align="end">
                {theme === "dark" ? "切换浅色模式" : "切换深色模式"}
              </TooltipContent>
            </Tooltip>
          )}
        </header>

        <div className="flex flex-1 items-center justify-center py-8 sm:py-10">
          <div className="w-full max-w-[368px]">
            <form onSubmit={(e) => void handleSubmit(e)} className="flex flex-col gap-6" noValidate>
              <div className="space-y-1.5">
                <h1 className="text-2xl font-semibold tracking-tight text-foreground">
                  {mode === "register" ? "创建账号" : "登录账号"}
                </h1>
                <p className="text-sm text-muted-foreground">
                  {mode === "register"
                    ? "填写邮箱与密码以创建个人工作空间"
                    : "输入邮箱和密码以继续"}
                </p>
              </div>

              <AnimatedSegmentedTabs
                items={authModeTabs}
                value={mode}
                onValueChange={handleModeChange}
                ariaLabel="切换登录或注册"
                size="md"
                className="w-full"
                tabClassName="h-9 text-[13px]"
              />

              <div className="flex flex-col">
                <AnimatedDisclosure open={mode === "register"} className="-mx-1">
                  <div className="grid gap-1.5 px-1 pt-0.5 pb-4">
                    <label
                      htmlFor="auth-display-name"
                      className="text-[13px] leading-none font-medium text-foreground"
                    >
                      显示名称
                    </label>
                    <Input
                      id="auth-display-name"
                      type="text"
                      autoComplete="name"
                      required={mode === "register"}
                      disabled={submitting}
                      value={displayName}
                      onChange={(e) => {
                        setDisplayName(e.target.value);
                        if (error) setError(null);
                      }}
                      placeholder="例如：张三"
                      aria-label="显示名称"
                      aria-invalid={Boolean(error)}
                      aria-describedby={errorDescribedBy}
                      className="h-10 rounded-lg px-3"
                    />
                  </div>
                </AnimatedDisclosure>

                <div className="grid gap-4">
                  <div className="grid gap-1.5">
                    <label
                      htmlFor="auth-email"
                      className="text-[13px] leading-none font-medium text-foreground"
                    >
                      邮箱
                    </label>
                    <Input
                      id="auth-email"
                      type="email"
                      autoComplete="email"
                      required
                      disabled={submitting}
                      value={email}
                      onChange={(e) => {
                        setEmail(e.target.value);
                        if (error) setError(null);
                      }}
                      placeholder="name@example.com"
                      aria-label="邮箱"
                      aria-invalid={Boolean(error)}
                      aria-describedby={errorDescribedBy}
                      className="h-10 rounded-lg px-3"
                    />
                  </div>

                  <div className="grid gap-1.5">
                    <label
                      htmlFor="auth-password"
                      className="text-[13px] leading-none font-medium text-foreground"
                    >
                      密码
                    </label>
                    <InputGroup className="h-10 rounded-lg">
                      <InputGroupInput
                        id="auth-password"
                        type={showPassword ? "text" : "password"}
                        autoComplete={mode === "register" ? "new-password" : "current-password"}
                        required
                        disabled={submitting}
                        value={password}
                        onChange={(e) => {
                          setPassword(e.target.value);
                          if (error) setError(null);
                        }}
                        placeholder={mode === "register" ? "设置至少 8 位密码" : "请输入密码"}
                        aria-label="密码"
                        aria-invalid={Boolean(error)}
                        aria-describedby={errorDescribedBy}
                        className="h-full px-3"
                      />
                      <InputGroupAddon
                        align="inline-end"
                        className="pr-1.5 has-[>button]:mr-0"
                      >
                        <InputGroupButton
                          type="button"
                          size="icon-sm"
                          disabled={submitting}
                          aria-label={showPassword ? "隐藏密码" : "显示密码"}
                          aria-pressed={showPassword}
                          onClick={() => setShowPassword((prev) => !prev)}
                          className="size-7 cursor-pointer rounded-md text-muted-foreground transition-colors duration-150 ease-out hover:text-foreground"
                        >
                          {showPassword ? (
                            <EyeOff className="size-4" aria-hidden="true" />
                          ) : (
                            <Eye className="size-4" aria-hidden="true" />
                          )}
                        </InputGroupButton>
                      </InputGroupAddon>
                    </InputGroup>

                    <AnimatedDisclosure open={mode === "register"}>
                      <p className="pt-0.5 text-xs text-muted-foreground">至少 8 位字符</p>
                    </AnimatedDisclosure>
                  </div>

                  {error && (
                    <div
                      id="auth-error-msg"
                      role="alert"
                      data-testid="auth-error"
                      className="flex items-start gap-2 rounded-lg border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs leading-relaxed text-destructive"
                    >
                      <AlertCircle className="mt-0.5 size-3.5 shrink-0" aria-hidden="true" />
                      <span>{error}</span>
                    </div>
                  )}

                  <Button
                    type="submit"
                    disabled={submitting}
                    data-testid="auth-submit-btn"
                    className="mt-1 h-10 w-full cursor-pointer rounded-lg text-sm font-medium transition-colors duration-150 ease-out"
                  >
                    {submitting && (
                      <Loader2
                        className="size-4 animate-spin motion-reduce:animate-none"
                        aria-hidden="true"
                      />
                    )}
                    <span>{mode === "register" ? "注册" : "登录"}</span>
                  </Button>
                </div>
              </div>

              <div className="text-center text-xs text-muted-foreground">
                {mode === "login" ? (
                  <>
                    还没有账号？{" "}
                    <button
                      type="button"
                      disabled={submitting}
                      onClick={() => handleModeChange("register")}
                      className="cursor-pointer font-medium text-foreground underline-offset-4 transition-colors duration-150 hover:underline disabled:pointer-events-none disabled:opacity-50"
                    >
                      立即注册
                    </button>
                  </>
                ) : (
                  <>
                    已有账号？{" "}
                    <button
                      type="button"
                      disabled={submitting}
                      onClick={() => handleModeChange("login")}
                      className="cursor-pointer font-medium text-foreground underline-offset-4 transition-colors duration-150 hover:underline disabled:pointer-events-none disabled:opacity-50"
                    >
                      去登录
                    </button>
                  </>
                )}
              </div>
            </form>
          </div>
        </div>

        {/* Desktop bottom balance spacer aligned with right-column footer */}
        <div aria-hidden="true" className="hidden h-8 lg:block" />
      </div>

      {/* Right column: desktop-only Agent Core collaboration architecture */}
      <LoginAgentShowcase />
    </main>
  );
}
