import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { SettingsModal } from "@/features/settings/SettingsModal";
import type { AuthSession } from "@/lib/api";

const SESSION: AuthSession = {
  token: "tok",
  tenantId: "ten_1",
  workspaceId: "ws_1",
  principalId: "usr_1",
  email: "qa@example.com",
  displayName: "QA User",
};

function renderWithQuery(ui: React.ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>);
}

describe("Capability Center tabs inside SettingsModal", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("renders Models, Credentials, Skills, and Connectors tabs and executes live API actions", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      const method = (init?.method || "GET").toUpperCase();
      if (url.endsWith("/model-configs") && method === "GET") {
        return new Response(
          JSON.stringify([
            {
              config_id: "mcfg_1",
              scope: "personal",
              project_id: null,
              model_id: "custom/deepseek",
              display_name: "DeepSeek Online",
              provider: "openai_compatible",
              model_name: "deepseek-chat",
              api_format: "chat_completions",
              base_url: "https://api.example.com/v1",
              credential_id: "cred_1",
              context_window: 128000,
              input_modalities: ["text"],
              reasoning_efforts: [],
              is_default: true,
              enabled: true,
              last_test_status: "ok",
              last_tested_at: "2026-12-13T10:00:00Z",
              created_at: "2026-12-13T10:00:00Z",
              updated_at: "2026-12-13T10:00:00Z",
            },
          ]),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.endsWith("/model-configs/mcfg_1/test") && method === "POST") {
        return new Response(JSON.stringify({ ok: true, latency_ms: 42 }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url.endsWith("/credentials") && method === "GET") {
        return new Response(
          JSON.stringify([
            {
              credential_id: "cred_1",
              name: "个人 OpenAI 密钥",
              credential_type: "api_key",
              scope: "personal",
              project_id: null,
              is_revoked: false,
              version: 2,
            },
          ]),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.endsWith("/skills") && method === "GET") {
        return new Response(
          JSON.stringify([
            {
              skill_id: "sk_1",
              scope: "personal",
              slug: "release-notes",
              name: "release-notes",
              description: "整理发布说明",
              allowed_tools: [],
              active_version: "sha256:abcdef1234567890",
              enabled: true,
            },
          ]),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.endsWith("/skills/sk_1/test") && method === "POST") {
        return new Response(
          JSON.stringify({
            ok: true,
            readable: true,
            read_only_enforced: true,
            mount_path: "/platform-skills/release-notes",
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.endsWith("/connectors/installations") && method === "GET") {
        return new Response(
          JSON.stringify([
            {
              installation: {
                installation_id: "cinst_1",
                definition_id: "cdef_1",
                scope: "organization",
                project_id: null,
                auth_mode: "member_personal",
                service_credential_id: null,
                enabled: true,
                revoked_at: null,
                cached_tools: [
                  { name: "mcp__ticketops__lookup_ticket", remote_name: "lookup_ticket", mutating: false },
                  { name: "mcp__ticketops__create_ticket", remote_name: "create_ticket", mutating: true },
                ],
                last_tested_at: null,
                last_test_status: "ok",
                last_test_error: null,
              },
              definition: {
                definition_id: "cdef_1",
                scope: "organization",
                slug: "ticketops",
                display_name: "TicketOps MCP",
                description: "工单系统",
                transport: "streamable_http",
                endpoint_url: "https://mcp.example.com/mcp",
                stdio_command: null,
                stdio_args: [],
                stdio_env_allowlist: [],
                auth_type: "bearer",
                api_key_header: "X-API-Key",
                oauth_config: {},
                enabled: true,
              },
              my_connection: {
                connection_id: "cconn_1",
                installation_id: "cinst_1",
                principal_id: "usr_1",
                credential_id: "cred_1",
                status: "active",
                account_label: "alice@corp",
                scopes: [],
                token_expires_at: null,
                revoked_at: null,
              },
            },
          ]),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return new Response("[]", { status: 200, headers: { "Content-Type": "application/json" } });
    });

    renderWithQuery(<SettingsModal session={SESSION} resolve={() => {}} dismiss={() => {}} />);

    // 1. Extensions tab -> Skills (hides sha256 by default, reveals in 详情)
    fireEvent.click(screen.getByRole("tab", { name: "扩展能力" }));
    await waitFor(() => expect(screen.getByText("release-notes")).toBeInTheDocument());
    expect(screen.queryByText(/sha256:/)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "详情 release-notes" }));
    fireEvent.click(screen.getByRole("button", { name: "沙箱校验" }));
    await waitFor(() => expect(screen.getByText(/沙箱只读校验通过/)).toBeInTheDocument());

    // 2. Extensions -> Connectors sub-tab (shows authorized tools without CLI approval tags)
    fireEvent.click(screen.getByRole("button", { name: "连接的服务" }));
    await waitFor(() => expect(screen.getByText("TicketOps MCP")).toBeInTheDocument());
    expect(screen.getByText("lookup_ticket")).toBeInTheDocument();
    expect(screen.getByText("create_ticket")).toBeInTheDocument();
    expect(screen.queryByText(/需审批/)).not.toBeInTheDocument();

    // 3. Advanced & Admin tab -> Models & Credentials
    fireEvent.click(screen.getByRole("tab", { name: "高级与管理" }));
    await waitFor(() => expect(screen.getByText("DeepSeek Online")).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: "测试" }));
    await waitFor(() => expect(screen.getByText(/连通正常/)).toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: "凭证保险库" }));
    await waitFor(() => expect(screen.getByText("个人 OpenAI 密钥")).toBeInTheDocument());
    expect(screen.getByText(/v2/)).toBeInTheDocument();

    expect(fetchMock).toHaveBeenCalled();
  });
});
