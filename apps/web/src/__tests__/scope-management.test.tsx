import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ModalHostProvider } from "@/components/modal/ModalHost";
import { CredentialsPanel } from "@/features/capabilities/CredentialsPanel";
import { GroupsHomeView } from "@/features/groups/GroupsHomeView";
import { ScopeManagementModal } from "@/features/management/ScopeManagementModal";
import { WorkflowsHomeView } from "@/features/workflows/WorkflowsHomeView";
import type { AuthSession, GroupItem, ProjectItem, WorkflowListItem } from "@/lib/api";

const SESSION: AuthSession = {
  token: "tok",
  principalId: "usr_li",
  email: "li@acme.local",
  displayName: "李四",
  tenantId: "ten_acme",
  workspaceId: "ws_li",
  tenantName: "某某科技",
  role: "org_owner",
};

const PROJECTS: ProjectItem[] = [
  {
    project_id: "proj_a",
    tenant_id: "ten_acme",
    workspace_id: "ws_li",
    name: "智能研发项目",
    description: "核心平台研发",
    my_role: "project_owner",
  },
  {
    project_id: "proj_b",
    tenant_id: "ten_acme",
    workspace_id: "ws_li",
    name: "数据分析项目",
    description: "BI 分析",
    my_role: "viewer",
  },
];

function wrap(node: React.ReactNode) {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return <QueryClientProvider client={qc}>{node}</QueryClientProvider>;
}

afterEach(() => {
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

describe("M4: Shared ScopeManagementModal & Scoped Group/Workflow Lists", () => {
  it("switches across Organization, Project (Owner vs Viewer), and Personal scopes driven by /authz/effective", async () => {
    const user = userEvent.setup();
    const createdLinks: Array<Record<string, unknown>> = [];

    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        const method = init?.method ?? "GET";

        if (url.startsWith("/api/v1/authz/effective")) {
          if (url.includes("project_id=proj_a")) {
            return new Response(
              JSON.stringify({
                tenant_id: "ten_acme",
                principal_id: "usr_li",
                org_role: "member",
                org_permissions: { "org.manage_public_knowledge": false, "org.govern_projects": false },
                project_id: "proj_a",
                project_role: "project_owner",
                project_permissions: {
                  "project.manage_members": true,
                  "project.manage_resources": true,
                  "project.manage_policies": true,
                  "project.transfer_ownership": true,
                  "project.delete": true,
                },
                effective_policy: {
                  tenant_id: "ten_acme",
                  project_id: "proj_a",
                  allow_member_project_creation: true,
                  allow_personal_connectors: true,
                  allow_stdio_mcp: false,
                  allowed_model_ids: null,
                  blocked_tool_patterns: ["prod_*"],
                  blocked_connector_targets: ["prod"],
                  max_workflow_loop_iterations: 10,
                  enforce_credential_reveal_ban: true,
                },
              }),
              { status: 200 },
            );
          }
          if (url.includes("project_id=proj_b")) {
            return new Response(
              JSON.stringify({
                tenant_id: "ten_acme",
                principal_id: "usr_li",
                org_role: "member",
                org_permissions: { "org.manage_public_knowledge": false, "org.govern_projects": false },
                project_id: "proj_b",
                project_role: "viewer",
                project_permissions: {
                  "project.manage_members": false,
                  "project.manage_resources": false,
                  "project.manage_policies": false,
                  "project.transfer_ownership": false,
                  "project.delete": false,
                },
                effective_policy: {
                  tenant_id: "ten_acme",
                  project_id: "proj_b",
                  allow_member_project_creation: true,
                  allow_personal_connectors: false,
                  allow_stdio_mcp: false,
                  allowed_model_ids: null,
                  blocked_tool_patterns: [],
                  blocked_connector_targets: ["prod"],
                  max_workflow_loop_iterations: 5,
                  enforce_credential_reveal_ban: true,
                },
              }),
              { status: 200 },
            );
          }
          return new Response(
            JSON.stringify({
              tenant_id: "ten_acme",
              principal_id: "usr_li",
              org_role: "org_owner",
              org_permissions: {
                "org.transfer_ownership": true,
                "org.delete": true,
                "org.manage_members": true,
                "org.manage_public_knowledge": true,
                "org.manage_public_skills": true,
                "org.manage_public_connectors": true,
                "org.manage_policies": true,
                "org.govern_projects": true,
              },
              project_id: null,
              project_role: null,
              project_permissions: {},
              effective_policy: {
                tenant_id: "ten_acme",
                project_id: null,
                allow_member_project_creation: true,
                allow_personal_connectors: true,
                allow_stdio_mcp: false,
                allowed_model_ids: null,
                blocked_tool_patterns: [],
                blocked_connector_targets: ["prod"],
                max_workflow_loop_iterations: 10,
                enforce_credential_reveal_ban: true,
              },
            }),
            { status: 200 },
          );
        }

        if (url.startsWith("/api/v1/tenants/members")) {
          return new Response(
            JSON.stringify([
              { principal_id: "usr_li", role: "org_owner", display_name: "李四", email: "li@acme.local" },
              { principal_id: "usr_wang", role: "member", display_name: "王五", email: "wang@acme.local" },
            ]),
            { status: 200 },
          );
        }

        if (url.startsWith("/api/v1/tenants/projects/directory")) {
          return new Response(
            JSON.stringify([
              {
                project_id: "proj_orphan",
                tenant_id: "ten_acme",
                workspace_id: "ws_1",
                name: "待交接项目",
                description: "",
                archived: false,
                pending_owner_reassignment: true,
                member_count: 2,
                owner_count: 0,
              },
            ]),
            { status: 200 },
          );
        }

        if (url.includes("/projects/proj_a/members")) {
          return new Response(
            JSON.stringify([
              { project_id: "proj_a", principal_id: "usr_li", role: "project_owner", display_name: "李四", email: "li@acme.local" },
            ]),
            { status: 200 },
          );
        }

        if (url.includes("/projects/proj_b/members")) {
          return new Response(
            JSON.stringify([
              { project_id: "proj_b", principal_id: "usr_li", role: "viewer", display_name: "李四", email: "li@acme.local" },
            ]),
            { status: 200 },
          );
        }

        if (url.startsWith("/api/v1/knowledge/spaces")) {
          return new Response(
            JSON.stringify([
              { space_id: "kb_org", name: "企业制度库", visibility: "tenant", project_id: null },
              { space_id: "kb_proj_a", name: "研发设计文档", visibility: "project", project_id: "proj_a" },
            ]),
            { status: 200 },
          );
        }

        if (url.startsWith("/api/v1/resource-links") && method === "GET") {
          return new Response(JSON.stringify(createdLinks), { status: 200 });
        }

        if (url.startsWith("/api/v1/resource-links") && method === "POST") {
          const payload = JSON.parse(String(init?.body ?? "{}"));
          const created = {
            link_id: "lnk_1",
            tenant_id: "ten_acme",
            source_scope_type: "organization",
            source_project_id: null,
            created_by: "usr_li",
            created_at: "2026-12-14T00:00:00Z",
            updated_at: "2026-12-14T00:00:00Z",
            ...payload,
          };
          createdLinks.push(created);
          return new Response(JSON.stringify(created), { status: 201 });
        }

        return new Response(JSON.stringify([]), { status: 200 });
      }),
    );

    render(
      wrap(
        <ScopeManagementModal
          session={SESSION}
          projects={PROJECTS}
          isOrgSpace={true}
          initialScopeType="organization"
          resolve={vi.fn()}
          dismiss={vi.fn()}
        />,
      ),
    );

    const modalEl = screen.getByTestId("scope-management-modal");
    expect(modalEl.className).toContain("h-[min(78dvh,640px)]");

    // Org Overview shows metadata-only governance project directory & pending owner handover badge
    await waitFor(() => expect(screen.getByTestId("org-governance-project-directory")).toBeInTheDocument());
    await waitFor(() => expect(screen.getByText("待交接项目")).toBeInTheDocument());
    expect(screen.getByText("待指派 Owner")).toBeInTheDocument();
    expect(screen.getByTestId("scope-danger-zone")).toBeInTheDocument();

    // Switch scope to Project A (project_owner) -> Knowledge tab shows cross-project resource links
    const switcher = screen.getByRole("combobox", { name: "切换管理作用域" });
    await user.click(switcher);
    await user.click(screen.getByRole("option", { name: "项目 · 智能研发项目" }));

    await waitFor(() => expect(screen.getByTestId("scope-role-badge")).toHaveTextContent("Owner"));
    await user.click(screen.getByTestId("scope-tab-knowledge"));
    await waitFor(() => expect(screen.getByText("研发设计文档")).toBeInTheDocument());
    expect(screen.getByTestId("resource-links-knowledge_space")).toBeInTheDocument();

    // Switch scope to Project B (viewer) -> Danger zone & invite button MUST NOT render
    await user.click(screen.getByRole("combobox", { name: "切换管理作用域" }));
    await user.click(screen.getByRole("option", { name: "项目 · 数据分析项目" }));
    await waitFor(() => expect(screen.getByTestId("scope-role-badge")).toHaveTextContent("Viewer"));
    await user.click(screen.getByTestId("scope-tab-members"));
    await waitFor(() => expect(screen.getByTestId("scope-members-panel")).toBeInTheDocument());
    expect(screen.queryByTestId("scope-invite-member-btn")).not.toBeInTheDocument();

    // Switch scope to Personal -> Members & Policies tabs are hidden
    await user.click(screen.getByRole("combobox", { name: "切换管理作用域" }));
    await user.click(screen.getByRole("option", { name: "个人工作空间" }));
    await waitFor(() => expect(screen.queryByTestId("scope-tab-members")).not.toBeInTheDocument());
    expect(screen.queryByTestId("scope-tab-policies")).not.toBeInTheDocument();
  });

  it("renders scope paths, multi-project linked badges, project filters, and creation context inheritance on Group & Workflow lists", async () => {
    const user = userEvent.setup();
    const fetchedUrls: string[] = [];
    const createdWorkflowPayloads: Array<Record<string, unknown>> = [];

    const groups: GroupItem[] = [
      {
        group_id: "grp_1",
        tenant_id: "ten_acme",
        workspace_id: "ws_li",
        scope: "project",
        project_id: "proj_a",
        project_name: "智能研发项目",
        linked_project_ids: ["proj_b"],
        linked_project_names: ["数据分析项目"],
        execution_source_summary: "项目智能研发项目上下文",
        conversation_id: "c1",
        default_branch_id: "b1",
        name: "架构评审群",
        description: "评审后端架构",
        default_agent_id: null,
        knowledge_space_ids: [],
        connector_ids: [],
        max_collab_rounds: 3,
        max_concurrency: 2,
        max_delegation_depth: 2,
        token_budget: 20000,
        archived: false,
        created_by: "usr_li",
        created_at: "2026-12-14T10:00:00Z",
        updated_at: "2026-12-14T10:00:00Z",
        agent_count: 3,
        member_count: 2,
      },
    ];

    const workflows: WorkflowListItem[] = [
      {
        workflow_id: "wf_1",
        tenant_id: "ten_acme",
        workspace_id: "ws_li",
        project_id: "proj_a",
        project_name: "智能研发项目",
        linked_project_ids: ["proj_b"],
        linked_project_names: ["数据分析项目"],
        owner_principal_id: "usr_li",
        visibility: "project",
        name: "自动化发布流程",
        description: "构建与检查",
        draft_dsl: { name: "自动化发布流程", nodes: [], edges: [] },
        latest_version_num: 1,
        published_version_id: "v1",
        published_version_num: 1,
        publication_state: "published",
        external_usage: [],
        source_conversation_id: null,
        source_branch_id: null,
        archived: false,
        created_at: "2026-12-14T10:00:00Z",
        updated_at: "2026-12-14T10:00:00Z",
        definition_status: "published",
        node_count: 4,
        schedule_status: "none",
        latest_run_status: "COMPLETED",
        latest_trigger_type: "schedule",
      },
    ];

    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        const method = init?.method ?? "GET";
        fetchedUrls.push(`${method} ${url}`);
        if (method === "GET" && url.startsWith("/api/v1/groups")) {
          return new Response(JSON.stringify(groups), { status: 200 });
        }
        if (method === "GET" && url.startsWith("/api/v1/workflows")) {
          return new Response(JSON.stringify(workflows), { status: 200 });
        }
        if (method === "POST" && url.startsWith("/api/v1/workflows")) {
          const payload = JSON.parse(String(init?.body ?? "{}"));
          createdWorkflowPayloads.push(payload);
          return new Response(JSON.stringify({ ...workflows[0], workflow_id: "wf_new" }), { status: 201 });
        }
        return new Response(JSON.stringify([]), { status: 200 });
      }),
    );

    const onCreateGroup = vi.fn();
    const { unmount } = render(
      wrap(
        <GroupsHomeView
          session={SESSION}
          projects={PROJECTS}
          activeProjectId="proj_a"
          pinnedGroupIds={[]}
          onTogglePin={vi.fn()}
          onSelectGroup={vi.fn()}
          onCreateGroup={onCreateGroup}
        />,
      ),
    );

    await waitFor(() => expect(screen.getByText("架构评审群")).toBeInTheDocument());
    expect(screen.getByTestId("group-scope-badge-grp_1")).toHaveTextContent("项目 · 智能研发项目");
    expect(screen.getByTestId("group-linked-badge-grp_1")).toHaveTextContent("关联 数据分析项目");
    expect(fetchedUrls.some((u) => u.includes("/api/v1/groups") && u.includes("project_id=proj_a"))).toBe(true);

    // Creation inherits active project filter context
    await user.click(screen.getByTestId("groups-home-create-btn"));
    expect(onCreateGroup).toHaveBeenCalledWith({ scope: "project", projectId: "proj_a" });
    unmount();

    // Now verify WorkflowsHomeView
    const onSelectWorkflow = vi.fn();
    render(
      wrap(
        <ModalHostProvider>
          <WorkflowsHomeView
            session={SESSION}
            projects={PROJECTS}
            activeProjectId="proj_a"
            pinnedWorkflowIds={[]}
            onTogglePin={vi.fn()}
            onSelectWorkflow={onSelectWorkflow}
          />
        </ModalHostProvider>,
      ),
    );

    await waitFor(() => expect(screen.getByText("自动化发布流程")).toBeInTheDocument());
    expect(screen.getByTestId("workflow-scope-badge-wf_1")).toHaveTextContent("项目 · 智能研发项目");
    expect(screen.getByTestId("workflow-linked-badge-wf_1")).toHaveTextContent("关联 数据分析项目");
    expect(screen.getByText(/最近执行（定时）/)).toBeInTheDocument();

    // Clicking 新建工作流 inherits visibility="project" & project_id="proj_a"
    await user.click(screen.getByTestId("workflows-home-create-btn"));
    await waitFor(() => expect(createdWorkflowPayloads.length).toBe(1));
    expect(createdWorkflowPayloads[0]).toMatchObject({
      visibility: "project",
      project_id: "proj_a",
    });
  });

  it("M5: exposes Chrome browser session sync ONLY in personal scope and never in organization or project scope", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response(JSON.stringify([]), { status: 200 })),
    );

    const { unmount } = render(
      wrap(
        <CredentialsPanel
          session={SESSION}
          scopeContext={{ scopeType: "personal", canManage: true }}
        />,
      ),
    );
    await waitFor(() => expect(screen.getByTestId("open-browser-session-sync")).toBeInTheDocument());
    unmount();

    const { unmount: unmountOrg } = render(
      wrap(
        <CredentialsPanel
          session={SESSION}
          scopeContext={{ scopeType: "organization", canManage: true }}
        />,
      ),
    );
    await waitFor(() => expect(screen.getByTestId("credentials-panel")).toBeInTheDocument());
    expect(screen.queryByTestId("open-browser-session-sync")).not.toBeInTheDocument();
    unmountOrg();

    render(
      wrap(
        <CredentialsPanel
          session={SESSION}
          scopeContext={{ scopeType: "project", projectId: "proj_a", canManage: true }}
        />,
      ),
    );
    await waitFor(() => expect(screen.getByTestId("credentials-panel")).toBeInTheDocument());
    expect(screen.queryByTestId("open-browser-session-sync")).not.toBeInTheDocument();
  });
});
