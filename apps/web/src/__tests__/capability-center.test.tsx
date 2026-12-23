import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ModalHostProvider } from "@/components/modal/ModalHost";
import { SettingsModal } from "@/features/settings/SettingsModal";
import type { AuthSession } from "@/lib/api";

if (typeof window !== "undefined" && typeof window.PointerEvent === "undefined") {
  (window as unknown as { PointerEvent: typeof MouseEvent }).PointerEvent = MouseEvent;
}

const SESSION: AuthSession = {
  token: "tok",
  tenantId: "ten_1",
  workspaceId: "ws_1",
  principalId: "usr_1",
  email: "qa@example.com",
  displayName: "QA User",
};

function renderWithProviders(ui: React.ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <ModalHostProvider>{ui}</ModalHostProvider>
    </QueryClientProvider>,
  );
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
              skill_id: "sk_builtin",
              scope: "builtin",
              slug: "docx-ooxml-author",
              name: "docx-ooxml-author",
              description: "生成与修订可编辑 DOCX 文档",
              allowed_tools: [],
              active_version: "sha256:0000111122223333",
              enabled: true,
              source_type: "builtin",
            },
            {
              skill_id: "sk_1",
              scope: "personal",
              slug: "release-notes",
              name: "release-notes",
              description: "整理发布说明",
              allowed_tools: [],
              active_version: "sha256:abcdef1234567890",
              enabled: true,
              source_type: "zip",
            },
          ]),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.endsWith("/skills/sk_1") && method === "PATCH") {
        return new Response(
          JSON.stringify({
            skill_id: "sk_1",
            scope: "personal",
            slug: "release-notes",
            name: "release-notes",
            description: "整理发布说明",
            allowed_tools: [],
            active_version: "sha256:abcdef1234567890",
            enabled: false,
            source_type: "zip",
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.endsWith("/skills/sk_1/versions") && method === "GET") {
        return new Response("[]", { status: 200, headers: { "Content-Type": "application/json" } });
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
      if (url.endsWith("/connectors/catalog") && method === "GET") {
        return new Response(
          JSON.stringify([
            {
              template_id: "tpl_ticketops",
              slug: "ticketops",
              display_name: "TicketOps MCP",
              description: "已安装模板应被排除",
              category: "mcp",
              category_label: "通用协议接入",
              brand_key: "mcp",
              source_badge: "HTTP",
              transport: "streamable_http",
              auth_type: "bearer",
              default_endpoint_url: "https://mcp.example.com/mcp",
            },
            {
              template_id: "tpl_parallel",
              slug: "parallel_web",
              display_name: "Parallel 联网检索",
              description: "接入 Parallel MCP 实时网页搜索与内容提取能力",
              category: "search",
              category_label: "联网与检索",
              brand_key: "parallel",
              source_badge: "MCP",
              transport: "streamable_http",
              auth_type: "bearer",
              default_endpoint_url: "https://mcp.parallel.ai/mcp",
            },
          ]),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.endsWith("/connectors/definitions") && method === "GET") {
        return new Response("[]", { status: 200, headers: { "Content-Type": "application/json" } });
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
      if (url.includes("/connectors/installations/cinst_1/grants") && method === "GET") {
        return new Response("[]", { status: 200, headers: { "Content-Type": "application/json" } });
      }
      return new Response("[]", { status: 200, headers: { "Content-Type": "application/json" } });
    });

    renderWithProviders(<SettingsModal session={SESSION} resolve={() => {}} dismiss={() => {}} />);

    // 1. Extensions tab -> Skills (card grid hides raw sha256, switch calls PATCH, detail modal shows sha256 & sandbox test)
    fireEvent.click(screen.getByRole("tab", { name: "扩展能力" }));
    await waitFor(() => expect(screen.getByText("release-notes")).toBeInTheDocument());
    expect(screen.getByText("docx-ooxml-author")).toBeInTheDocument();
    expect(screen.queryByText(/sha256:/)).not.toBeInTheDocument();
    expect(screen.getByTestId("skill-import-card-zip")).toBeInTheDocument();
    expect(screen.getByTestId("skill-import-card-git")).toBeInTheDocument();
    expect(screen.getByTestId("skill-import-card-upload")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("switch", { name: "停用 release-notes" }));
    await waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        expect.stringMatching(/\/skills\/sk_1$/),
        expect.objectContaining({ method: "PATCH" }),
      ),
    );

    fireEvent.click(screen.getByTestId("skill-card-release-notes"));
    await waitFor(() => expect(screen.getByTestId("skill-detail-modal")).toBeInTheDocument());
    expect(screen.getByText(/sha256:abcdef/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "沙箱校验" }));
    await waitFor(() => expect(screen.getByText(/沙箱只读校验通过/)).toBeInTheDocument());
    fireEvent.keyDown(document.body, { key: "Escape" });

    // Open AddSkillModal via toolbar button
    fireEvent.click(screen.getByRole("button", { name: "添加技能" }));
    await waitFor(() => expect(screen.getByRole("tab", { name: "ZIP 技能包" })).toBeInTheDocument());
    expect(screen.getByRole("tab", { name: "Git 仓库" })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "编写规范" })).toBeInTheDocument();
    fireEvent.keyDown(document.body, { key: "Escape" });

    // 2. Extensions -> Connectors sub-tab (no raw tool chips on card surface, detail modal reveals tools, catalog filters installed slugs)
    fireEvent.click(screen.getByRole("tab", { name: "连接的服务" }));
    await waitFor(() => expect(screen.getByTestId("connector-card-ticketops")).toBeInTheDocument());
    expect(screen.queryByText("lookup_ticket")).not.toBeInTheDocument();
    expect(screen.getByTestId("connector-template-parallel_web")).toBeInTheDocument();
    expect(screen.queryByTestId("connector-template-ticketops")).not.toBeInTheDocument();

    // Open detail modal -> reveals tools
    fireEvent.click(screen.getByTestId("connector-card-ticketops"));
    await waitFor(() => expect(screen.getByText("lookup_ticket")).toBeInTheDocument());
    expect(screen.getByText("create_ticket")).toBeInTheDocument();
    expect(screen.queryByText(/需审批/)).not.toBeInTheDocument();
    fireEvent.keyDown(document.body, { key: "Escape" });

    // Search filters catalog
    fireEvent.change(screen.getByLabelText("搜索连接器"), { target: { value: "parallel" } });
    await waitFor(() => {
      expect(screen.getByTestId("connector-template-parallel_web")).toBeInTheDocument();
      expect(screen.queryByTestId("connector-card-ticketops")).not.toBeInTheDocument();
    });

    // Click 连接 opens connect modal
    fireEvent.click(screen.getByRole("button", { name: "连接" }));
    await waitFor(() => expect(screen.getByText("保存并连接")).toBeInTheDocument());
    fireEvent.keyDown(document.body, { key: "Escape" });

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
