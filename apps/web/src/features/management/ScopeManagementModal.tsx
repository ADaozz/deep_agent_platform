"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  Archive,
  BookOpen,
  Boxes,
  Building2,
  Cpu,
  FolderKanban,
  KeyRound,
  LayoutGrid,
  Loader2,
  Lock,
  MessageSquare,
  Plug,
  Plus,
  Shield,
  Trash2,
  UserCheck,
  UserRound,
  Users,
  Workflow,
} from "lucide-react";
import React, { useEffect, useMemo, useState } from "react";

import type { ModalComponentProps } from "@/components/modal/ModalHost";
import { SelectMenu } from "@/components/ui/select-menu";
import { UserAvatar } from "@/components/ui/user-avatar";
import { ConnectorsPanel } from "@/features/capabilities/ConnectorsPanel";
import { CredentialsPanel } from "@/features/capabilities/CredentialsPanel";
import { ModelsPanel } from "@/features/capabilities/ModelsPanel";
import { type PanelScopeContext, SkillsPanel } from "@/features/capabilities/SkillsPanel";
import { ResourceLinksSection } from "@/features/management/ResourceLinksSection";
import {
  type AuthSession,
  type ProjectItem,
  type ProjectMemberItem,
  type ResourceScopeType,
  addProjectMember,
  addTenantMember,
  connectorsApi,
  deleteCurrentTenant,
  deleteProject,
  fetchEffectiveAuthz,
  fetchGovernanceProjectDirectory,
  fetchOrgPolicy,
  fetchProjectMembers,
  fetchProjectPolicy,
  fetchTenantMembers,
  governanceArchiveProject,
  governanceReassignProjectOwner,
  groupsApi,
  knowledgeApi,
  removeProjectMember,
  removeTenantMember,
  skillsApi,
  transferOrgOwnership,
  transferProjectOwnership,
  updateOrgPolicy,
  updateProject,
  updateProjectMemberRole,
  updateProjectPolicy,
  updateTenantMemberRole,
  workflowsApi,
} from "@/lib/api";
import { cn } from "@/lib/utils";

export type ScopeManagementTab =
  | "overview"
  | "members"
  | "knowledge"
  | "skills"
  | "connectors"
  | "credentials"
  | "groups"
  | "workflows"
  | "policies";

export interface ScopeManagementModalProps {
  session: AuthSession;
  projects: ProjectItem[];
  isOrgSpace: boolean;
  initialScopeType?: ResourceScopeType;
  initialProjectId?: string | null;
  initialTab?: ScopeManagementTab;
  onSelectGroup?: (groupId: string) => void;
  onSelectWorkflow?: (workflowId: string) => void;
  onDataChanged?: () => void;
  onTenantDeleted?: () => void;
}

const ROLE_LABELS: Record<string, string> = {
  org_owner: "Owner",
  org_admin: "Admin",
  member: "Member",
  project_owner: "Owner",
  project_admin: "Admin",
  editor: "Editor",
  viewer: "Viewer",
};

function parseCsvList(input: string): string[] {
  return input
    .split(/[,\n]/)
    .map((s) => s.trim())
    .filter(Boolean);
}

export function ScopeManagementModal({
  session,
  projects,
  isOrgSpace,
  initialScopeType,
  initialProjectId = null,
  initialTab = "overview",
  onSelectGroup,
  onSelectWorkflow,
  onDataChanged,
  onTenantDeleted,
  dismiss,
}: ScopeManagementModalProps & ModalComponentProps<void>) {
  const queryClient = useQueryClient();

  const defaultScopeType: ResourceScopeType =
    initialScopeType ?? (initialProjectId ? "project" : isOrgSpace ? "organization" : "personal");

  const [scopeType, setScopeType] = useState<ResourceScopeType>(defaultScopeType);
  const [selectedProjectId, setSelectedProjectId] = useState<string | null>(
    defaultScopeType === "project" ? (initialProjectId ?? projects[0]?.project_id ?? null) : null,
  );
  const [tab, setTab] = useState<ScopeManagementTab>(initialTab);
  const [credSubTab, setCredSubTab] = useState<"credentials" | "models">("credentials");
  const [feedback, setFeedback] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  // Member invite form state
  const [inviting, setInviting] = useState(false);
  const [invitePrincipalId, setInvitePrincipalId] = useState("");
  const [inviteOrgRole, setInviteOrgRole] = useState<"org_owner" | "org_admin" | "member">("member");
  const [inviteProjRole, setInviteProjRole] = useState<ProjectMemberItem["role"]>("editor");

  // Knowledge create form state
  const [newSpaceName, setNewSpaceName] = useState("");

  // Project edit & ownership transfer state
  const [projectNameDraft, setProjectNameDraft] = useState("");
  const [projectDescDraft, setProjectDescDraft] = useState("");
  const [transferTarget, setTransferTarget] = useState("");
  const [reassignTargets, setReassignTargets] = useState<Record<string, string>>({});

  // Policy draft state
  const [policyAllowProjectCreate, setPolicyAllowProjectCreate] = useState(true);
  const [policyAllowPersonalConn, setPolicyAllowPersonalConn] = useState(true);
  const [policyAllowStdio, setPolicyAllowStdio] = useState(false);
  const [policyBlockedTools, setPolicyBlockedTools] = useState("");
  const [policyApprovalTools, setPolicyApprovalTools] = useState("");
  const [policyBlockedTargets, setPolicyBlockedTargets] = useState("");
  const [policyAllowedModels, setPolicyAllowedModels] = useState("");
  const [policyMaxLoop, setPolicyMaxLoop] = useState("10");

  const activeProject = useMemo(
    () => (scopeType === "project" ? projects.find((p) => p.project_id === selectedProjectId) ?? null : null),
    [scopeType, projects, selectedProjectId],
  );

  useEffect(() => {
    if (activeProject) {
      setProjectNameDraft(activeProject.name);
      setProjectDescDraft(activeProject.description || "");
    }
  }, [activeProject]);

  // Reset tab if switching into Personal scope from a hidden tab
  useEffect(() => {
    if (scopeType === "personal" && (tab === "members" || tab === "policies")) {
      setTab("overview");
    }
  }, [scopeType, tab]);

  const { data: authz, refetch: refetchAuthz } = useQuery({
    queryKey: ["effective-authz", session.tenantId, session.principalId, activeProject?.project_id ?? "none"],
    queryFn: () => fetchEffectiveAuthz(session, activeProject?.project_id ?? null),
  });

  const { data: orgMembers = [], refetch: refetchOrgMembers } = useQuery({
    queryKey: ["tenant-members", session.tenantId],
    queryFn: () => fetchTenantMembers(session),
    enabled: scopeType === "organization" || scopeType === "project",
  });

  const { data: projectMembers = [], refetch: refetchProjectMembers } = useQuery({
    queryKey: ["project-members", session.tenantId, session.principalId, activeProject?.project_id],
    queryFn: () => fetchProjectMembers(session, activeProject!.project_id),
    enabled: scopeType === "project" && !!activeProject,
  });

  const isOrgGov = Boolean(authz?.org_permissions?.["org.govern_projects"]);
  const { data: govProjects = [], refetch: refetchGovProjects } = useQuery({
    queryKey: ["gov-project-directory", session.tenantId],
    queryFn: () => fetchGovernanceProjectDirectory(session, true),
    enabled: scopeType === "organization" && isOrgGov,
  });

  const { data: orgPolicyRes, refetch: refetchOrgPolicy } = useQuery({
    queryKey: ["org-policy", session.tenantId],
    queryFn: () => fetchOrgPolicy(session),
    enabled: scopeType === "organization" && tab === "policies",
  });

  const { data: projPolicyRes, refetch: refetchProjPolicy } = useQuery({
    queryKey: ["project-policy", session.tenantId, activeProject?.project_id],
    queryFn: () => fetchProjectPolicy(session, activeProject!.project_id),
    enabled: scopeType === "project" && !!activeProject && tab === "policies",
  });

  // Sync policy drafts when loaded
  useEffect(() => {
    if (scopeType === "organization" && orgPolicyRes) {
      const p = orgPolicyRes.effective;
      setPolicyAllowProjectCreate(p.allow_member_project_creation);
      setPolicyAllowPersonalConn(p.allow_personal_connectors);
      setPolicyAllowStdio(p.allow_stdio_mcp);
      setPolicyBlockedTools(p.blocked_tool_patterns.join(", "));
      setPolicyApprovalTools(p.require_approval_tool_patterns.join(", "));
      setPolicyBlockedTargets(p.blocked_connector_targets.join(", "));
      setPolicyAllowedModels(p.allowed_model_ids ? p.allowed_model_ids.join(", ") : "");
      setPolicyMaxLoop(String(p.max_workflow_loop_iterations));
    } else if (scopeType === "project" && projPolicyRes) {
      const eff = projPolicyRes.effective;
      const pp = projPolicyRes.project_policy;
      setPolicyAllowPersonalConn(pp?.allow_personal_connectors ?? eff.allow_personal_connectors);
      setPolicyAllowStdio(pp?.allow_stdio_mcp ?? eff.allow_stdio_mcp);
      setPolicyBlockedTools((pp?.blocked_tool_patterns ?? []).join(", "));
      setPolicyApprovalTools((pp?.require_approval_tool_patterns ?? []).join(", "));
      setPolicyBlockedTargets((pp?.blocked_connector_targets ?? []).join(", "));
      setPolicyAllowedModels(pp?.allowed_model_ids ? pp.allowed_model_ids.join(", ") : "");
      setPolicyMaxLoop(String(pp?.max_workflow_loop_iterations ?? eff.max_workflow_loop_iterations));
    }
  }, [scopeType, orgPolicyRes, projPolicyRes]);

  const { data: allSpaces = [], refetch: refetchSpaces } = useQuery({
    queryKey: ["knowledge-spaces", session.tenantId, session.principalId, activeProject?.project_id ?? "all"],
    queryFn: () => knowledgeApi(session).listSpaces(activeProject?.project_id ?? undefined),
    enabled: tab === "knowledge",
  });

  const { data: allSkills = [] } = useQuery({
    queryKey: ["skills", session.tenantId, "all-for-links"],
    queryFn: () => skillsApi(session).list(),
    enabled: scopeType === "project" && tab === "skills",
  });

  const { data: allConnectors = [] } = useQuery({
    queryKey: ["connectors", session.tenantId],
    queryFn: () => connectorsApi(session).listInstallations(),
    enabled: scopeType === "project" && tab === "connectors",
  });

  const { data: allGroups = [] } = useQuery({
    queryKey: ["groups-list-all", session.tenantId, session.principalId],
    queryFn: () => groupsApi(session).list(false),
    enabled: tab === "groups",
  });

  const { data: allWorkflows = [] } = useQuery({
    queryKey: ["workflows-list-all", session.tenantId, session.principalId, session.workspaceId],
    queryFn: () => workflowsApi(session).list(false),
    enabled: tab === "workflows",
  });

  // Permission flags strictly driven by server /authz/effective (dot-separated OrgPermission / ProjectPermission keys)
  const canManageScopeResources = useMemo(() => {
    if (scopeType === "personal") return true;
    if (!authz) return false;
    if (scopeType === "organization") {
      return Boolean(
        authz.org_permissions["org.manage_public_knowledge"] ||
          authz.org_permissions["org.manage_public_skills"] ||
          authz.org_permissions["org.manage_public_connectors"],
      );
    }
    return Boolean(authz.project_permissions["project.manage_resources"]);
  }, [authz, scopeType]);

  const canManageMembers = useMemo(() => {
    if (!authz) return false;
    if (scopeType === "organization") return Boolean(authz.org_permissions["org.manage_members"]);
    if (scopeType === "project") return Boolean(authz.project_permissions["project.manage_members"]);
    return false;
  }, [authz, scopeType]);

  const canManagePolicies = useMemo(() => {
    if (!authz) return false;
    if (scopeType === "organization") return Boolean(authz.org_permissions["org.manage_policies"]);
    if (scopeType === "project") {
      return Boolean(
        authz.project_permissions["project.manage_policies"] ||
          authz.project_permissions["project.manage_resources"],
      );
    }
    return false;
  }, [authz, scopeType]);

  const canTransferOwnership = useMemo(() => {
    if (!authz) return false;
    if (scopeType === "organization") return Boolean(authz.org_permissions["org.transfer_ownership"]);
    if (scopeType === "project") return Boolean(authz.project_permissions["project.transfer_ownership"]);
    return false;
  }, [authz, scopeType]);

  const canDeleteScope = useMemo(() => {
    if (!authz) return false;
    if (scopeType === "organization") return Boolean(authz.org_permissions["org.delete"]);
    if (scopeType === "project") return Boolean(authz.project_permissions["project.delete"]);
    return false;
  }, [authz, scopeType]);

  const scopeContext: PanelScopeContext = useMemo(
    () => ({
      scopeType,
      projectId: activeProject?.project_id ?? null,
      canManage: canManageScopeResources,
    }),
    [scopeType, activeProject?.project_id, canManageScopeResources],
  );

  const currentRoleLabel = useMemo(() => {
    if (scopeType === "personal") return "Owner";
    if (scopeType === "organization") {
      const r = authz?.org_role ?? session.role ?? "member";
      return ROLE_LABELS[r] ?? r;
    }
    const pr = authz?.project_role ?? activeProject?.my_role ?? "";
    return pr ? (ROLE_LABELS[pr] ?? pr) : "非项目成员";
  }, [scopeType, authz, session.role, activeProject]);

  const scopeSelectorValue =
    scopeType === "project" && activeProject ? `project:${activeProject.project_id}` : scopeType;

  const scopeSelectorOptions = useMemo(() => {
    const opts: Array<{ value: string; label: string }> = [];
    if (isOrgSpace) {
      opts.push({ value: "organization", label: `组织 · ${session.tenantName || "当前组织"}` });
    }
    opts.push({ value: "personal", label: "个人工作空间" });
    for (const p of projects) {
      opts.push({ value: `project:${p.project_id}`, label: `项目 · ${p.name}` });
    }
    return opts;
  }, [isOrgSpace, session.tenantName, projects]);

  const handleScopeSelect = (val: string) => {
    setFeedback(null);
    setInviting(false);
    if (val === "organization") {
      setScopeType("organization");
      setSelectedProjectId(null);
    } else if (val === "personal") {
      setScopeType("personal");
      setSelectedProjectId(null);
    } else if (val.startsWith("project:")) {
      setScopeType("project");
      setSelectedProjectId(val.slice("project:".length));
    }
  };

  const tabs: Array<{ id: ScopeManagementTab; label: string; icon: React.ComponentType<{ className?: string }> }> =
    useMemo(() => {
      const list: Array<{
        id: ScopeManagementTab;
        label: string;
        icon: React.ComponentType<{ className?: string }>;
      }> = [{ id: "overview", label: "概览", icon: LayoutGrid }];
      if (scopeType !== "personal") {
        list.push({ id: "members", label: "成员与权限", icon: Users });
      }
      list.push(
        { id: "knowledge", label: "知识库", icon: BookOpen },
        { id: "skills", label: "Skills", icon: Boxes },
        { id: "connectors", label: "MCP 与连接器", icon: Plug },
        { id: "credentials", label: "凭证与模型", icon: KeyRound },
        { id: "groups", label: "群聊", icon: MessageSquare },
        { id: "workflows", label: "工作流", icon: Workflow },
      );
      if (scopeType !== "personal") {
        list.push({ id: "policies", label: "安全策略", icon: Shield });
      }
      return list;
    }, [scopeType]);

  // Scoped filtered lists for Knowledge / Groups / Workflows
  const scopedSpaces = useMemo(() => {
    return allSpaces.filter((sp) => {
      if (scopeType === "organization") return sp.visibility === "tenant";
      if (scopeType === "project") return sp.visibility === "project" && sp.project_id === activeProject?.project_id;
      return !sp.visibility || sp.visibility === "personal";
    });
  }, [allSpaces, scopeType, activeProject]);

  const scopedGroups = useMemo(() => {
    return allGroups.filter((g) => {
      if (scopeType === "organization") return g.scope === "organization";
      if (scopeType === "project") {
        return (
          g.project_id === activeProject?.project_id ||
          (activeProject ? (g.linked_project_ids ?? []).includes(activeProject.project_id) : false)
        );
      }
      return !g.scope || g.scope === "personal";
    });
  }, [allGroups, scopeType, activeProject]);

  const scopedWorkflows = useMemo(() => {
    return allWorkflows.filter((wf) => {
      if (scopeType === "organization") return wf.visibility === "tenant";
      if (scopeType === "project") {
        return (
          wf.project_id === activeProject?.project_id ||
          (activeProject ? (wf.linked_project_ids ?? []).includes(activeProject.project_id) : false)
        );
      }
      return wf.visibility === "personal";
    });
  }, [allWorkflows, scopeType, activeProject]);

  const handleCreateSpace = async (e: React.FormEvent) => {
    e.preventDefault();
    const clean = newSpaceName.trim();
    if (!clean || busy) return;
    setBusy(true);
    setFeedback(null);
    try {
      const visibility =
        scopeType === "organization" ? "tenant" : scopeType === "project" ? "project" : "personal";
      await knowledgeApi(session).create(clean, {
        visibility,
        project_id: scopeType === "project" ? activeProject?.project_id : null,
      });
      setNewSpaceName("");
      await refetchSpaces();
      setFeedback(`已创建知识空间「${clean}」`);
    } catch (err) {
      setFeedback(err instanceof Error ? err.message : "创建知识空间失败");
    } finally {
      setBusy(false);
    }
  };

  const handleSavePolicy = async (e: React.FormEvent) => {
    e.preventDefault();
    if (busy) return;
    setBusy(true);
    setFeedback(null);
    try {
      const allowedModelsList = parseCsvList(policyAllowedModels);
      const maxLoop = Math.max(1, Math.min(50, Number(policyMaxLoop) || 10));
      if (scopeType === "organization") {
        await updateOrgPolicy(session, {
          allow_member_project_creation: policyAllowProjectCreate,
          allow_personal_connectors: policyAllowPersonalConn,
          allow_stdio_mcp: policyAllowStdio,
          allowed_model_ids: allowedModelsList.length > 0 ? allowedModelsList : null,
          blocked_tool_patterns: parseCsvList(policyBlockedTools),
          require_approval_tool_patterns: parseCsvList(policyApprovalTools),
          blocked_connector_targets: parseCsvList(policyBlockedTargets),
          max_workflow_loop_iterations: maxLoop,
        });
        await Promise.all([refetchOrgPolicy(), refetchAuthz()]);
        setFeedback("组织安全策略已更新并即时对下级项目生效");
      } else if (scopeType === "project" && activeProject) {
        await updateProjectPolicy(session, activeProject.project_id, {
          allow_personal_connectors: policyAllowPersonalConn,
          allow_stdio_mcp: policyAllowStdio,
          allowed_model_ids: allowedModelsList.length > 0 ? allowedModelsList : null,
          blocked_tool_patterns: parseCsvList(policyBlockedTools),
          require_approval_tool_patterns: parseCsvList(policyApprovalTools),
          blocked_connector_targets: parseCsvList(policyBlockedTargets),
          max_workflow_loop_iterations: maxLoop,
        });
        await Promise.all([refetchProjPolicy(), refetchAuthz()]);
        setFeedback("项目安全策略已收紧保存");
      }
    } catch (err) {
      setFeedback(err instanceof Error ? err.message : "保存安全策略失败");
    } finally {
      setBusy(false);
    }
  };

  const handleInviteMember = async (e: React.FormEvent) => {
    e.preventDefault();
    const pid = invitePrincipalId.trim();
    if (!pid || busy) return;
    setBusy(true);
    setFeedback(null);
    try {
      if (scopeType === "organization") {
        await addTenantMember(session, pid, inviteOrgRole);
        await refetchOrgMembers();
      } else if (scopeType === "project" && activeProject) {
        await addProjectMember(session, activeProject.project_id, pid, inviteProjRole);
        await refetchProjectMembers();
      }
      setInviting(false);
      setInvitePrincipalId("");
      setFeedback("成员已添加");
    } catch (err) {
      setFeedback(err instanceof Error ? err.message : "邀请成员失败");
    } finally {
      setBusy(false);
    }
  };

  const titleText =
    scopeType === "organization"
      ? session.tenantName || "组织"
      : scopeType === "project"
        ? activeProject?.name || "项目"
        : "个人工作空间";

  const breadcrumbText =
    scopeType === "organization"
      ? "组织设置"
      : scopeType === "project"
        ? `${session.tenantName || "工作空间"} / 项目设置`
        : "个人隔离空间设置";

  const ScopeIcon =
    scopeType === "organization" ? Building2 : scopeType === "project" ? FolderKanban : UserRound;

  return (
    <div
      data-testid="scope-management-modal"
      data-scope-type={scopeType}
      className="flex h-[min(80dvh,680px)] min-w-0 w-full flex-col gap-3.5"
    >
      {/* Unified Header with Breadcrumb, Role Badge & Scope Switcher */}
      <div className="flex shrink-0 flex-wrap items-center justify-between gap-3 pr-8">
        <div className="flex min-w-0 items-center gap-2.5">
          <div className="flex size-9 shrink-0 items-center justify-center rounded-xl bg-foreground/[0.06] text-foreground">
            <ScopeIcon className="size-4" />
          </div>
          <div className="min-w-0">
            <div className="flex items-center gap-2">
              <h2 className="truncate text-base font-semibold text-foreground">{titleText}</h2>
              <span
                data-testid="scope-role-badge"
                className="shrink-0 rounded-full border border-border/80 bg-background/80 px-2 py-0.5 text-[11px] font-medium text-foreground"
              >
                {currentRoleLabel}
              </span>
            </div>
            <div className="text-xs text-muted-foreground">{breadcrumbText}</div>
          </div>
        </div>

        <div className="w-56 shrink-0">
          <SelectMenu
            ariaLabel="切换管理作用域"
            value={scopeSelectorValue}
            onChange={handleScopeSelect}
            options={scopeSelectorOptions}
          />
        </div>
      </div>

      {/* Unified Horizontal Tab Bar */}
      <div
        role="tablist"
        aria-label="作用域管理导航"
        className="flex shrink-0 items-center gap-1 overflow-x-auto border-b border-border/70 pb-2 text-xs"
      >
        {tabs.map(({ id, label, icon: Icon }) => (
          <button
            key={id}
            type="button"
            role="tab"
            aria-selected={tab === id}
            data-testid={`scope-tab-${id}`}
            onClick={() => {
              setTab(id);
              setFeedback(null);
            }}
            className={cn(
              "inline-flex shrink-0 cursor-pointer items-center gap-1.5 rounded-lg px-2.5 py-1.5 font-medium whitespace-nowrap transition-colors",
              tab === id
                ? "bg-background text-foreground shadow-xs"
                : "text-muted-foreground hover:bg-background/50 hover:text-foreground",
            )}
          >
            <Icon className="size-3.5 shrink-0" />
            <span>{label}</span>
          </button>
        ))}
      </div>

      {feedback && (
        <div
          role="status"
          className="shrink-0 rounded-xl border border-border bg-background/80 px-3.5 py-2 text-xs text-foreground"
        >
          {feedback}
        </div>
      )}

      {/* Scrollable Body (fixed modal height prevents layout jumping across tabs) */}
      <div className="min-h-0 flex-1 overflow-y-auto pr-1">
        {tab === "overview" && (
          <div role="tabpanel" className="space-y-4">
            {/* Effective Role & Boundary Card */}
            <div className="rounded-xl border border-border/80 bg-background/70 p-4 space-y-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="text-sm font-medium text-foreground">权限边界与作用域摘要</div>
                <span className="inline-flex items-center gap-1 rounded-full bg-muted px-2.5 py-0.5 text-[11px] text-muted-foreground">
                  <Lock className="size-3" />
                  Use / Reveal 严格分离
                </span>
              </div>
              <p className="text-xs leading-relaxed text-muted-foreground">
                {scopeType === "organization"
                  ? "组织层负责企业公共资源、成员管理与强制安全基线。组织管理员保留项目元数据与治理交接权限，但不隐式访问未加入项目的业务内容或成员个人数据。"
                  : scopeType === "project"
                    ? "项目由成员自主协作管理，强制继承所属组织的安全底线（仅允许进一步收紧）。跨项目资源需通过显式授权引用访问，不复制实体。"
                    : "个人工作空间严格私有：个人记忆、私人会话、个人凭证及浏览器会话默认仅本人可见，任何组织或项目管理员均不可隐式读取。"}
              </p>
            </div>

            {/* Project Edit Form */}
            {scopeType === "project" && activeProject && (
              <div className="rounded-xl border border-border/80 bg-background/70 p-4 space-y-3">
                <div className="text-sm font-medium text-foreground">项目基本信息</div>
                <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                  <input
                    value={projectNameDraft}
                    disabled={!canManageScopeResources || busy}
                    onChange={(e) => setProjectNameDraft(e.target.value)}
                    placeholder="项目名称"
                    className="rounded-lg border border-border bg-background px-3 py-1.5 text-xs outline-none focus:border-foreground/40 disabled:opacity-60"
                  />
                  <input
                    value={projectDescDraft}
                    disabled={!canManageScopeResources || busy}
                    onChange={(e) => setProjectDescDraft(e.target.value)}
                    placeholder="项目简介"
                    className="rounded-lg border border-border bg-background px-3 py-1.5 text-xs outline-none focus:border-foreground/40 disabled:opacity-60"
                  />
                </div>
                {canManageScopeResources && (
                  <div className="flex justify-end">
                    <button
                      type="button"
                      disabled={busy || !projectNameDraft.trim()}
                      onClick={async () => {
                        setBusy(true);
                        setFeedback(null);
                        try {
                          await updateProject(session, activeProject.project_id, {
                            name: projectNameDraft.trim(),
                            description: projectDescDraft.trim(),
                          });
                          onDataChanged?.();
                          setFeedback("项目信息已保存");
                        } catch (err) {
                          setFeedback(err instanceof Error ? err.message : "保存失败");
                        } finally {
                          setBusy(false);
                        }
                      }}
                      className="rounded-lg bg-foreground px-3 py-1.5 text-xs font-medium text-background disabled:opacity-40"
                    >
                      保存修改
                    </button>
                  </div>
                )}
              </div>
            )}

            {/* Organization Governance Project Directory (Metadata-only, owner handover & emergency archive) */}
            {scopeType === "organization" && isOrgGov && (
              <div
                data-testid="org-governance-project-directory"
                className="rounded-xl border border-border/80 bg-background/70 p-4 space-y-3"
              >
                <div className="flex items-center justify-between gap-2">
                  <div>
                    <div className="text-sm font-medium text-foreground">组织项目治理目录</div>
                    <div className="text-xs text-muted-foreground">
                      仅展示项目元数据与交接状态，不包含项目内部业务会话或知识内容
                    </div>
                  </div>
                  <span className="text-xs text-muted-foreground">{govProjects.length} 个项目</span>
                </div>
                {govProjects.length === 0 ? (
                  <div className="text-xs text-muted-foreground">暂无项目</div>
                ) : (
                  <div className="divide-y divide-border/60 rounded-xl border border-border/70">
                    {govProjects.map((gp) => (
                      <div key={gp.project_id} className="flex flex-wrap items-center justify-between gap-2 px-3 py-2.5 text-xs">
                        <div className="min-w-0 flex-1">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span className="font-medium text-foreground">{gp.name}</span>
                            {gp.archived && (
                              <span className="rounded bg-muted px-1.5 py-0.5 text-[10px] text-muted-foreground">
                                已归档
                              </span>
                            )}
                            {gp.pending_owner_reassignment && (
                              <span className="inline-flex items-center gap-1 rounded bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-medium text-amber-700 dark:text-amber-300">
                                <AlertTriangle className="size-3" />
                                待指派 Owner
                              </span>
                            )}
                          </div>
                          <div className="mt-0.5 text-[11px] text-muted-foreground">
                            {gp.member_count} 名成员 · {gp.owner_count} 名 Owner
                          </div>
                        </div>
                        <div className="flex flex-wrap items-center gap-1.5">
                          {gp.pending_owner_reassignment && orgMembers.length > 0 && (
                            <div className="flex items-center gap-1">
                              <div className="w-36">
                                <SelectMenu
                                  ariaLabel={`为 ${gp.name} 指派新 Owner`}
                                  value={reassignTargets[gp.project_id] ?? ""}
                                  onChange={(v) =>
                                    setReassignTargets((prev) => ({ ...prev, [gp.project_id]: v }))
                                  }
                                  options={[
                                    { value: "", label: "选择接任 Owner…" },
                                    ...orgMembers.map((m) => ({
                                      value: m.principal_id,
                                      label: m.display_name || m.email || m.principal_id,
                                    })),
                                  ]}
                                />
                              </div>
                              <button
                                type="button"
                                disabled={busy || !reassignTargets[gp.project_id]}
                                onClick={async () => {
                                  setBusy(true);
                                  setFeedback(null);
                                  try {
                                    await governanceReassignProjectOwner(
                                      session,
                                      gp.project_id,
                                      reassignTargets[gp.project_id],
                                    );
                                    await refetchGovProjects();
                                    onDataChanged?.();
                                    setFeedback(`已为项目「${gp.name}」指派新 Owner`);
                                  } catch (err) {
                                    setFeedback(err instanceof Error ? err.message : "指派失败");
                                  } finally {
                                    setBusy(false);
                                  }
                                }}
                                className="inline-flex items-center gap-1 rounded-lg bg-foreground px-2 py-1 text-[11px] font-medium text-background disabled:opacity-40"
                              >
                                <UserCheck className="size-3" />
                                指派
                              </button>
                            </div>
                          )}
                          <button
                            type="button"
                            disabled={busy}
                            onClick={async () => {
                              setBusy(true);
                              setFeedback(null);
                              try {
                                await governanceArchiveProject(session, gp.project_id, !gp.archived);
                                await refetchGovProjects();
                                onDataChanged?.();
                                setFeedback(gp.archived ? "已恢复项目" : "已治理归档项目");
                              } catch (err) {
                                setFeedback(err instanceof Error ? err.message : "操作失败");
                              } finally {
                                setBusy(false);
                              }
                            }}
                            className="inline-flex items-center gap-1 rounded-lg border border-border px-2 py-1 text-[11px] hover:bg-muted"
                          >
                            <Archive className="size-3" />
                            {gp.archived ? "恢复" : "归档"}
                          </button>
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}

            {/* Danger Zone: Ownership Transfer & Delete (Strictly Owner-only via /authz/effective) */}
            {scopeType !== "personal" && (canTransferOwnership || canDeleteScope) && (
              <div
                data-testid="scope-danger-zone"
                className="rounded-xl border border-destructive/30 bg-destructive/[0.04] p-4 space-y-3"
              >
                <div className="text-sm font-medium text-destructive">高风险管理（仅 Owner 可操作）</div>

                {canTransferOwnership && (
                  <div className="flex flex-wrap items-center gap-2">
                    <div className="min-w-[200px] flex-1">
                      <SelectMenu
                        ariaLabel="选择接收所有权的成员"
                        value={transferTarget}
                        onChange={setTransferTarget}
                        options={[
                          { value: "", label: "选择接收所有权的现有成员…" },
                          ...(scopeType === "organization" ? orgMembers : projectMembers)
                            .filter((m) => m.principal_id !== session.principalId)
                            .map((m) => ({
                              value: m.principal_id,
                              label: `${m.display_name || m.email || m.principal_id} (${ROLE_LABELS[m.role] ?? m.role})`,
                            })),
                        ]}
                      />
                    </div>
                    <button
                      type="button"
                      disabled={busy || !transferTarget}
                      onClick={async () => {
                        setBusy(true);
                        setFeedback(null);
                        try {
                          if (scopeType === "organization") {
                            await transferOrgOwnership(session, transferTarget, true);
                            await Promise.all([refetchOrgMembers(), refetchAuthz()]);
                          } else if (activeProject) {
                            await transferProjectOwnership(session, activeProject.project_id, transferTarget, true);
                            await Promise.all([refetchProjectMembers(), refetchAuthz()]);
                          }
                          setTransferTarget("");
                          onDataChanged?.();
                          setFeedback("所有权已转移，原 Owner 已自动保留为 Admin");
                        } catch (err) {
                          setFeedback(err instanceof Error ? err.message : "转移所有权失败");
                        } finally {
                          setBusy(false);
                        }
                      }}
                      className="rounded-lg border border-destructive/40 px-3 py-1.5 text-xs font-medium text-destructive hover:bg-destructive/10 disabled:opacity-40"
                    >
                      转移所有权
                    </button>
                  </div>
                )}

                {canDeleteScope && (
                  <div className="flex items-center justify-between gap-2 border-t border-destructive/20 pt-2.5">
                    <span className="text-xs text-muted-foreground">
                      {scopeType === "organization"
                        ? "永久删除当前组织空间及其全部关联资源（不可撤销）"
                        : "永久删除当前项目及其专属配置（不可撤销）"}
                    </span>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={async () => {
                        setBusy(true);
                        setFeedback(null);
                        try {
                          if (scopeType === "organization") {
                            await deleteCurrentTenant(session);
                            onTenantDeleted?.();
                            dismiss();
                          } else if (activeProject) {
                            await deleteProject(session, activeProject.project_id);
                            onDataChanged?.();
                            dismiss();
                          }
                        } catch (err) {
                          setFeedback(err instanceof Error ? err.message : "删除失败");
                        } finally {
                          setBusy(false);
                        }
                      }}
                      className="inline-flex shrink-0 items-center gap-1 rounded-lg bg-destructive px-3 py-1.5 text-xs font-medium text-white hover:opacity-90 disabled:opacity-40"
                    >
                      <Trash2 className="size-3.5" />
                      {scopeType === "organization" ? "删除组织" : "删除项目"}
                    </button>
                  </div>
                )}
              </div>
            )}
          </div>
        )}

        {tab === "members" && scopeType !== "personal" && (
          <div role="tabpanel" data-testid="scope-members-panel" className="space-y-3">
            <div className="flex items-center justify-between gap-2">
              <div className="text-xs text-muted-foreground">
                {scopeType === "organization"
                  ? "管理组织成员与组织级角色（Owner / Admin / Member）"
                  : "管理当前项目的成员及访问权限（Owner / Admin / Editor / Viewer）"}
              </div>
              {canManageMembers && (
                <button
                  type="button"
                  data-testid="scope-invite-member-btn"
                  onClick={() => setInviting((v) => !v)}
                  className="inline-flex shrink-0 items-center gap-1 rounded-lg bg-foreground px-2.5 py-1.5 text-xs font-medium text-background"
                >
                  <Plus className="size-3.5" />
                  {inviting ? "取消" : "邀请"}
                </button>
              )}
            </div>

            {inviting && canManageMembers && (
              <form
                onSubmit={handleInviteMember}
                className="flex flex-wrap items-center gap-2 rounded-xl border border-border bg-background/70 p-3"
              >
                {scopeType === "project" && orgMembers.length > 0 ? (
                  <div className="min-w-[180px] flex-1">
                    <SelectMenu
                      ariaLabel="选择组织成员"
                      value={invitePrincipalId}
                      onChange={setInvitePrincipalId}
                      options={[
                        { value: "", label: "选择同组织成员…" },
                        ...orgMembers
                          .filter((om) => !projectMembers.some((pm) => pm.principal_id === om.principal_id))
                          .map((om) => ({
                            value: om.principal_id,
                            label: `${om.display_name || om.email || om.principal_id}`,
                          })),
                      ]}
                    />
                  </div>
                ) : (
                    <input
                      required
                      value={invitePrincipalId}
                      onChange={(e) => setInvitePrincipalId(e.target.value)}
                      placeholder="输入成员邮箱或 Principal ID"
                      className="min-w-[180px] flex-1 rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs outline-none focus:ring-1 focus:ring-ring"
                    />
                )}
                <div className="w-32">
                  {scopeType === "organization" ? (
                    <SelectMenu
                      ariaLabel="成员组织角色"
                      value={inviteOrgRole}
                      onChange={(v) => setInviteOrgRole(v as "org_owner" | "org_admin" | "member")}
                      options={[
                        { value: "member", label: "Member" },
                        { value: "org_admin", label: "Admin" },
                        ...(authz?.org_role === "org_owner"
                          ? [{ value: "org_owner", label: "Owner" }]
                          : []),
                      ]}
                    />
                  ) : (
                    <SelectMenu
                      ariaLabel="成员项目角色"
                      value={inviteProjRole}
                      onChange={(v) => setInviteProjRole(v as ProjectMemberItem["role"])}
                      options={[
                        { value: "viewer", label: "Viewer" },
                        { value: "editor", label: "Editor" },
                        { value: "project_admin", label: "Admin" },
                        ...(authz?.project_role === "project_owner"
                          ? [{ value: "project_owner", label: "Owner" }]
                          : []),
                      ]}
                    />
                  )}
                </div>
                <button
                  type="submit"
                  disabled={busy || !invitePrincipalId.trim()}
                  className="inline-flex items-center gap-1 rounded-lg bg-foreground px-3 py-1.5 text-xs font-medium text-background disabled:opacity-40"
                >
                  {busy && <Loader2 className="size-3 animate-spin" />}
                  确认邀请
                </button>
              </form>
            )}

            <div className="divide-y divide-border/60 rounded-xl border border-border/80 bg-background/70">
              {(scopeType === "organization" ? orgMembers : projectMembers).map((m) => {
                const isSelf = m.principal_id === session.principalId;
                const display = m.display_name || m.email || m.principal_id;
                const roleOptions =
                  scopeType === "organization"
                    ? [
                        { value: "member", label: "Member" },
                        { value: "org_admin", label: "Admin" },
                        ...(authz?.org_role === "org_owner" || m.role === "org_owner"
                          ? [{ value: "org_owner", label: "Owner" }]
                          : []),
                      ]
                    : [
                        { value: "viewer", label: "Viewer" },
                        { value: "editor", label: "Editor" },
                        { value: "project_admin", label: "Admin" },
                        ...(authz?.project_role === "project_owner" || m.role === "project_owner"
                          ? [{ value: "project_owner", label: "Owner" }]
                          : []),
                      ];

                return (
                  <div
                    key={m.principal_id}
                    className="flex items-center justify-between gap-3 px-3.5 py-2.5"
                  >
                    <div className="flex min-w-0 items-center gap-2.5">
                      <UserAvatar
                        name={display}
                        principalId={m.principal_id}
                        isCurrentUser={isSelf}
                        size="sm"
                      />
                      <div className="min-w-0">
                        <div className="truncate text-sm font-medium text-foreground">
                          {display}
                          {isSelf && <span className="ml-1.5 text-xs text-muted-foreground">（我）</span>}
                        </div>
                        {m.email && (
                          <div className="truncate text-[11px] text-muted-foreground">{m.email}</div>
                        )}
                      </div>
                    </div>
                    <div className="flex shrink-0 items-center gap-2">
                      {canManageMembers ? (
                        <div className="w-28">
                          <SelectMenu
                            ariaLabel={`${display} 的角色`}
                            value={m.role}
                            onChange={async (nextRole) => {
                              setBusy(true);
                              setFeedback(null);
                              try {
                                if (scopeType === "organization") {
                                  await updateTenantMemberRole(
                                    session,
                                    m.principal_id,
                                    nextRole as "org_owner" | "org_admin" | "member",
                                  );
                                  await Promise.all([refetchOrgMembers(), refetchAuthz()]);
                                } else if (activeProject) {
                                  await updateProjectMemberRole(
                                    session,
                                    activeProject.project_id,
                                    m.principal_id,
                                    nextRole as ProjectMemberItem["role"],
                                  );
                                  await Promise.all([refetchProjectMembers(), refetchAuthz()]);
                                }
                                onDataChanged?.();
                                setFeedback("角色已更新");
                              } catch (err) {
                                setFeedback(err instanceof Error ? err.message : "角色更新失败");
                              } finally {
                                setBusy(false);
                              }
                            }}
                            options={roleOptions}
                          />
                        </div>
                      ) : (
                        <span className="rounded-md bg-muted px-2 py-0.5 text-xs text-muted-foreground">
                          {ROLE_LABELS[m.role] ?? m.role}
                        </span>
                      )}

                      {canManageMembers && !isSelf && (
                        <button
                          type="button"
                          disabled={busy}
                          aria-label={`移除成员 ${display}`}
                          onClick={async () => {
                            setBusy(true);
                            setFeedback(null);
                            try {
                              if (scopeType === "organization") {
                                await removeTenantMember(session, m.principal_id);
                                await Promise.all([refetchOrgMembers(), refetchGovProjects()]);
                              } else if (activeProject) {
                                await removeProjectMember(session, activeProject.project_id, m.principal_id);
                                await Promise.all([refetchProjectMembers(), refetchAuthz()]);
                              }
                              onDataChanged?.();
                              setFeedback(`已移除成员 ${display}`);
                            } catch (err) {
                              setFeedback(err instanceof Error ? err.message : "移除成员失败");
                            } finally {
                              setBusy(false);
                            }
                          }}
                          className="rounded-lg p-1.5 text-muted-foreground hover:bg-muted hover:text-destructive disabled:opacity-40"
                        >
                          <Trash2 className="size-3.5" />
                        </button>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        )}

        {tab === "knowledge" && (
          <div role="tabpanel" className="space-y-4">
            {canManageScopeResources && (
              <form onSubmit={handleCreateSpace} className="flex items-center gap-2">
                <input
                  value={newSpaceName}
                  onChange={(e) => setNewSpaceName(e.target.value)}
                  placeholder={`新建${scopeType === "organization" ? "组织公共" : scopeType === "project" ? "项目专属" : "个人"}知识库名称…`}
                  className="min-w-0 flex-1 rounded-xl border border-border bg-background px-3 py-1.5 text-xs outline-none focus:border-foreground/40"
                />
                <button
                  type="submit"
                  disabled={busy || !newSpaceName.trim()}
                  className="inline-flex shrink-0 items-center gap-1 rounded-xl bg-foreground px-3 py-1.5 text-xs font-medium text-background disabled:opacity-40"
                >
                  <Plus className="size-3.5" />
                  新建知识库
                </button>
              </form>
            )}

            {scopedSpaces.length === 0 ? (
              <div className="rounded-xl border border-dashed border-border py-8 text-center text-xs text-muted-foreground">
                当前作用域暂无自有知识库
              </div>
            ) : (
              <div className="space-y-1.5">
                {scopedSpaces.map((sp) => (
                  <div
                    key={sp.space_id}
                    className="flex items-center justify-between rounded-xl border border-border/80 bg-background/70 px-3 py-2.5 text-xs"
                  >
                    <div className="flex items-center gap-2">
                      <BookOpen className="size-3.5 text-muted-foreground" />
                      <span className="font-medium text-foreground">{sp.name}</span>
                    </div>
                    <span className="rounded-md bg-muted px-1.5 py-0.5 text-[10px] text-muted-foreground">
                      {sp.visibility === "tenant" ? "组织" : sp.visibility === "project" ? "项目" : "个人"}
                    </span>
                  </div>
                ))}
              </div>
            )}

            {scopeType === "project" && activeProject && (
              <ResourceLinksSection
                session={session}
                projectId={activeProject.project_id}
                resourceType="knowledge_space"
                canManage={canManageScopeResources}
                candidates={allSpaces
                  .filter((s) => s.project_id !== activeProject.project_id)
                  .map((s) => ({
                    id: s.space_id,
                    label: s.name,
                    scopeLabel: s.visibility === "tenant" ? "组织" : s.visibility === "project" ? "其他项目" : "个人",
                  }))}
              />
            )}
          </div>
        )}

        {tab === "skills" && (
          <div role="tabpanel" className="space-y-4">
            <SkillsPanel session={session} scopeContext={scopeContext} />
            {scopeType === "project" && activeProject && (
              <ResourceLinksSection
                session={session}
                projectId={activeProject.project_id}
                resourceType="skill"
                canManage={canManageScopeResources}
                showPinnedVersion
                candidates={allSkills
                  .filter((s) => s.scope !== "builtin" && s.project_id !== activeProject.project_id)
                  .map((s) => ({
                    id: s.skill_id,
                    label: s.name,
                    scopeLabel: s.scope === "organization" ? "组织" : s.scope === "project" ? "其他项目" : "个人",
                  }))}
              />
            )}
          </div>
        )}

        {tab === "connectors" && (
          <div role="tabpanel" className="space-y-4">
            <ConnectorsPanel session={session} scopeContext={scopeContext} />
            {scopeType === "project" && activeProject && (
              <ResourceLinksSection
                session={session}
                projectId={activeProject.project_id}
                resourceType="connector"
                canManage={canManageScopeResources}
                candidates={allConnectors
                  .filter(
                    (b) =>
                      b.installation.project_id !== activeProject.project_id &&
                      b.definition.transport !== "http_session" &&
                      b.definition.auth_type !== "browser_session",
                  )
                  .map((b) => ({
                    id: b.installation.installation_id,
                    label: b.definition.display_name,
                    scopeLabel:
                      b.installation.scope === "organization"
                        ? "组织"
                        : b.installation.scope === "project"
                          ? "其他项目"
                          : "个人",
                  }))}
              />
            )}
          </div>
        )}

        {tab === "credentials" && (
          <div role="tabpanel" className="space-y-3">
            <div className="inline-flex rounded-lg bg-black/[0.06] p-0.5 text-xs dark:bg-muted">
              <button
                type="button"
                aria-pressed={credSubTab === "credentials"}
                onClick={() => setCredSubTab("credentials")}
                className={cn(
                  "inline-flex items-center gap-1.5 rounded-md px-3 py-1 font-medium transition-colors",
                  credSubTab === "credentials"
                    ? "bg-background text-foreground shadow-xs"
                    : "text-muted-foreground hover:text-foreground",
                )}
              >
                <KeyRound className="size-3.5" />
                凭证保险库
              </button>
              <button
                type="button"
                aria-pressed={credSubTab === "models"}
                onClick={() => setCredSubTab("models")}
                className={cn(
                  "inline-flex items-center gap-1.5 rounded-md px-3 py-1 font-medium transition-colors",
                  credSubTab === "models"
                    ? "bg-background text-foreground shadow-xs"
                    : "text-muted-foreground hover:text-foreground",
                )}
              >
                <Cpu className="size-3.5" />
                模型配置
              </button>
            </div>
            {credSubTab === "credentials" ? (
              <CredentialsPanel session={session} scopeContext={scopeContext} />
            ) : (
              <ModelsPanel session={session} scopeContext={scopeContext} />
            )}
          </div>
        )}

        {tab === "groups" && (
          <div role="tabpanel" className="space-y-4">
            {scopedGroups.length === 0 ? (
              <div className="rounded-xl border border-dashed border-border py-8 text-center text-xs text-muted-foreground">
                当前作用域暂无关联群聊
              </div>
            ) : (
              <div className="divide-y divide-border/60 rounded-xl border border-border/80 bg-background/70">
                {scopedGroups.map((g) => (
                  <button
                    key={g.group_id}
                    type="button"
                    onClick={() => {
                      dismiss();
                      onSelectGroup?.(g.group_id);
                    }}
                    className="flex w-full items-center justify-between gap-3 px-3.5 py-2.5 text-left text-xs transition-colors hover:bg-foreground/[0.03]"
                  >
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-1.5">
                        <span className="truncate text-sm font-medium text-foreground">{g.name}</span>
                        {g.project_id !== activeProject?.project_id &&
                          activeProject &&
                          (g.linked_project_ids ?? []).includes(activeProject.project_id) && (
                            <span className="rounded bg-muted px-1.5 py-0.5 text-[10px] text-muted-foreground">
                              引用关联
                            </span>
                          )}
                      </div>
                      <div className="mt-0.5 truncate text-muted-foreground">
                        {g.agent_count ?? 0} Agent · {g.member_count ?? 1} 成员
                      </div>
                    </div>
                  </button>
                ))}
              </div>
            )}

            {scopeType === "project" && activeProject && (
              <ResourceLinksSection
                session={session}
                projectId={activeProject.project_id}
                resourceType="group"
                canManage={canManageScopeResources}
                title="关联引用其他项目的群聊"
                candidates={allGroups
                  .filter((g) => g.project_id !== activeProject.project_id)
                  .map((g) => ({
                    id: g.group_id,
                    label: g.name,
                    scopeLabel: g.project_name ? `项目 · ${g.project_name}` : g.scope === "organization" ? "组织" : "个人",
                  }))}
              />
            )}
          </div>
        )}

        {tab === "workflows" && (
          <div role="tabpanel" className="space-y-4">
            {scopedWorkflows.length === 0 ? (
              <div className="rounded-xl border border-dashed border-border py-8 text-center text-xs text-muted-foreground">
                当前作用域暂无关联工作流
              </div>
            ) : (
              <div className="divide-y divide-border/60 rounded-xl border border-border/80 bg-background/70">
                {scopedWorkflows.map((wf) => (
                  <button
                    key={wf.workflow_id}
                    type="button"
                    onClick={() => {
                      dismiss();
                      onSelectWorkflow?.(wf.workflow_id);
                    }}
                    className="flex w-full items-center justify-between gap-3 px-3.5 py-2.5 text-left text-xs transition-colors hover:bg-foreground/[0.03]"
                  >
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-1.5">
                        <span className="truncate text-sm font-medium text-foreground">{wf.name}</span>
                        {wf.project_id !== activeProject?.project_id &&
                          activeProject &&
                          (wf.linked_project_ids ?? []).includes(activeProject.project_id) && (
                            <span className="rounded bg-muted px-1.5 py-0.5 text-[10px] text-muted-foreground">
                              引用关联
                            </span>
                          )}
                      </div>
                      <div className="mt-0.5 truncate text-muted-foreground">
                        {wf.node_count ?? wf.draft_dsl?.nodes?.length ?? 0} 个节点 ·{" "}
                        {wf.definition_status === "published" ? `已发布 v${wf.latest_version_num}` : "草稿"}
                      </div>
                    </div>
                  </button>
                ))}
              </div>
            )}

            {scopeType === "project" && activeProject && (
              <ResourceLinksSection
                session={session}
                projectId={activeProject.project_id}
                resourceType="workflow"
                canManage={canManageScopeResources}
                title="关联引用其他项目或组织的工作流"
                candidates={allWorkflows
                  .filter((wf) => wf.project_id !== activeProject.project_id)
                  .map((wf) => ({
                    id: wf.workflow_id,
                    label: wf.name,
                    scopeLabel: wf.project_name
                      ? `项目 · ${wf.project_name}`
                      : wf.visibility === "tenant"
                        ? "组织"
                        : "个人",
                  }))}
              />
            )}
          </div>
        )}

        {tab === "policies" && scopeType !== "personal" && (
          <form
            role="tabpanel"
            data-testid="scope-policies-panel"
            onSubmit={handleSavePolicy}
            className="space-y-3.5"
          >
            {scopeType === "project" && projPolicyRes && (
              <div className="rounded-xl border border-border/80 bg-muted/40 p-3 text-xs space-y-1">
                <div className="font-medium text-foreground">组织强制安全基线（只读继承，项目仅允许进一步收紧）</div>
                <div className="text-muted-foreground">
                  个人连接器：{projPolicyRes.org_policy.allow_personal_connectors === false ? "组织已禁用（不可开启）" : "组织允许"} ·{" "}
                  Stdio MCP：{projPolicyRes.org_policy.allow_stdio_mcp === false ? "组织已禁用（不可开启）" : "组织允许"} ·{" "}
                  最大循环上限：{projPolicyRes.org_policy.max_workflow_loop_iterations ?? 10} 轮
                </div>
                {projPolicyRes.org_policy.blocked_connector_targets.length > 0 && (
                  <div className="text-muted-foreground">
                    组织禁用目标：{projPolicyRes.org_policy.blocked_connector_targets.join(", ")}
                  </div>
                )}
              </div>
            )}

            <div className="space-y-2.5 rounded-xl border border-border/80 bg-background/70 p-4 text-xs">
              <div className="flex items-center justify-between gap-4 border-b border-border/60 pb-2.5">
                <div>
                  <div className="font-medium text-foreground">凭证 Use / Reveal 强制分离</div>
                  <div className="text-muted-foreground">系统级不可变底线，禁止 Agent 或接口暴露密钥原文</div>
                </div>
                <span className="rounded-full bg-emerald-500/15 px-2 py-0.5 text-[11px] font-medium text-emerald-700 dark:text-emerald-300">
                  已强制锁定
                </span>
              </div>

              {scopeType === "organization" && (
                <label className="flex items-center justify-between gap-4 py-1">
                  <span>允许普通成员（Member）自主创建项目</span>
                  <input
                    type="checkbox"
                    disabled={!canManagePolicies || busy}
                    checked={policyAllowProjectCreate}
                    onChange={(e) => setPolicyAllowProjectCreate(e.target.checked)}
                  />
                </label>
              )}

              <label className="flex items-center justify-between gap-4 py-1">
                <span>允许在当前范围调用个人连接器</span>
                <input
                  type="checkbox"
                  disabled={
                    !canManagePolicies ||
                    busy ||
                    (scopeType === "project" && projPolicyRes?.org_policy.allow_personal_connectors === false)
                  }
                  checked={policyAllowPersonalConn}
                  onChange={(e) => setPolicyAllowPersonalConn(e.target.checked)}
                />
              </label>

              <label className="flex items-center justify-between gap-4 py-1">
                <span>允许受控本地 Stdio MCP 连接器</span>
                <input
                  type="checkbox"
                  disabled={
                    !canManagePolicies ||
                    busy ||
                    (scopeType === "project" && projPolicyRes?.org_policy.allow_stdio_mcp === false)
                  }
                  checked={policyAllowStdio}
                  onChange={(e) => setPolicyAllowStdio(e.target.checked)}
                />
              </label>

              <div className="grid grid-cols-1 gap-2.5 pt-2 sm:grid-cols-2">
                <div className="space-y-1">
                  <label className="text-[11px] font-medium text-muted-foreground">
                    禁止调用的工具匹配模式（逗号分隔）
                  </label>
                  <input
                    disabled={!canManagePolicies || busy}
                    value={policyBlockedTools}
                    onChange={(e) => setPolicyBlockedTools(e.target.value)}
                    placeholder="如 prod_*, delete_*"
                    className="w-full rounded-lg border border-border bg-background px-2.5 py-1.5 font-mono text-xs outline-none focus:border-foreground/40 disabled:opacity-60"
                  />
                </div>
                <div className="space-y-1">
                  <label className="text-[11px] font-medium text-muted-foreground">
                    强制审批的工具匹配模式（逗号分隔）
                  </label>
                  <input
                    disabled={!canManagePolicies || busy}
                    value={policyApprovalTools}
                    onChange={(e) => setPolicyApprovalTools(e.target.value)}
                    placeholder="如 merge_main, deploy_*"
                    className="w-full rounded-lg border border-border bg-background px-2.5 py-1.5 font-mono text-xs outline-none focus:border-foreground/40 disabled:opacity-60"
                  />
                </div>
                <div className="space-y-1">
                  <label className="text-[11px] font-medium text-muted-foreground">
                    禁止连接的外部目标关键词（如 prod, production）
                  </label>
                  <input
                    disabled={!canManagePolicies || busy}
                    value={policyBlockedTargets}
                    onChange={(e) => setPolicyBlockedTargets(e.target.value)}
                    placeholder="如 prod, production"
                    className="w-full rounded-lg border border-border bg-background px-2.5 py-1.5 font-mono text-xs outline-none focus:border-foreground/40 disabled:opacity-60"
                  />
                </div>
                <div className="space-y-1">
                  <label className="text-[11px] font-medium text-muted-foreground">
                    工作流单节点最大循环轮次（1–50）
                  </label>
                  <input
                    type="number"
                    min={1}
                    max={50}
                    disabled={!canManagePolicies || busy}
                    value={policyMaxLoop}
                    onChange={(e) => setPolicyMaxLoop(e.target.value)}
                    className="w-full rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs outline-none focus:border-foreground/40 disabled:opacity-60"
                  />
                </div>
                <div className="space-y-1 sm:col-span-2">
                  <label className="text-[11px] font-medium text-muted-foreground">
                    允许的模型白名单（留空不限制）
                  </label>
                  <input
                    disabled={!canManagePolicies || busy}
                    value={policyAllowedModels}
                    onChange={(e) => setPolicyAllowedModels(e.target.value)}
                    placeholder="如 deepseek-chat, gpt-4o"
                    className="w-full rounded-lg border border-border bg-background px-2.5 py-1.5 font-mono text-xs outline-none focus:border-foreground/40 disabled:opacity-60"
                  />
                </div>
              </div>

              {canManagePolicies && (
                <div className="flex justify-end pt-2">
                  <button
                    type="submit"
                    disabled={busy}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-foreground px-3.5 py-1.5 text-xs font-medium text-background disabled:opacity-40"
                  >
                    {busy && <Loader2 className="size-3.5 animate-spin" />}
                    保存安全策略
                  </button>
                </div>
              )}
            </div>
          </form>
        )}
      </div>
    </div>
  );
}
