import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ModalHostProvider } from "@/components/modal/ModalHost";
import {
  addStep,
  availableStepPickerItems,
} from "@/features/workflows/workflowGraph";
import { WorkflowHttpRequestSettings } from "@/features/workflows/WorkflowHttpRequestSettings";
import { buildWorkflowValidationSummary } from "@/features/workflows/workflowValidation";
import type { AuthSession, WorkflowDSL, WorkflowNodeSpec } from "@/lib/api";

const SESSION: AuthSession = {
  token: "test-token",
  tenantId: "ten_1",
  principalId: "usr_1",
  workspaceId: "ws_1",
  displayName: "测试用户",
  email: "tester@acme.local",
};

const SCENARIOS = [
  {
    scenario_id: "xiaohongshu",
    entry_group: "web_collect",
    category: "social",
    category_label: "社媒与内容",
    display_name: "小红书",
    short_label: "社媒",
    description: "复用个人 Chrome 登录态读取小红书笔记页",
    brand_key: "xiaohongshu",
    recommended_auth_mode: "browser_session",
    supported_auth_modes: ["browser_session"],
    default_domains: ["www.xiaohongshu.com", "edith.xiaohongshu.com"],
    login_url: "https://www.xiaohongshu.com",
    default_probe_url: "https://www.xiaohongshu.com/explore",
    default_method: "GET",
    default_url_template: "https://www.xiaohongshu.com/explore",
    default_parse_mode: "auto",
    spa_warning_hint: "若正文为空壳，请复制 cURL 同步请求头",
    supports_shared_scope: false,
  },
  {
    scenario_id: "github_public",
    entry_group: "api_request",
    category: "developer",
    category_label: "代码与开源",
    display_name: "GitHub 公开数据",
    short_label: "GitHub",
    description: "直接拉取 GitHub 公开仓库数据",
    brand_key: "github",
    recommended_auth_mode: "none",
    supported_auth_modes: ["none", "bearer"],
    default_domains: ["api.github.com", "github.com"],
    login_url: "https://github.com/settings/tokens",
    default_probe_url: "https://api.github.com/rate_limit",
    default_method: "GET",
    default_url_template: "https://api.github.com/repos/{{inputs.repo}}",
    default_parse_mode: "json",
    supports_shared_scope: true,
  },
];

describe("Workflow HTTP Request node graph, validation & preflight UI", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("exposes two plain-language HTTP entries in step picker and creates distinct http_request nodes", () => {
    const baseDsl: WorkflowDSL = {
      name: "HTTP 测试流程",
      nodes: [{ id: "in1", type: "input", title: "输入" }],
      edges: [],
    };
    const items = availableStepPickerItems(baseDsl, true);
    const webItem = items.find((i) => i.key === "http_web_collect");
    const apiItem = items.find((i) => i.key === "http_api_request");
    expect(webItem?.label).toBe("网页与社媒采集");
    expect(apiItem?.label).toBe("数据接口请求");

    const afterWeb = addStep(baseDsl, {
      type: "http_request",
      id: "web_1",
      source: "in1",
      httpEntryKind: "web_collect",
    });
    const webNode = afterWeb.nodes.find((n) => n.id === "web_1");
    expect(webNode?.type).toBe("http_request");
    expect(webNode?.http_entry_kind).toBe("web_collect");
    expect(webNode?.http_scenario).toBe("xiaohongshu");

    const afterApi = addStep(afterWeb, {
      type: "http_request",
      id: "api_1",
      source: "web_1",
      httpEntryKind: "api_request",
    });
    const apiNode = afterApi.nodes.find((n) => n.id === "api_1");
    expect(apiNode?.type).toBe("http_request");
    expect(apiNode?.http_entry_kind).toBe("api_request");
    expect(apiNode?.http_scenario).toBe("github_public");
    expect(apiNode?.http_auth_mode).toBe("none");
  });

  it("flags legacy http_request nodes as disabled_node_type errors and disables picker entries", () => {
    const dsl: WorkflowDSL = {
      name: "校验测试",
      nodes: [
        { id: "in1", type: "input", title: "输入" },
        {
          id: "h1",
          type: "http_request",
          title: "历史接口请求",
          http_auth_mode: "connector",
          http_url: "https://api.example.com/v1?api_key=leak123",
          http_headers: { Cookie: "sid=leak" },
        },
      ],
      edges: [{ source: "in1", target: "h1" }],
    };
    const summary = buildWorkflowValidationSummary(dsl, undefined, true);
    const h1Issues = summary.byNode.get("h1") ?? [];
    const codes = new Set(h1Issues.map((i) => i.code));
    expect(codes.has("disabled_node_type")).toBe(true);
    expect(h1Issues.find((i) => i.code === "disabled_node_type")?.severity).toBe("error");
    const items = availableStepPickerItems(dsl, false);
    expect(items.find((i) => i.key === "http_api_request")?.disabled).toBe(true);
    expect(items.find((i) => i.key === "http_web_collect")?.disabled).toBe(true);
  });

  it("runs preflight detection and shows expired Chrome session recovery actions", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
      if (url.includes("/connectors/http-scenarios")) {
        return new Response(JSON.stringify(SCENARIOS), { status: 200, headers: { "Content-Type": "application/json" } });
      }
      if (url.includes("/connectors/http-preflight")) {
        return new Response(
          JSON.stringify({
            status: "session_expired",
            recommended_action: "refresh_chrome_session",
            message: "「Chrome · 小红书」的 Chrome 登录态已失效，请重新登录后刷新登录态。",
            scenario_id: "xiaohongshu",
            target_host: "www.xiaohongshu.com",
            target_domains: ["www.xiaohongshu.com"],
            login_url: "https://www.xiaohongshu.com",
            recommended_auth_mode: "browser_session",
            forbid_personal: false,
            cdp_status: { enabled: true, reachable: false },
            selected_connector: {
              installation_id: "cinst_xhs_1",
              definition_id: "cdef_xhs_1",
              slug: "chrome_xhs",
              display_name: "Chrome · 小红书",
              transport: "http_session",
              auth_type: "browser_session",
              auth_mode: "personal_secret",
              scope: "personal",
              project_id: null,
              endpoint_url: "https://www.xiaohongshu.com/explore",
              probe_url: "https://www.xiaohongshu.com/explore",
              allowed_domains: ["www.xiaohongshu.com"],
              scenario_id: "xiaohongshu",
              connection_id: "cconn_1",
              credential_id: "cred_1",
              connection_status: "expired",
              last_test_status: "error",
              last_test_error: "HTTP 401",
              last_tested_at: null,
              browser_meta: {
                credential_id: "cred_1",
                allowed_domains: ["www.xiaohongshu.com"],
                cookie_count: 3,
                synced_at: "2026-12-28T01:00:00Z",
                expires_at: null,
              },
              matches_target: true,
              scope_allowed: true,
            },
            test_result: null,
            warnings: [],
            candidates: [],
            scope_restricted_candidates: [],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return new Response("{}", { status: 200, headers: { "Content-Type": "application/json" } });
    });

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const onUpdateNode = vi.fn();
    const spec: WorkflowNodeSpec = {
      id: "web_1",
      type: "http_request",
      title: "小红书采集",
      http_entry_kind: "web_collect",
      http_scenario: "xiaohongshu",
      http_auth_mode: "connector",
      connector_id: "cinst_xhs_1",
      http_method: "GET",
      http_url: "https://www.xiaohongshu.com/explore",
      http_parse_mode: "auto",
    };

    render(
      <QueryClientProvider client={qc}>
        <ModalHostProvider>
          <WorkflowHttpRequestSettings
            session={SESSION}
            spec={spec}
            workflowVisibility="personal"
            scopedVariables={[]}
            onUpdateNode={onUpdateNode}
          />
        </ModalHostProvider>
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId("http-preflight-status-card")).toHaveAttribute("data-status", "session_expired");
    });
    expect(screen.getByText(/Chrome 登录态已失效/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /刷新 Chrome 登录态/ })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /前往站点登录/ })).toHaveAttribute("href", "https://www.xiaohongshu.com");

    // Clicking "测试连接" re-triggers live preflight
    fireEvent.click(screen.getByTestId("http-preflight-test-btn"));
    await waitFor(() => {
      const preflightCalls = fetchMock.mock.calls.filter((c) => String(c[0]).includes("/connectors/http-preflight"));
      expect(preflightCalls.length).toBeGreaterThanOrEqual(2);
    });
  });
});
