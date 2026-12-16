"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertCircle,
  Brain,
  ChevronDown,
  ChevronRight,
  FileText,
  Folder,
  FolderOpen,
  Menu,
  MessageSquare,
  MessageSquarePlus,
  MoreHorizontal,
  Pause,
  Pin,
  Play,
  Plus,
  RotateCcw,
  Search,
  SlidersHorizontal,
  Trash2,
  Users,
  Workflow,
} from "lucide-react";
import dynamic from "next/dynamic";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { AssistantMessageContent } from "@/components/chat/AssistantMessageContent";
import { KnowledgePicker } from "@/features/knowledge/ChatKnowledge";
import { LibraryFileRow } from "@/features/knowledge/LibraryFileRow";
import type { KnowledgeSpace } from "@/lib/api";
import { CollectionScrollArea } from "@/components/ui/collection-scroll-area";
import { ListPagination } from "@/components/ui/list-pagination";
import { AttentionPopover } from "@/features/attention/AttentionPopover";
import { CreateGroupModal } from "@/features/groups/CreateGroupModal";
import { CreateProjectModal } from "@/features/projects/CreateProjectModal";
import { ProfileModal, type ProfileTab } from "@/features/profile/ProfileModal";
import {
  ScopeManagementModal,
  type ScopeManagementModalProps,
  type ScopeManagementTab,
} from "@/features/management/ScopeManagementModal";
import { SettingsModal, type AdvancedSubTab, type ExtensionsSubTab, type SettingsTab } from "@/features/settings/SettingsModal";
import { WorkflowCard, extractWorkflowIds } from "@/features/workflows/WorkflowCard";
import {
  WORKFLOW_INTENT_PREFIX,
  WorkflowComposeBanner,
  WorkflowPromptBlock,
  parseWorkflowPromptIntent,
} from "@/features/workflows/WorkflowPromptBlock";
import { AttachmentMenuButton, AttachmentTray } from "@/components/chat/AttachmentTray";
import { CommandPalette } from "@/components/chat/CommandPalette";
import { ExecutionDetailModal, MessageActionBar, MessageInfoModal } from "@/components/chat/MessageActionBar";
import { RunTrace } from "@/components/chat/RunTrace";
import { SidebarConversationItem } from "@/components/chat/SidebarConversationItem";
import { SidebarUserMenu } from "@/components/chat/SidebarUserMenu";
import { messageAttachments, MessageMedia } from "@/components/chat/MediaAttachment";
import { VoiceRecorderButton } from "@/components/chat/VoiceRecorderButton";
import { InteractionHost, InteractionReceipt } from "@/components/interaction/InteractionHost";
import { useDialogState, useModalHost } from "@/components/modal/ModalHost";
import { AboutModal, LibraryPickerModal } from "@/components/modal/Modals";
import { AiStatus, type AiStatusState } from "@/components/ui/ai-status";
import { Attachment, AttachmentContent, AttachmentDescription, AttachmentMedia, AttachmentTitle } from "@/components/ui/attachment";
import { Dialog, DialogContent, DialogTitle, DialogTrigger } from "@/components/ui/dialog";
import FluidOrb from "@/components/ui/fluid-orb";
import { Kbd, KbdGroup } from "@/components/ui/kbd";
import { ModelPicker, type PickerModel } from "@/components/ui/model-picker";
import {
  MessageScroller,
  MessageScrollerContent,
  MessageScrollerItem,
  MessageScrollerProvider,
  MessageScrollerViewport,
} from "@/components/ui/message-scroller";
import { PromptBox, type PromptEffort } from "@/components/ui/prompt-box";
import { ScrollToBottomButton } from "@/components/ui/scroll-to-bottom-button";
import { StreamingResponse } from "@/components/ui/streaming-response";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import {
  type ArtifactItem,
  type AttentionItem,
  type ConversationItem,
  type HumanInputPrompt,
  type LibraryFile,
  type PresentationEventEnvelope,
  type ProjectItem,
  type TenantSpace,
  type TokenUsage,
  TENANT_ACCESS_REVOKED_EVENT,
  applyPresentationEventToTrace,
  bootstrapDevSession,
  createConversation,
  createProject,
  createTenantSpace,
  deleteConversation,
  deleteLibraryFile,
  dismissAttention,
  fetchArtifacts,
  fetchAttention,
  fetchBranchRuns,
  fetchConversations,
  fetchLibraryFiles,
  fetchMessages,
  fetchModels,
  fetchProjects,
  groupsApi,
  sendRunCommand,
  startRun,
  streamRunPresentationEvents,
  submitHumanInput,
  updateConversation,
  updateConversationMemoryPolicy,
  uploadLibraryFile,
  workflowsApi,
} from "@/lib/api";
import { ReferencedMessage } from "@/features/conversation-graph/BranchComparisonDialog";
import { BranchNavigation } from "@/features/conversation-graph/BranchNavigation";
import { fetchBranches, forkBranch, type PendingInteraction } from "@/lib/api";
import {
  type NavPreferences,
  type WorkspaceRoute,
  getPrimaryNavSection,
  loadNavPreferences,
  parseWorkspaceRoute,
  saveNavPreferences,
  workspaceRouteToUrl,
} from "@/lib/navigation";
import { getTimeGreeting } from "@/lib/profile";
import { DEFAULT_USER_SETTINGS, loadUserSettings, type UserSettings } from "@/lib/settings";
import { emptyRun, type ComposerAttachment, useWorkspaceStore } from "@/lib/store";
import { useTheme } from "@/lib/theme";

const WorkflowCanvasDrawer = dynamic(() => import("@/features/workflows/WorkflowCanvasDrawer").then(m => m.WorkflowCanvasDrawer));
const WorkflowDetailView = dynamic(() => import("@/features/workflows/WorkflowDetailView").then(m => m.WorkflowDetailView));
const GroupChatView = dynamic(() => import("@/features/groups/GroupChatView").then(m => m.GroupChatView));
const ArtifactInspector = dynamic(() => import("@/components/chat/ArtifactInspector").then(m => m.ArtifactInspector));
const CitationPreviewDrawer = dynamic(() => import("@/components/citation/CitationPreviewDrawer").then(m => m.CitationPreviewDrawer));
const GroupDrawer = dynamic(() => import("@/features/groups/GroupDrawer").then(m => m.GroupDrawer));
const KnowledgePanel = dynamic(() => import("@/features/knowledge/KnowledgePanel").then(m => m.KnowledgePanel));
const ProjectDrawer = dynamic(() => import("@/features/projects/ProjectDrawer").then(m => m.ProjectDrawer));
const GroupsHomeView = dynamic(() => import("@/features/groups/GroupsHomeView").then(m => m.GroupsHomeView));
const WorkflowsHomeView = dynamic(() => import("@/features/workflows/WorkflowsHomeView").then(m => m.WorkflowsHomeView));

function mapPhaseToAiStatus(phase: string, status: string | null): AiStatusState {
  if (status === "FAILED") return "error";
  if (status === "COMPLETED") return "done";
  if (phase === "searching") return "researching";
  if (phase === "writing") return "writing";
  if (phase === "reading" || phase === "executing" || phase === "subagents") return "analyzing";
  return "thinking";
}

function formatMessageTimestamp(iso: string): { label: string; full: string } {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return { label: "", full: "" };
  const now = new Date();
  const sameDay =
    date.getFullYear() === now.getFullYear() &&
    date.getMonth() === now.getMonth() &&
    date.getDate() === now.getDate();
  const pad = (n: number) => String(n).padStart(2, "0");
  const hm = `${pad(date.getHours())}:${pad(date.getMinutes())}`;
  const full = `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${hm}:${pad(date.getSeconds())}`;
  return {
    label: sameDay ? hm : `${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${hm}`,
    full,
  };
}

export function WorkspaceApp() {
  const router = useRouter();
  const pathname = usePathname() || "/";
  const searchParams = useSearchParams();
  const searchString = searchParams.toString();
  const route = useMemo<WorkspaceRoute>(
    () => parseWorkspaceRoute(pathname, searchString),
    [pathname, searchString],
  );
  const activePrimaryNav = useMemo(() => getPrimaryNavSection(route), [route]);

  const navigateTo = useCallback(
    (next: WorkspaceRoute, replace = false) => {
      const targetUrl = workspaceRouteToUrl(next);
      const currentUrl = searchString ? `${pathname}?${searchString}` : pathname;
      if (currentUrl === targetUrl) return;
      if (replace) {
        router.replace(targetUrl);
      } else {
        router.push(targetUrl);
      }
    },
    [pathname, router, searchString],
  );

  const modal = useModalHost();
  const { theme, setTheme } = useTheme();
  const queryClient = useQueryClient();
  const streams = useRef(new Map<string, { runId: string; ctrl: AbortController }>());
  useEffect(() => {
    const active = streams.current;
    return () => { active.forEach((entry) => entry.ctrl.abort()); active.clear(); };
  }, []);
  const lastSequencesRef = useRef<Record<string, number>>({});
  const [sendError, setSendError] = useState<string | null>(null);
  const [connectionFailed, setConnectionFailed] = useState(false);
  const [sending, setSending] = useState(false);
  const [draftGlobalMemory, setDraftGlobalMemory] = useState<boolean>(DEFAULT_USER_SETTINGS.defaultGlobalMemory);
  const [updatingMemoryPolicy, setUpdatingMemoryPolicy] = useState(false);
  const [promptInput, setPromptInput] = useState("");
  const [isDragging, setIsDragging] = useState(false);
  const [interactionBusy, setInteractionBusy] = useState(false);
  const [interactionError, setInteractionError] = useState<string | null>(null);
  const [interactionReceipt, setInteractionReceipt] = useState<string | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [uploadFailures, setUploadFailures] = useState(0);
  const [deleteFailed, setDeleteFailed] = useState(false);
  const [libraryPage, setLibraryPage] = useState(1);
  const [libraryPageSize, setLibraryPageSize] = useState(10);
  const libraryScrollRef = useRef<HTMLDivElement | null>(null);
  const [navOpen, setNavOpen] = useDialogState();
  const [workflowFocus, setWorkflowFocus] = useState(false);
  const [compact, setCompact] = useState(false);
  useEffect(() => {
    const media = matchMedia("(max-width: 63.999rem)");
    const update = () => {
      setCompact(media.matches);
      setNavOpen(false);
    };
    update();
    media.addEventListener("change", update);
    return () => media.removeEventListener("change", update);
  }, []);
  const [commandOpen, setCommandOpen] = useDialogState();
  const [isMac, setIsMac] = useState(false);
  const commandReturnFocus = useRef<HTMLElement | null>(null);
  const searchButtonRef = useRef<HTMLButtonElement>(null);
  const lastInteractionRun = useRef<string | null>(null);

  const {
    session,
    activeView,
    activeConversationId,
    activeBranchId,
    selectedModelId,
    runs,
    attachments,
    inspectedArtifact,
    inspectedCitation,
    setSession,
    setActiveView,
    setActiveConversation,
    setSelectedModelId,
    beginRun,
    patchRun,
    addAttachment,
    updateAttachment,
    removeAttachment,
    clearAttachments,
    setInspectedArtifact,
    setInspectedCitation,
  } = useWorkspaceStore();
  const [knowledge, setKnowledge] = useState<(KnowledgeSpace & { scope: string }) | null>(null);
  const draftScope = JSON.stringify([session?.tenantId, session?.principalId, activeBranchId]);
  const selectedSpace = knowledge?.scope === draftScope ? knowledge : null;
  const pickKnowledge = async () => {
    if (!session) return;
    const choice = await modal.open(KnowledgePicker, { session, current: selectedSpace?.space_id });
    if (choice) setKnowledge({ ...choice, scope: draftScope });
  };

  const [savedDefaults, setSavedDefaults] = useState<UserSettings>(DEFAULT_USER_SETTINGS);
  const [navPrefs, setNavPrefs] = useState<NavPreferences>({
    pinnedGroupIds: [],
    pinnedWorkflowIds: [],
    pinnedConversationIds: [],
    recentGroupVisits: {},
    recentWorkflowVisits: {},
  });
  const [pendingWorkflowPrompt, setPendingWorkflowPrompt] = useState<{
    workflowId: string;
    prompt: string;
  } | null>(null);
  const chatDraftsRef = useRef<Map<string, string>>(new Map());
  const prevDraftScopeRef = useRef<string>("new");

  useEffect(() => {
    if (!session) return;
    setNavPrefs(loadNavPreferences(session.tenantId, session.principalId));
  }, [session?.tenantId, session?.principalId]);

  const updateNavPrefs = useCallback(
    (updater: (prev: NavPreferences) => NavPreferences) => {
      setNavPrefs((prev) => {
        const next = updater(prev);
        if (session) saveNavPreferences(session.tenantId, session.principalId, next);
        return next;
      });
    },
    [session],
  );

  const handleTogglePinGroup = useCallback(
    (groupId: string) => {
      updateNavPrefs((prev) => {
        const exists = prev.pinnedGroupIds.includes(groupId);
        return {
          ...prev,
          pinnedGroupIds: exists
            ? prev.pinnedGroupIds.filter((id) => id !== groupId)
            : [groupId, ...prev.pinnedGroupIds],
        };
      });
    },
    [updateNavPrefs],
  );

  const handleTogglePinWorkflow = useCallback(
    (workflowId: string) => {
      updateNavPrefs((prev) => {
        const exists = prev.pinnedWorkflowIds.includes(workflowId);
        return {
          ...prev,
          pinnedWorkflowIds: exists
            ? prev.pinnedWorkflowIds.filter((id) => id !== workflowId)
            : [workflowId, ...prev.pinnedWorkflowIds],
        };
      });
    },
    [updateNavPrefs],
  );

  const handleTogglePinConversation = useCallback(
    (conversationId: string) => {
      updateNavPrefs((prev) => {
        const exists = prev.pinnedConversationIds.includes(conversationId);
        return {
          ...prev,
          pinnedConversationIds: exists
            ? prev.pinnedConversationIds.filter((id) => id !== conversationId)
            : [conversationId, ...prev.pinnedConversationIds],
        };
      });
    },
    [updateNavPrefs],
  );

  const invalidateConversations = useCallback(() => {
    if (!session) return;
    void queryClient.invalidateQueries({
      queryKey: ["conversations", session.tenantId, session.principalId, session.workspaceId],
    });
  }, [queryClient, session]);

  const handleRenameConversation = useCallback(
    async (conversationId: string, title: string) => {
      if (!session) return;
      await updateConversation(session, conversationId, { title });
      invalidateConversations();
    },
    [session, invalidateConversations],
  );

  const handleMoveConversationToProject = useCallback(
    async (conversationId: string, projectId: string | null) => {
      if (!session) return;
      await updateConversation(session, conversationId, { project_id: projectId });
      invalidateConversations();
    },
    [session, invalidateConversations],
  );

  const handleArchiveConversation = useCallback(
    async (conversationId: string) => {
      if (!session) return;
      await updateConversation(session, conversationId, { status: "archived" });
      updateNavPrefs((prev) => ({
        ...prev,
        pinnedConversationIds: prev.pinnedConversationIds.filter((id) => id !== conversationId),
      }));
      invalidateConversations();
      if (route.kind === "chat" && route.conversationId === conversationId) {
        navigateTo({ kind: "chat-new" }, true);
      }
    },
    [session, updateNavPrefs, invalidateConversations, route, navigateTo],
  );

  const handleDeleteConversation = useCallback(
    async (conversationId: string) => {
      if (!session) return;
      const list =
        queryClient.getQueryData<ConversationItem[]>([
          "conversations",
          session.tenantId,
          session.principalId,
          session.workspaceId,
        ]) ?? [];
      const target = list.find((c) => c.conversation_id === conversationId);
      const ok = await modal.confirm({
        title: "删除此对话？",
        description: target?.title || "删除后将无法在近期对话中恢复。",
        action: "删除",
        destructive: true,
      });
      if (!ok) return;
      await deleteConversation(session, conversationId);
      updateNavPrefs((prev) => ({
        ...prev,
        pinnedConversationIds: prev.pinnedConversationIds.filter((id) => id !== conversationId),
      }));
      invalidateConversations();
      if (route.kind === "chat" && route.conversationId === conversationId) {
        navigateTo({ kind: "chat-new" }, true);
      }
    },
    [session, queryClient, modal, updateNavPrefs, invalidateConversations, route, navigateTo],
  );

  useEffect(() => {
    const saved = loadUserSettings();
    setSavedDefaults(saved);
    setDraftGlobalMemory(saved.defaultGlobalMemory);
  }, []);

  const startNewConversation = useCallback(() => {
    const saved = loadUserSettings();
    setSavedDefaults(saved);
    setDraftGlobalMemory(saved.defaultGlobalMemory);
    setActiveProjectId(null);
    setWorkflowComposeMode(false);
    setWorkflowDrawer(null);
    setGroupDrawerOpen(false);
    navigateTo({ kind: "chat-new" });
  }, [navigateTo]);

  const openProfile = useCallback(
    (initialTab?: ProfileTab) => {
      setNavOpen(false);
      void modal.open(
        ProfileModal,
        {
          session,
          initialTab,
          onDisplayNameUpdated: (nextName: string) => {
            if (!session) return;
            setSession({ ...session, displayName: nextName });
            void queryClient.invalidateQueries({ queryKey: ["group-detail"] });
            void queryClient.invalidateQueries({ queryKey: ["group-messages"] });
          },
        },
        { wide: true },
      );
    },
    [modal, queryClient, session, setSession],
  );

  const [activeProjectId, setActiveProjectId] = useState<string | null>(null);
  const [expandedProjectIds, setExpandedProjectIds] = useState<Record<string, boolean>>({});
  const [projectDrawerId, setProjectDrawerId] = useState<string | null>(null);
  const [workflowDrawer, setWorkflowDrawer] = useState<{ workflowId: string; runId?: string | null } | null>(null);
  const [workflowComposeMode, setWorkflowComposeMode] = useState(false);
  const [lastFailedPrompt, setLastFailedPrompt] = useState<{
    text: string;
    convId: string | null;
    idempotencyKey?: string;
  } | null>(null);

  const [groupDrawerOpen, setGroupDrawerOpen] = useState(false);
  const [navMoreOpen, setNavMoreOpen] = useState(false);
  const navMoreRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!navMoreOpen) return;
    const onPointerDown = (event: MouseEvent) => {
      if (navMoreRef.current && !navMoreRef.current.contains(event.target as Node)) {
        setNavMoreOpen(false);
      }
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setNavMoreOpen(false);
    };
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [navMoreOpen]);

  // Unified persisted L3 Needs-Attention queue (cross-conversation, branch & connector auth).
  const { data: attentionItems = [], refetch: refetchAttention } = useQuery({
    queryKey: ["attention", session?.tenantId, session?.principalId],
    queryFn: () => fetchAttention(session!),
    enabled: !!session,
    refetchInterval: 15000,
  });

  const { data: projects = [], refetch: refetchProjects } = useQuery({
    queryKey: ["projects", session?.tenantId, session?.principalId, session?.workspaceId],
    queryFn: () => fetchProjects(session!),
    enabled: !!session,
  });

  const { data: workflows = [], refetch: refetchWorkflows } = useQuery({
    queryKey: ["workflows", session?.tenantId, session?.principalId, session?.workspaceId],
    queryFn: () => workflowsApi(session!).list(false),
    enabled: !!session,
  });

  const { data: groups = [], refetch: refetchGroups } = useQuery({
    queryKey: ["groups", session?.tenantId, session?.principalId],
    queryFn: () => groupsApi(session!).list(false),
    enabled: !!session,
  });

  // Determine whether the active space is an Organization space (using server is_personal flag when available).
  const isOrgSpace = useMemo(() => {
    if (!session) return false;
    const current = session.spaces?.find((s) => s.tenant_id === session.tenantId);
    if (typeof current?.is_personal === "boolean") return !current.is_personal;
    const slug = (current?.tenant_slug ?? "").toLowerCase();
    return slug.startsWith("org-") || ((session.spaces?.length ?? 0) > 1 && !slug.startsWith("ws-") && !slug.startsWith("personal"));
  }, [session]);

  const openScopeManagement = useCallback(
    (opts?: {
      scopeType?: "organization" | "personal" | "project";
      projectId?: string | null;
      initialTab?: ScopeManagementTab;
    }) => {
      if (!session) return;
      setNavOpen(false);
      void modal.open<ScopeManagementModalProps, void>(
        ScopeManagementModal,
        {
          session,
          projects,
          isOrgSpace,
          initialScopeType: opts?.scopeType,
          initialProjectId: opts?.projectId ?? null,
          initialTab: opts?.initialTab,
          onSelectGroup: (gid) => navigateTo({ kind: "group", groupId: gid }),
          onSelectWorkflow: (wfId) => navigateTo({ kind: "workflow", workflowId: wfId, runId: null }),
          onDataChanged: () => {
            void refetchProjects();
            void refetchGroups();
            void refetchWorkflows();
            void queryClient.invalidateQueries({ queryKey: ["groups-list-all"] });
            void queryClient.invalidateQueries({ queryKey: ["workflows-list-all"] });
          },
          onTenantDeleted: () => {
            window.localStorage.removeItem("dap.activeSpaceId");
            window.location.reload();
          },
        },
        { wide: true },
      );
    },
    [isOrgSpace, modal, navigateTo, projects, queryClient, refetchGroups, refetchProjects, refetchWorkflows, session],
  );

  const openSettings = useCallback(
    (opts?: { initialTab?: SettingsTab; initialExtensionsTab?: ExtensionsSubTab; initialAdvancedTab?: AdvancedSubTab }) => {
      setNavOpen(false);
      void modal.open(
        SettingsModal,
        {
          session,
          initialTab: opts?.initialTab,
          initialExtensionsTab: opts?.initialExtensionsTab,
          initialAdvancedTab: opts?.initialAdvancedTab,
          onOpenScopeManagement: session ? () => openScopeManagement() : undefined,
          onSettingsChange: (next: UserSettings) => {
            setSavedDefaults(next);
            if (!useWorkspaceStore.getState().activeConversationId) {
              setDraftGlobalMemory(next.defaultGlobalMemory);
            }
          },
        },
        { wide: true },
      );
    },
    [modal, openScopeManagement, session],
  );

  const drawerProject: ProjectItem | null = useMemo(
    () => projects.find((p) => p.project_id === projectDrawerId) ?? null,
    [projects, projectDrawerId],
  );

  const openProjectDrawer = useCallback(
    (projectId: string) => {
      setInspectedArtifact(null);
      setInspectedCitation(null);
      setWorkflowDrawer(null);
      setGroupDrawerOpen(false);
      setProjectDrawerId(projectId);
    },
    [setInspectedArtifact, setInspectedCitation],
  );

  const openWorkflowCanvas = useCallback(
    (workflowId: string, runId?: string | null) => {
      setInspectedArtifact(null);
      setInspectedCitation(null);
      setProjectDrawerId(null);
      setGroupDrawerOpen(false);
      setWorkflowDrawer({ workflowId, runId: runId ?? null });
    },
    [setInspectedArtifact, setInspectedCitation],
  );

  const openGroupDrawer = useCallback(() => {
    setInspectedArtifact(null);
    setInspectedCitation(null);
    setProjectDrawerId(null);
    setWorkflowDrawer(null);
    setGroupDrawerOpen(true);
  }, [setInspectedArtifact, setInspectedCitation]);

  const handleCreateGroup = useCallback(
    async (context?: { scope?: "personal" | "project" | "organization"; projectId?: string | null }) => {
      if (!session) return;
      setNavOpen(false);
      const inheritedProjectId = context?.projectId !== undefined ? context.projectId : activeProjectId;
      const inheritedScope =
        context?.scope ?? (inheritedProjectId ? "project" : isOrgSpace ? "organization" : "personal");
      const result = await modal.open(CreateGroupModal, {
        session,
        projects,
        isOrgSpace,
        defaultScope: inheritedScope,
        defaultProjectId: inheritedProjectId,
      });
      if (!result) return;
      const created = await groupsApi(session).create({
        name: result.name,
        scope: result.scope,
        project_id: result.scope === "project" ? result.projectId : null,
      });
      if (result.teamId) {
        await groupsApi(session).applyTeamPreset(created.group_id, result.teamId);
      }
      await Promise.all([
        refetchGroups(),
        queryClient.invalidateQueries({ queryKey: ["groups-list-all"] }),
      ]);
      navigateTo({ kind: "group", groupId: created.group_id });
      if (!result.teamId) {
        openGroupDrawer();
      } else {
        setGroupDrawerOpen(false);
      }
    },
    [activeProjectId, isOrgSpace, modal, navigateTo, openGroupDrawer, projects, queryClient, refetchGroups, session],
  );

  const handleCreateProject = useCallback(async () => {
    if (!session) return;
    setNavOpen(false);
    const name = await modal.open(CreateProjectModal, {});
    if (!name) return;
    const created = await createProject(session, name);
    await refetchProjects();
    setActiveProjectId(created.project_id);
    navigateTo({ kind: "chat-new" });
  }, [modal, navigateTo, refetchProjects, session]);

  const handleSwitchSpace = useCallback(
    (targetSpace: TenantSpace) => {
      if (!session || targetSpace.tenant_id === session.tenantId) return;
      try {
        window.localStorage.setItem(
          `dap.spacePos.${session.tenantId}`,
          JSON.stringify({
            routeUrl: workspaceRouteToUrl(route),
            projectId: activeProjectId,
          }),
        );
        window.localStorage.setItem("dap.activeSpaceId", targetSpace.tenant_id);
      } catch {
        // Ignore storage quota errors.
      }
      // Abort active SSE streams so old-space events never cross-wire (does NOT cancel background server runs).
      for (const { ctrl } of streams.current.values()) {
        ctrl.abort();
      }
      streams.current.clear();
      setInspectedArtifact(null);
      setInspectedCitation(null);
      setProjectDrawerId(null);
      setWorkflowDrawer(null);
      setGroupDrawerOpen(false);
      clearAttachments();
      setKnowledge(null);
      queryClient.clear();

      const existingSpaces = session.spaces ?? [];
      const spacesWithTarget = existingSpaces.some((s) => s.tenant_id === targetSpace.tenant_id)
        ? existingSpaces
        : [...existingSpaces, targetSpace];
      const nextSession = {
        ...session,
        spaces: spacesWithTarget,
        tenantId: targetSpace.tenant_id,
        workspaceId: targetSpace.workspace_id,
        tenantName: targetSpace.tenant_name,
        role: targetSpace.role,
      };
      setSession(nextSession);
      lastSequencesRef.current = {};
      chatDraftsRef.current.clear();

      let restored = false;
      try {
        const raw = window.localStorage.getItem(`dap.spacePos.${targetSpace.tenant_id}`);
        if (raw) {
          const parsed = JSON.parse(raw) as {
            routeUrl?: string;
            projectId?: string | null;
          };
          setActiveProjectId(parsed.projectId ?? null);
          if (parsed.routeUrl) {
            router.replace(parsed.routeUrl);
            restored = true;
          }
        }
      } catch {
        // Ignore corrupt saved position.
      }
      if (!restored) {
        setActiveProjectId(null);
        navigateTo({ kind: "chat-new" }, true);
      }
    },
    [
      activeProjectId,
      clearAttachments,
      navigateTo,
      queryClient,
      route,
      router,
      session,
      setInspectedArtifact,
      setInspectedCitation,
      setSession,
    ],
  );

  const handleCreateSpace = useCallback(
    async (name: string) => {
      if (!session) return;
      const created = await createTenantSpace(session, name);
      const updatedSpaces = [...(session.spaces ?? []), created];
      const nextSession = { ...session, spaces: updatedSpaces };
      setSession(nextSession);
      lastSequencesRef.current = {};
      chatDraftsRef.current.clear();
      handleSwitchSpace(created);
    },
    [handleSwitchSpace, session, setSession],
  );

  const handleSelectAttention = useCallback(
    (item: AttentionItem) => {
      setNavOpen(false);
      if (item.kind === "connector_auth") {
        openSettings({ initialTab: "extensions", initialExtensionsTab: "connectors" });
        return;
      }
      if (item.workflow_id) {
        navigateTo({
          kind: "workflow",
          workflowId: item.workflow_id,
          runId: item.workflow_run_id ?? null,
        });
        return;
      }
      if (item.conversation_id) {
        navigateTo({
          kind: "chat",
          conversationId: item.conversation_id,
          branchId: item.branch_id ?? null,
        });
      }
    },
    [navigateTo, openSettings],
  );

  const handleDismissAttention = useCallback(
    async (itemId: string) => {
      if (!session) return;
      try {
        await dismissAttention(session, itemId);
        await refetchAttention();
      } catch {
        // Ignore transient network errors on dismiss.
      }
    },
    [refetchAttention, session],
  );

  // Route is the single source of truth: sync workspace view, active conversation/group, and preserve drafts.
  useEffect(() => {
    // Save outgoing chat draft before switching conversation scope
    const prevScope = prevDraftScopeRef.current;
    chatDraftsRef.current.set(prevScope, promptInput);

    // Close right-hand page-specific drawers when navigating away from their context
    if (route.kind !== "group") setGroupDrawerOpen(false);
    if (route.kind !== "chat" && route.kind !== "chat-new") setWorkflowDrawer(null);

    if (route.kind === "library") {
      setActiveView("library");
      return;
    }
    if (route.kind === "groups") {
      setActiveView("groups");
      return;
    }
    if (route.kind === "group") {
      setActiveView("group");
      updateNavPrefs((prev) => ({
        ...prev,
        recentGroupVisits: { ...prev.recentGroupVisits, [route.groupId]: Date.now() },
      }));
      return;
    }
    if (route.kind === "workflows") {
      setActiveView("workflows");
      return;
    }
    if (route.kind === "workflow") {
      setActiveView("workflow");
      updateNavPrefs((prev) => ({
        ...prev,
        recentWorkflowVisits: { ...prev.recentWorkflowVisits, [route.workflowId]: Date.now() },
      }));
      return;
    }
    if (route.kind === "chat-new") {
      const nextScope = "new";
      if (prevScope !== nextScope) {
        setPromptInput(chatDraftsRef.current.get(nextScope) ?? "");
        prevDraftScopeRef.current = nextScope;
      }
      setActiveConversation(null, null, true);
      return;
    }
    if (route.kind === "chat") {
      const nextScope = route.conversationId;
      if (prevScope !== nextScope) {
        setPromptInput(chatDraftsRef.current.get(nextScope) ?? "");
        prevDraftScopeRef.current = nextScope;
      }
      if (route.branchId) {
        setActiveConversation(route.conversationId, route.branchId, true);
      } else {
        setActiveView("chat");
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [route]);

  // If user directly visits /chat/:conversationId without ?branch=..., resolve default_branch_id cleanly.
  useEffect(() => {
    if (!session || route.kind !== "chat" || route.branchId) return;
    let cancelled = false;
    fetchBranches(session, route.conversationId)
      .then((list) => {
        if (cancelled || !list.length) return;
        const def = list.find((b) => b.is_default) ?? list[0];
        setActiveConversation(route.conversationId, def.branch_id, true);
      })
      .catch(() => {
        if (!cancelled) setSendError("无法加载该对话，可能不存在或无权限访问。");
      });
    return () => {
      cancelled = true;
    };
  }, [route, session, setActiveConversation]);
  const { activeRunId, activeRunStatus, streamingText, activitySummary, activityPhase, pendingInteraction, liveTrace } =
    (activeBranchId && runs[activeBranchId]) || emptyRun;
  const setRunStatus = useCallback((activeRunStatus: string, pendingInteraction: PendingInteraction | null) => {
    if (activeRunId && activeBranchId) patchRun(activeBranchId, activeRunId, () => ({ activeRunStatus, pendingInteraction }));
  }, [patchRun, activeBranchId, activeRunId]);

  const { data: branches = [] } = useQuery({
    queryKey: ["branches", activeConversationId],
    queryFn: () => fetchBranches(session!, activeConversationId!),
    enabled: !!session && !!activeConversationId,
  });

  async function fork(node: string) {
    if (!session || !activeConversationId || !activeBranchId) return;
    try {
      const created = await forkBranch(session, activeBranchId, node, "");
      await queryClient.invalidateQueries({ queryKey: ["branches", activeConversationId] });
      if (useWorkspaceStore.getState().activeBranchId === activeBranchId) {
        navigateTo({ kind: "chat", conversationId: activeConversationId, branchId: created.branch_id });
      }
    } catch {
      setSendError("未能创建分支，请检查消息及文件权限。");
    }
  }

  useEffect(() => {
    if (session) return;
    bootstrapDevSession()
      .then((s) => { setSession(s); setConnectionFailed(false); })
      .catch(() => setConnectionFailed(true));
  }, [session, setSession]);

  // Auto-recover cleanly if the active org was deleted or current user's membership was revoked (HTTP 403).
  const recoveringTenantRef = useRef(false);
  useEffect(() => {
    const onTenantRevoked = (ev: Event) => {
      const revokedTid = (ev as CustomEvent<{ tenantId?: string | null }>).detail?.tenantId ?? null;
      if (recoveringTenantRef.current) return;
      if (revokedTid && session && revokedTid !== session.tenantId) return;
      recoveringTenantRef.current = true;
      try {
        window.localStorage.removeItem("dap.activeSpaceId");
      } catch {
        // Ignore storage errors.
      }
      bootstrapDevSession()
        .then((fresh) => {
          queryClient.clear();
          setActiveProjectId(null);
          setExpandedProjectIds({});
          setSession(fresh);
          navigateTo({ kind: "chat-new" }, true);
        })
        .catch(() => {
          setConnectionFailed(true);
        })
        .finally(() => {
          recoveringTenantRef.current = false;
        });
    };
    window.addEventListener(TENANT_ACCESS_REVOKED_EVENT, onTenantRevoked);
    return () => window.removeEventListener(TENANT_ACCESS_REVOKED_EVENT, onTenantRevoked);
  }, [navigateTo, queryClient, session, setSession]);

  useEffect(() => {
    if (!commandOpen && commandReturnFocus.current) {
      const target = commandReturnFocus.current;
      commandReturnFocus.current = null;
      requestAnimationFrame(() => {
        if (target && target !== document.body) target.focus();
        else searchButtonRef.current?.focus();
      });
    }
  }, [commandOpen]);

  useEffect(() => {
    const platform = `${navigator.platform} ${navigator.userAgent}`;
    setIsMac(/Mac|iPhone|iPad|iPod/i.test(platform));
  }, []);

  useEffect(() => {
    const handleShortcut = (event: KeyboardEvent) => {
      if (event.isComposing || event.keyCode === 229) return;
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        if (!commandOpen) {
          commandReturnFocus.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
        }
        setCommandOpen(!commandOpen);
      }
    };
    window.addEventListener("keydown", handleShortcut);
    return () => window.removeEventListener("keydown", handleShortcut);
  }, [commandOpen, setCommandOpen]);

  const { data: models = [] } = useQuery({
    queryKey: ["models", session?.tenantId, session?.principalId],
    queryFn: () => fetchModels(session!),
    enabled: !!session,
  });

  useEffect(() => {
    if (!models.length) return;
    if (!models.some((model) => model.model_id === selectedModelId)) {
      setSelectedModelId(models[0].model_id);
    }
  }, [models, selectedModelId, setSelectedModelId]);

  const {
    data: conversations = [],
    isLoading: conversationsLoading,
    isError: conversationsError,
  } = useQuery({
    queryKey: ["conversations", session?.tenantId, session?.principalId, session?.workspaceId],
    queryFn: () => fetchConversations(session!),
    enabled: !!session,
  });

  const activeConversation = useMemo(
    () => conversations.find((c) => c.conversation_id === activeConversationId) ?? null,
    [conversations, activeConversationId],
  );
  const globalMemoryEnabled = activeConversation?.memory_policy
    ? Boolean(activeConversation.memory_policy.global_read && activeConversation.memory_policy.archive_recall)
    : draftGlobalMemory;

  const handleToggleGlobalMemory = useCallback(
    async (enabled: boolean) => {
      if (!activeConversationId || !session) {
        setDraftGlobalMemory(enabled);
        return;
      }
      if (updatingMemoryPolicy) return;
      setUpdatingMemoryPolicy(true);
      try {
        await updateConversationMemoryPolicy(session, activeConversationId, {
          global_read: enabled,
          global_write: enabled,
          archive_recall: enabled,
          project_memory: enabled,
        });
        setSendError(null);
        await queryClient.invalidateQueries({
          queryKey: ["conversations", session.tenantId, session.principalId, session.workspaceId],
        });
      } catch {
        setSendError("未能更新记忆设置，请检查连接后重试。");
      } finally {
        setUpdatingMemoryPolicy(false);
      }
    },
    [activeConversationId, session, updatingMemoryPolicy, queryClient],
  );

  const { data: messages = [] } = useQuery({
    queryKey: ["messages", activeBranchId],
    queryFn: () => fetchMessages(session!, activeBranchId!),
    enabled: !!session && !!activeBranchId,
  });

  const chatViewportRef = useRef<HTMLDivElement>(null);
  const initialScrolledBranchRef = useRef<string | null>(null);
  const [chatAwayFromBottom, setChatAwayFromBottom] = useState(false);

  const scrollChatToBottom = useCallback((behavior: ScrollBehavior = "smooth") => {
    const el = chatViewportRef.current;
    if (!el) return;
    setChatAwayFromBottom(false);
    if (behavior === "smooth" && typeof el.scrollTo === "function") {
      el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
    } else {
      el.scrollTop = el.scrollHeight;
    }
  }, []);

  const handleChatViewportScroll = useCallback(() => {
    const el = chatViewportRef.current;
    if (!el) return;
    const distanceFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
    setChatAwayFromBottom(distanceFromBottom >= 72);
  }, []);

  useEffect(() => {
    initialScrolledBranchRef.current = null;
    setChatAwayFromBottom(false);
  }, [activeBranchId]);

  useEffect(() => {
    if (!activeBranchId || messages.length === 0) return;
    if (initialScrolledBranchRef.current === activeBranchId) return;
    initialScrolledBranchRef.current = activeBranchId;
    scrollChatToBottom("auto");
    const raf = window.requestAnimationFrame(() => scrollChatToBottom("auto"));
    const timer = window.setTimeout(() => scrollChatToBottom("auto"), 90);
    return () => {
      window.cancelAnimationFrame(raf);
      window.clearTimeout(timer);
    };
  }, [activeBranchId, messages.length, scrollChatToBottom]);

  const { data: artifacts = [] } = useQuery({
    queryKey: ["artifacts", activeConversationId],
    queryFn: () => fetchArtifacts(session!, activeConversationId!),
    enabled: !!session && !!activeConversationId,
  });

  const {
    data: libraryFiles = [],
    refetch: refetchLibrary,
  } = useQuery({
    queryKey: ["library", session?.workspaceId],
    queryFn: () => fetchLibraryFiles(session!),
    enabled: !!session && (activeView === "library" || commandOpen),
  });

  const pickerModels: PickerModel[] = useMemo(
    () =>
      models.length
        ? models.map((m) => ({
            id: m.model_id,
            name: m.label.includes("/") ? m.label.split("/").slice(1).join("/") : m.label,
            // Older API deployments exposed the internal adapter name; never show it as a provider.
            provider: m.provider === "deep-agent-cli" ? undefined : m.provider,
            description: m.description === "Configured default model profile" ? undefined : m.description,
          }))
        : [{ id: "default", name: "默认模型", provider: "Deep Agent" }],
    [models],
  );

  const subscribeToRun = useCallback(
    (runId: string, branchId: string, conversationId: string) => {
      if (!session) return;
      const existing = streams.current.get(branchId);
      if (existing && existing.runId === runId && !existing.ctrl.signal.aborted) {
        return;
      }
      existing?.ctrl.abort();
      const ctrl = new AbortController();
      streams.current.set(branchId, { runId, ctrl });
      const setRunStatus = (activeRunStatus: string, pendingInteraction?: PendingInteraction | null) =>
        patchRun(branchId, runId, () => ({ activeRunStatus, pendingInteraction: pendingInteraction ?? null }));
      const handleEvent = (evt: PresentationEventEnvelope) => {
        if (ctrl.signal.aborted || evt.run_id !== runId || evt.branch_id !== branchId ||
            evt.conversation_id !== conversationId || evt.tenant_id !== session.tenantId) return;
        lastSequencesRef.current[runId] = evt.sequence;
        if (evt.event_type === "MessageDelta") {
          const chunk = String(evt.payload.text ?? "");
          const didReset = Boolean(evt.payload.reset);
          patchRun(branchId, runId, (current) => ({
            streamingText: didReset ? chunk : current.streamingText + chunk,
            ...(chunk
              ? {
                  activitySummary: "正在生成回答",
                  activityPhase: "writing",
                }
              : {}),
          }));
        } else if (evt.event_type === "ThinkingDelta") {
          const chunk = String(evt.payload.text ?? "");
          const done = Boolean(evt.payload.done);
          patchRun(branchId, runId, (current) => ({
            liveTrace: applyPresentationEventToTrace(current.liveTrace, evt),
            ...(!done && chunk
              ? {
                  activitySummary: "正在思考",
                  activityPhase: "thinking",
                }
              : {}),
          }));
        } else if (evt.event_type === "ActivitySummaryUpdated") {
          const summary = String(evt.payload.summary ?? "");
          const phase = String(evt.payload.phase ?? "thinking");
          patchRun(branchId, runId, ({ liveTrace }) => ({
            activitySummary: summary,
            activityPhase: phase,
            liveTrace: applyPresentationEventToTrace(liveTrace, evt),
          }));
        } else if (evt.event_type === "ArtifactAvailable") {
          void queryClient.invalidateQueries({ queryKey: ["artifacts", conversationId] });
        } else if (evt.event_type === "HumanInputRequired") {
          if (useWorkspaceStore.getState().activeBranchId === branchId) {
            setInteractionReceipt(null);
            setInteractionError(null);
          }
          setRunStatus("WAITING_INPUT", {
            kind: "human_input",
            prompt: (evt.payload.prompt as HumanInputPrompt) ?? {},
          });
        } else if (evt.event_type === "RunStateChanged") {
          setRunStatus(String(evt.payload.status ?? "RUNNING"), undefined);
        } else if (evt.event_type === "RunCompleted") {
          const finalStatus = String(evt.payload.status ?? "COMPLETED");
          const currentTrace = useWorkspaceStore.getState().runs[branchId]?.liveTrace ?? [];
          const completedDurationMs =
            typeof evt.payload.duration_ms === "number" ? evt.payload.duration_ms : null;
          const completedUsage =
            evt.payload.usage && typeof evt.payload.usage === "object"
              ? (evt.payload.usage as TokenUsage)
              : null;
          if (currentTrace.length > 0) {
            queryClient.setQueryData(
              ["run-trace", session.tenantId, session.principalId, runId],
              {
                run_id: runId,
                status: finalStatus,
                duration_ms: completedDurationMs,
                usage: completedUsage,
                items: currentTrace
                  .map((item) => ({ ...item, active: false }))
                  .filter((item) => (item.kind === "thinking" ? item.text.trim().length > 0 : item.summary.trim().length > 0)),
              },
            );
          }
          setRunStatus(finalStatus, null);
          const refreshMessages = queryClient.refetchQueries({ queryKey: ["messages", branchId] });
          void queryClient.invalidateQueries({ queryKey: ["run-trace", session.tenantId, session.principalId, runId] });
          void queryClient.invalidateQueries({ queryKey: ["artifacts", conversationId] });
          void queryClient.invalidateQueries({
            queryKey: ["conversations", session.tenantId, session.principalId, session.workspaceId],
          });
          if (finalStatus === "COMPLETED") {
            void refreshMessages.finally(() => {
              patchRun(branchId, runId, () => emptyRun);
            });
          }
        }
      };

      void streamRunPresentationEvents(
        session,
        runId,
        handleEvent,
        ctrl.signal,
        lastSequencesRef.current[runId] ?? 0,
      ).catch(() => {
        if (!ctrl.signal.aborted && useWorkspaceStore.getState().activeBranchId === branchId)
          setSendError("连接中断，请重新打开此分支。");
      }).finally(() => {
        if (streams.current.get(branchId)?.ctrl === ctrl) streams.current.delete(branchId);
      });
    },
    [session, patchRun, queryClient],
  );

  // Reconnect automatically if returning to a branch with an active or waiting background run
  useEffect(() => {
    if (!session || !activeBranchId || !activeConversationId) return;
    let cancelled = false;
    fetchBranchRuns(session, activeBranchId)
      .then((runs) => {
        if (cancelled || streams.current.has(activeBranchId)) return;
        const latest = runs[0];
        if (!latest) return;
        if (["QUEUED", "PREPARING", "RECOVERING", "RUNNING", "WAITING_INPUT", "PAUSED"].includes(latest.status)) {
          beginRun(activeBranchId, latest.run_id);
          patchRun(activeBranchId, latest.run_id, () => ({
            activeRunStatus: latest.status, pendingInteraction: latest.pending_interaction,
          }));
          if (["QUEUED", "PREPARING", "RECOVERING", "RUNNING"].includes(latest.status)) {
            subscribeToRun(latest.run_id, activeBranchId, activeConversationId);
          }
        }
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [session, activeBranchId, activeConversationId, beginRun, patchRun, subscribeToRun]);

  useEffect(() => { setSendError(null); }, [activeConversationId, activeBranchId]);

  const uploadSingleFile = useCallback(
    async (file: File, existingLocalId?: string) => {
      if (!session) return;
      const localId = existingLocalId ?? `att_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
      const upload = new AbortController();
      if (existingLocalId) {
        updateAttachment(localId, { status: "uploading", error: undefined, upload });
      } else {
        addAttachment({
          localId,
          filename: file.name,
          contentType: file.type || "application/octet-stream",
          sizeBytes: file.size,
          previewUrl: file.type.startsWith("image/") ? URL.createObjectURL(file) : undefined,
          upload,
          status: "uploading",
          rawFile: file,
        });
      }
      try {
        const uploaded = await uploadLibraryFile(session, file, upload.signal);
        void queryClient.invalidateQueries({ queryKey: ["library", session.workspaceId] });
        updateAttachment(localId, { fileId: uploaded.file_id, status: "ready", upload: undefined });
      } catch {
        if (upload.signal.aborted) return;
        updateAttachment(localId, {
          status: "error",
          upload: undefined,
          error: "上传失败",
        });
      }
    },
    [session, addAttachment, updateAttachment, queryClient],
  );

  const handleFilesSelected = useCallback(
    (fileList: FileList | File[]) => {
      Array.from(fileList).forEach((f) => {
        void uploadSingleFile(f);
      });
    },
    [uploadSingleFile],
  );

  const handleDelete = async (file: LibraryFile) => {
    if (!session || deleting) return;
    setDeleteFailed(false);
    setDeleting(true);
    try {
      if (!(await modal.confirm({
        title: "从文件库删除此文件？",
        description: file.filename,
        action: "删除",
        destructive: true,
      }))) return;
      await deleteLibraryFile(session, file.file_id);
      for (const item of attachments) {
        if (item.fileId === file.file_id) removeAttachment(item.localId);
      }
      await refetchLibrary();
    } catch {
      setDeleteFailed(true);
    } finally {
      setDeleting(false);
    }
  };

  const handleOpenLibraryPicker = useCallback(async () => {
    if (!session) return;
    const picked = await modal.open(LibraryPickerModal, { session });
    if (!picked?.length) return;
    picked.forEach((f) => {
      addAttachment({
        localId: `lib_${f.file_id}`,
        fileId: f.file_id,
        filename: f.filename,
        contentType: f.content_type,
        sizeBytes: f.size_bytes,
        status: "ready",
      });
    });
  }, [session, modal, addAttachment]);

  const handleSend = useCallback(
    async (text: string, effort?: PromptEffort, idempotencyKey?: string) => {
      if (!session) return;
      const readyIds = attachments.filter((a) => a.status === "ready" && a.fileId).map((a) => a.fileId!);
      if (!text.trim() && readyIds.length === 0) return;

      let convId = activeConversationId;
      let branchId = activeBranchId;
      if (!convId || !branchId) {
        const created = await createConversation(session, {
          model_id: selectedModelId,
          project_id: activeProjectId,
          memory_policy: {
            global_read: draftGlobalMemory,
            global_write: draftGlobalMemory,
            archive_recall: draftGlobalMemory,
            project_memory: draftGlobalMemory,
          },
        });
        convId = created.conversation_id;
        branchId = created.default_branch_id;
        if (useWorkspaceStore.getState().activeConversationId !== activeConversationId) return;
        chatDraftsRef.current.set("new", "");
        prevDraftScopeRef.current = convId;
        setActiveConversation(convId, branchId, true);
        navigateTo({ kind: "chat", conversationId: convId, branchId }, true);
        void queryClient.invalidateQueries({ queryKey: ["conversations", session.tenantId, session.principalId, session.workspaceId] });
      }


      const run = await startRun(session, branchId, {
        prompt: text.trim(),
        attachment_ids: readyIds,
        knowledge_space_id: selectedSpace?.space_id,
        model_id: selectedModelId,
        reasoning_effort: effort?.id,
        ...(idempotencyKey ? { idempotency_key: idempotencyKey } : {}),
      });
      void queryClient.invalidateQueries({ queryKey: ["messages", branchId] });
      void queryClient.invalidateQueries({
        queryKey: ["conversations", session.tenantId, session.principalId, session.workspaceId],
      });
      // Core's session summary runs asynchronously on the first turn; refresh the sidebar title shortly after.
      if (!activeConversationId) {
        const convQueryKey = ["conversations", session.tenantId, session.principalId, session.workspaceId] as const;
        window.setTimeout(() => {
          void queryClient.invalidateQueries({ queryKey: convQueryKey });
        }, 3000);
      }
      setKnowledge(prev => prev === selectedSpace ? null : prev);
      if (useWorkspaceStore.getState().activeBranchId === branchId) clearAttachments();
      beginRun(branchId, run.run_id);
      subscribeToRun(run.run_id, branchId, convId);
    },
    [
      session,
      attachments,
      selectedSpace,
      activeConversationId,
      activeBranchId,
      activeProjectId,
      selectedModelId,
      draftGlobalMemory,
      setActiveConversation,
      navigateTo,
      clearAttachments,
      beginRun,
      subscribeToRun,
      queryClient,
    ],
  );

  useEffect(() => {
    if (activeRunId && lastInteractionRun.current !== activeRunId) {
      lastInteractionRun.current = activeRunId;
      setInteractionBusy(false);
      setInteractionError(null);
      setInteractionReceipt(null);
    }
  }, [activeRunId]);

  useEffect(() => {
    setInteractionReceipt(null);
  }, [activeConversationId, activeBranchId]);

  const handleHumanInputSubmit = useCallback(
    async (values: Record<string, unknown>, secrets: Record<string, string>) => {
      if (!session || !activeRunId || !activeBranchId || !activeConversationId || interactionBusy) return;
      const previousInteraction = pendingInteraction;
      setInteractionBusy(true);
      setInteractionError(null);
      setInteractionReceipt(null);
      try {
        await submitHumanInput(session, activeRunId, values, secrets);
        setRunStatus("RUNNING", null);
        setInteractionReceipt(Object.keys(secrets).length > 0 ? "已安全提交信息" : "已提交补充信息");
        void queryClient.invalidateQueries({ queryKey: ["attention"] });
        subscribeToRun(activeRunId, activeBranchId, activeConversationId);
      } catch {
        setInteractionError("提交失败，请检查当前任务状态。");
        setRunStatus("WAITING_INPUT", previousInteraction);
      } finally {
        setInteractionBusy(false);
      }
    },
    [
      session,
      activeRunId,
      activeBranchId,
      activeConversationId,
      pendingInteraction,
      interactionBusy,
      setRunStatus,
      subscribeToRun,
    ],
  );

  const archived = branches.find(b => b.branch_id === activeBranchId)?.archived;
  const isRunning = activeRunStatus === "RECOVERING" || activeRunStatus === "RUNNING" || activeRunStatus === "PREPARING" || activeRunStatus === "QUEUED";

  const handlePaste = (e: React.ClipboardEvent) => {
    const items = Array.from(e.clipboardData.items);
    const pastedFiles = items
      .filter((item) => item.kind === "file")
      .map((item) => item.getAsFile())
      .filter((f): f is File => f !== null);
    if (pastedFiles.length > 0) {
      e.preventDefault();
      handleFilesSelected(pastedFiles);
    }
  };

  const sidebar = (
      <aside className="flex h-full min-h-0 w-full shrink-0 flex-col overflow-hidden bg-background text-foreground lg:w-72 xl:w-80">
        <div className="flex items-center justify-between px-4 py-3.5 max-lg:pr-12">
          <span className="text-lg font-bold tracking-tight text-foreground">Deep Agent</span>
          <div className="flex items-center gap-1">
            <Tooltip>
              <TooltipTrigger
                ref={searchButtonRef}
                type="button"
                aria-label="全局搜索"
                aria-keyshortcuts="Control+K Meta+K"
                onClick={() => {
                  commandReturnFocus.current =
                    document.activeElement instanceof HTMLElement ? document.activeElement : null;
                  setNavOpen(false);
                  setCommandOpen(true);
                }}
                className="flex size-8 items-center justify-center rounded-lg text-muted-foreground transition-colors hover:bg-muted hover:text-foreground active:scale-95 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
              >
                <Search className="size-4" />
              </TooltipTrigger>
              {!compact && <TooltipContent side="bottom">
                全局搜索
                <KbdGroup>
                  <Kbd>{isMac ? "⌘" : "Ctrl"}</Kbd>
                  <Kbd>K</Kbd>
                </KbdGroup>
              </TooltipContent>}
            </Tooltip>
            <button
              type="button"
              aria-label="切换主题"
              onClick={() => setTheme(theme === "dark" ? "light" : "dark")}
              className="flex size-8 items-center justify-center rounded-lg text-muted-foreground transition-colors hover:bg-muted hover:text-foreground active:scale-95 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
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
          </div>
        </div>

        <nav className="space-y-1 px-2.5" aria-label="主导航">
          <button
            type="button"
            data-testid="nav-chat-new"
            aria-current={route.kind === "chat-new" ? "page" : undefined}
            onClick={() => { setNavOpen(false); startNewConversation(); }}
            className={`flex w-full cursor-pointer items-center gap-2 rounded-xl px-3 py-2 text-sm font-medium transition-colors ${
              route.kind === "chat-new"
                ? "bg-neutral-200/80 text-neutral-950 dark:bg-neutral-800 dark:text-white"
                : "text-neutral-700 hover:bg-neutral-200/60 dark:text-neutral-300 dark:hover:bg-neutral-800"
            }`}
          >
            <MessageSquarePlus className="size-4" /> 新建对话
          </button>
          <button
            type="button"
            data-testid="nav-library"
            aria-current={activePrimaryNav === "library" ? "page" : undefined}
            onClick={() => { setNavOpen(false); navigateTo({ kind: "library" }); }}
            className={`flex w-full cursor-pointer items-center gap-2 rounded-xl px-3 py-2 text-sm font-medium transition-colors ${
              activePrimaryNav === "library"
                ? "bg-neutral-200/80 text-neutral-950 dark:bg-neutral-800 dark:text-white"
                : "text-neutral-700 hover:bg-neutral-200/60 dark:text-neutral-300 dark:hover:bg-neutral-800"
            }`}
          >
            <FolderOpen className="size-4" /> 资料
          </button>
          <button
            type="button"
            data-testid="nav-groups"
            aria-current={activePrimaryNav === "groups" ? "page" : undefined}
            onClick={() => {
              setNavOpen(false);
              navigateTo({ kind: "groups" });
            }}
            className={`flex w-full cursor-pointer items-center gap-2 rounded-xl px-3 py-2 text-sm font-medium transition-colors ${
              activePrimaryNav === "groups"
                ? "bg-neutral-200/80 text-neutral-950 dark:bg-neutral-800 dark:text-white"
                : "text-neutral-700 hover:bg-neutral-200/60 dark:text-neutral-300 dark:hover:bg-neutral-800"
            }`}
          >
            <Users className="size-4" /> 群聊
          </button>
          <button
            type="button"
            data-testid="nav-workflows"
            aria-current={activePrimaryNav === "workflows" ? "page" : undefined}
            onClick={() => {
              setNavOpen(false);
              navigateTo({ kind: "workflows" });
            }}
            className={`flex w-full cursor-pointer items-center gap-2 rounded-xl px-3 py-2 text-sm font-medium transition-colors ${
              activePrimaryNav === "workflows"
                ? "bg-neutral-200/80 text-neutral-950 dark:bg-neutral-800 dark:text-white"
                : "text-neutral-700 hover:bg-neutral-200/60 dark:text-neutral-300 dark:hover:bg-neutral-800"
            }`}
          >
            <Workflow className="size-4" /> 工作流
          </button>
          <div ref={navMoreRef} className="relative">
            <button
              type="button"
              aria-haspopup="menu"
              aria-expanded={navMoreOpen}
              onClick={() => setNavMoreOpen((prev) => !prev)}
              className={`flex w-full cursor-pointer items-center gap-2 rounded-xl px-3 py-2 text-sm font-medium transition-colors ${
                navMoreOpen
                  ? "bg-neutral-200/80 text-neutral-950 dark:bg-neutral-800 dark:text-white"
                  : "text-neutral-700 hover:bg-neutral-200/60 dark:text-neutral-300 dark:hover:bg-neutral-800"
              }`}
            >
              <MoreHorizontal className="size-4" /> 更多
            </button>
            {navMoreOpen && (
              <div
                role="menu"
                aria-label="更多导航"
                className="absolute left-0 right-0 top-full z-40 mt-1 rounded-xl border border-border bg-popover p-1 text-xs text-popover-foreground shadow-lg"
              >
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    setNavMoreOpen(false);
                    setNavOpen(false);
                    void handleCreateProject();
                  }}
                  className="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left transition-colors hover:bg-muted"
                >
                  <Folder className="size-3.5 text-muted-foreground" />
                  <span>新建项目</span>
                </button>
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    setNavMoreOpen(false);
                    setNavOpen(false);
                    void handleCreateGroup();
                  }}
                  className="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left transition-colors hover:bg-muted"
                >
                  <Users className="size-3.5 text-muted-foreground" />
                  <span>新建协作群组</span>
                </button>
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    setNavMoreOpen(false);
                    setNavOpen(false);
                    navigateTo({ kind: "workflows" });
                  }}
                  className="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left transition-colors hover:bg-muted"
                >
                  <Workflow className="size-3.5 text-muted-foreground" />
                  <span>管理工作流</span>
                </button>
                <div className="my-1 border-t border-border/70" />
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    setNavMoreOpen(false);
                    setNavOpen(false);
                    openSettings({ initialTab: "extensions" });
                  }}
                  className="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left transition-colors hover:bg-muted"
                >
                  <SlidersHorizontal className="size-3.5 text-muted-foreground" />
                  <span>技能与连接器</span>
                </button>
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    setNavMoreOpen(false);
                    setNavOpen(false);
                    openSettings({ initialTab: "memory" });
                  }}
                  className="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left transition-colors hover:bg-muted"
                >
                  <Brain className="size-3.5 text-muted-foreground" />
                  <span>记忆管理</span>
                </button>
              </div>
            )}
          </div>
        </nav>

        <AttentionPopover
          items={attentionItems}
          onSelect={handleSelectAttention}
          onDismiss={(id) => void handleDismissAttention(id)}
        />

        <div className="mt-2 flex-1 overflow-y-auto px-2.5 pb-3">
          {projects.length > 0 && (
            <div className="mt-4" data-testid="sidebar-projects-section">
              <div className="flex items-center justify-between px-3 pb-1.5 pt-1 text-xs font-semibold tracking-wide text-foreground/80">
                <span>项目</span>
                <button
                  type="button"
                  aria-label="新建项目"
                  onClick={() => void handleCreateProject()}
                  className="cursor-pointer rounded px-1.5 py-0.5 text-xs font-semibold text-foreground/70 transition-colors hover:bg-muted hover:text-foreground"
                >
                  +
                </button>
              </div>
              <div className="space-y-0.5">
                {projects.map((proj) => {
                  const isExpanded = Boolean(expandedProjectIds[proj.project_id]);
                  const projConvs = conversations.filter(
                    (c) =>
                      c.project_id === proj.project_id &&
                      c.has_messages !== false &&
                      !(c.title || "").startsWith("群组 · ") &&
                      !(c.title || "").startsWith("工作流 · "),
                  );
                  const projGroups = groups.filter(
                    (g) => !g.archived && (g.project_id === proj.project_id || (g.linked_project_ids ?? []).includes(proj.project_id)),
                  );
                  const projWorkflows = workflows.filter(
                    (w) => !w.archived && (w.project_id === proj.project_id || (w.linked_project_ids ?? []).includes(proj.project_id)),
                  );
                  return (
                    <div key={proj.project_id}>
                      <div className="group flex items-center gap-1 rounded-lg px-2 py-1.5 text-sm text-neutral-600 transition-colors hover:bg-neutral-200/40 dark:text-muted-foreground dark:hover:bg-neutral-800/60">
                        <button
                          type="button"
                          aria-expanded={isExpanded}
                          onClick={() =>
                            setExpandedProjectIds((prev) => ({
                              ...prev,
                              [proj.project_id]: !prev[proj.project_id],
                            }))
                          }
                          className="flex min-w-0 flex-1 cursor-pointer items-center gap-1.5 text-left"
                        >
                          {isExpanded ? (
                            <ChevronDown className="size-3.5 shrink-0 opacity-60" />
                          ) : (
                            <ChevronRight className="size-3.5 shrink-0 opacity-60" />
                          )}
                          {isExpanded ? (
                            <FolderOpen className="size-3.5 shrink-0" />
                          ) : (
                            <Folder className="size-3.5 shrink-0" />
                          )}
                          <span className="truncate">{proj.name}</span>
                        </button>
                        <button
                          type="button"
                          aria-label={`配置项目 ${proj.name}`}
                          onClick={() => openProjectDrawer(proj.project_id)}
                          className="rounded p-1 text-muted-foreground opacity-0 transition-opacity hover:bg-muted hover:text-foreground group-hover:opacity-100 focus-visible:opacity-100"
                        >
                          <SlidersHorizontal className="size-3.5" />
                        </button>
                      </div>
                      {isExpanded && (
                        <div className="ml-4 mt-0.5 space-y-0.5 border-l border-border/50 pl-2.5">
                          {projConvs.map((conv) => (
                            <button
                              key={conv.conversation_id}
                              type="button"
                              onClick={() => {
                                setNavOpen(false);
                                setActiveProjectId(proj.project_id);
                                navigateTo({
                                  kind: "chat",
                                  conversationId: conv.conversation_id,
                                  branchId: conv.default_branch_id,
                                });
                              }}
                              className={`flex w-full cursor-pointer items-center gap-2 rounded-lg px-2 py-1 text-left text-xs transition-colors ${
                                route.kind === "chat" && route.conversationId === conv.conversation_id
                                  ? "bg-neutral-200/80 font-medium text-neutral-950 dark:bg-neutral-800 dark:text-white"
                                  : "text-muted-foreground hover:bg-neutral-200/40 hover:text-foreground dark:hover:bg-neutral-800/60"
                              }`}
                            >
                              <MessageSquare className="size-3 shrink-0 opacity-65" />
                              <span className="truncate">{conv.title}</span>
                            </button>
                          ))}
                          {projGroups.map((grp) => (
                            <button
                              key={grp.group_id}
                              type="button"
                              onClick={() => {
                                setNavOpen(false);
                                navigateTo({ kind: "group", groupId: grp.group_id });
                              }}
                              className={`flex w-full cursor-pointer items-center gap-2 rounded-lg px-2 py-1 text-left text-xs transition-colors ${
                                route.kind === "group" && route.groupId === grp.group_id
                                  ? "bg-neutral-200/80 font-medium text-neutral-950 dark:bg-neutral-800 dark:text-white"
                                  : "text-muted-foreground hover:bg-neutral-200/40 hover:text-foreground dark:hover:bg-neutral-800/60"
                              }`}
                            >
                              <Users className="size-3 shrink-0 opacity-65" />
                              <span className="truncate">{grp.name}</span>
                            </button>
                          ))}
                          {projWorkflows.map((wf) => (
                            <button
                              key={wf.workflow_id}
                              type="button"
                              onClick={() => {
                                setNavOpen(false);
                                navigateTo({ kind: "workflow", workflowId: wf.workflow_id, runId: null });
                              }}
                              className={`flex w-full cursor-pointer items-center gap-2 rounded-lg px-2 py-1 text-left text-xs transition-colors ${
                                route.kind === "workflow" && route.workflowId === wf.workflow_id
                                  ? "bg-neutral-200/80 font-medium text-neutral-950 dark:bg-neutral-800 dark:text-white"
                                  : "text-muted-foreground hover:bg-neutral-200/40 hover:text-foreground dark:hover:bg-neutral-800/60"
                              }`}
                            >
                              <Workflow className="size-3 shrink-0 opacity-65" />
                              <span className="truncate">{wf.name}</span>
                            </button>
                          ))}
                          <button
                            type="button"
                            onClick={() => {
                              setNavOpen(false);
                              setActiveProjectId(proj.project_id);
                              navigateTo({ kind: "chat-new" });
                            }}
                            className="flex w-full cursor-pointer items-center gap-1.5 rounded-lg px-2 py-1 text-left text-[11px] text-muted-foreground/80 transition-colors hover:bg-neutral-200/40 hover:text-foreground dark:hover:bg-neutral-800/60"
                          >
                            <Plus className="size-3 shrink-0" />
                            <span>新建对话</span>
                          </button>
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            </div>
          )}

          {(() => {
            const pinnedWfSet = new Set(navPrefs.pinnedWorkflowIds);
            const pinnedWorkflows = workflows.filter((wf) => !wf.archived && pinnedWfSet.has(wf.workflow_id));
            if (pinnedWorkflows.length === 0) return null;
            return (
              <div className="mt-5" data-testid="sidebar-pinned-workflows-section">
                <div className="flex items-center justify-between px-3 pb-1.5 pt-1 text-xs font-semibold tracking-wide text-foreground/80">
                  <span>置顶工作流</span>
                  <button
                    type="button"
                    onClick={() => {
                      setNavOpen(false);
                      navigateTo({ kind: "workflows" });
                    }}
                    className="cursor-pointer text-[11px] font-normal text-muted-foreground transition-colors hover:text-foreground"
                  >
                    查看全部
                  </button>
                </div>
                <div className="space-y-0.5">
                  {pinnedWorkflows.slice(0, 5).map((wf) => (
                    <button
                      key={wf.workflow_id}
                      type="button"
                      onClick={() => {
                        setNavOpen(false);
                        navigateTo({ kind: "workflow", workflowId: wf.workflow_id, runId: null });
                      }}
                      className={`flex w-full cursor-pointer items-center gap-2 rounded-lg px-2 py-1.5 text-left text-sm transition-colors ${
                        route.kind === "workflow" && route.workflowId === wf.workflow_id
                          ? "bg-neutral-200/80 font-medium text-neutral-950 dark:bg-neutral-800 dark:text-white"
                          : "text-neutral-600 hover:bg-neutral-200/40 dark:text-muted-foreground dark:hover:bg-neutral-800/60"
                      }`}
                    >
                      <Workflow className="size-3.5 shrink-0" />
                      <span className="min-w-0 flex-1 truncate">{wf.name}</span>
                      <Pin className="size-3 shrink-0 opacity-50" />
                    </button>
                  ))}
                </div>
              </div>
            );
          })()}

          {(() => {
            const pinnedGrpSet = new Set(navPrefs.pinnedGroupIds);
            const pinnedGroups = groups.filter((g) => !g.archived && pinnedGrpSet.has(g.group_id));
            if (pinnedGroups.length === 0) return null;

            return (
              <div className="mt-5" data-testid="sidebar-groups-section">
                <div className="flex items-center justify-between px-3 pb-1.5 pt-1 text-xs font-semibold tracking-wide text-foreground/80">
                  <span>置顶群聊</span>
                  <button
                    type="button"
                    onClick={() => {
                      setNavOpen(false);
                      navigateTo({ kind: "groups" });
                    }}
                    className="cursor-pointer text-[11px] font-normal text-muted-foreground transition-colors hover:text-foreground"
                  >
                    查看全部
                  </button>
                </div>
                <div className="space-y-0.5">
                  {pinnedGroups.slice(0, 6).map((grp) => (
                    <button
                      key={grp.group_id}
                      type="button"
                      onClick={() => {
                        setNavOpen(false);
                        navigateTo({ kind: "group", groupId: grp.group_id });
                      }}
                      className={`flex w-full cursor-pointer items-center gap-2 rounded-lg px-2 py-1.5 text-left text-sm transition-colors ${
                        route.kind === "group" && route.groupId === grp.group_id
                          ? "bg-neutral-200/80 font-medium text-neutral-950 dark:bg-neutral-800 dark:text-white"
                          : "text-neutral-600 hover:bg-neutral-200/40 dark:text-muted-foreground dark:hover:bg-neutral-800/60"
                      }`}
                    >
                      <Users className="size-3.5 shrink-0" />
                      <span className="min-w-0 flex-1 truncate">{grp.name}</span>
                      <Pin className="size-3 shrink-0 opacity-45" />
                    </button>
                  ))}
                </div>
              </div>
            );
          })()}

          {(() => {
            const failedConvIds = new Set<string>();
            for (const item of attentionItems) {
              if (item.kind === "run_failed" && item.conversation_id) {
                failedConvIds.add(item.conversation_id);
              }
            }
            if (activeConversationId && activeRunStatus === "FAILED") {
              failedConvIds.add(activeConversationId);
            }
            if (lastFailedPrompt?.convId) {
              failedConvIds.add(lastFailedPrompt.convId);
            }
            const groupConvIds = new Set(groups.map((g) => g.conversation_id));
            const wfConvIds = new Set(
              workflows.map((w) => w.source_conversation_id).filter((id): id is string => Boolean(id)),
            );
            const nonGroupConvs = conversations.filter(
              (c) =>
                !groupConvIds.has(c.conversation_id) &&
                !wfConvIds.has(c.conversation_id) &&
                !(c.title || "").startsWith("群组 · ") &&
                !(c.title || "").startsWith("工作流 · ") &&
                (c.has_messages !== false || (route.kind === "chat" && route.conversationId === c.conversation_id)),
            );
            const pinnedOrder = navPrefs.pinnedConversationIds;
            const pinnedSet = new Set(pinnedOrder);
            const pinnedConvs = pinnedOrder
              .map((id) => nonGroupConvs.find((c) => c.conversation_id === id))
              .filter((c): c is ConversationItem => Boolean(c));
            const unpinnedConvs = nonGroupConvs.filter((c) => !pinnedSet.has(c.conversation_id));
            const visibleConvs = [...pinnedConvs, ...unpinnedConvs].slice(0, 15);
            if (visibleConvs.length === 0) return null;
            return (
              <div className="mt-5" data-testid="sidebar-recent-chats-section">
                <div className="px-3 pb-1.5 pt-1 text-xs font-semibold tracking-wide text-foreground/80">
                  近期对话
                </div>
                <div className="space-y-0.5">
                  {visibleConvs.map((conv) => {
                    const hasFailed = failedConvIds.has(conv.conversation_id);
                    return (
                      <SidebarConversationItem
                        key={conv.conversation_id}
                        conversation={conv}
                        isActive={route.kind === "chat" && route.conversationId === conv.conversation_id}
                        isPinned={pinnedSet.has(conv.conversation_id)}
                        hasFailed={hasFailed}
                        projects={projects}
                        onSelect={() => {
                          setNavOpen(false);
                          setSendError(null);
                          navigateTo({
                            kind: "chat",
                            conversationId: conv.conversation_id,
                            branchId: conv.default_branch_id,
                          });
                        }}
                        onTogglePin={handleTogglePinConversation}
                        onRename={handleRenameConversation}
                        onMoveToProject={handleMoveConversationToProject}
                        onArchive={handleArchiveConversation}
                        onDelete={handleDeleteConversation}
                        onCreateProject={() => void handleCreateProject()}
                      />
                    );
                  })}
                </div>
              </div>
            );
          })()}
        </div>

        <SidebarUserMenu
          session={session}
          isOrgSpace={isOrgSpace}
          onSwitchSpace={(sp) => {
            setNavOpen(false);
            handleSwitchSpace(sp);
          }}
          onCreateSpace={handleCreateSpace}
          onOpenProfile={() => openProfile("profile")}
          onOpenScopeManagement={() => openScopeManagement()}
          onOpenSettings={(tab) => {
            setNavOpen(false);
            openSettings(tab ? { initialTab: tab } : undefined);
          }}
          onOpenAbout={() => {
            setNavOpen(false);
            void modal.open(AboutModal, {});
          }}
          onLogout={() => {
            setNavOpen(false);
            window.location.reload();
          }}
        />
      </aside>
  );

  return (
    <div
      className="flex h-dvh w-full gap-2 overflow-hidden bg-background text-foreground lg:p-2"
      onDragOver={(e) => {
        e.preventDefault();
        setIsDragging(true);
      }}
      onDragLeave={() => setIsDragging(false)}
      onDrop={(e) => {
        e.preventDefault();
        setIsDragging(false);
        if (e.dataTransfer.files?.length) handleFilesSelected(e.dataTransfer.files);
      }}
    >
      {!compact && !(route.kind === "workflow" && workflowFocus) && sidebar}
      <main className="relative flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden">
        {compact && (
          <header className="flex shrink-0 items-center justify-between px-2 py-1">
            <Dialog open={navOpen} onOpenChange={setNavOpen}>
              <DialogTrigger aria-label="打开导航" className="grid size-10 place-items-center rounded-lg hover:bg-muted">
                <Menu className="size-5" />
              </DialogTrigger>
              <DialogContent className="left-0 h-dvh w-[min(22rem,100vw)] max-w-none translate-x-0 rounded-none p-0 sm:max-w-none">
                <DialogTitle className="sr-only">工作空间导航</DialogTitle>
                {sidebar}
              </DialogContent>
            </Dialog>
            <span className="text-lg font-bold tracking-tight text-foreground">Deep Agent</span>
            <button aria-label="新建对话" className="grid size-10 place-items-center rounded-lg hover:bg-muted"
              onClick={startNewConversation}>
              <MessageSquarePlus className="size-5" />
            </button>
          </header>
        )}
        <div className="squircle-card relative z-0 flex min-h-0 flex-1 flex-col overflow-hidden bg-[#ebebeb] p-2 dark:bg-muted/60 lg:rounded-[36px] lg:p-4">
        {isDragging && (
          <div className="pointer-events-none absolute inset-4 z-40 flex items-center justify-center rounded-2xl border-2 border-dashed border-neutral-400 bg-white/85 text-sm font-medium text-neutral-700 dark:bg-neutral-950/85 dark:text-neutral-200">
            释放文件以添加为附件
          </div>
        )}

        {route.kind === "groups" && session ? (
          <GroupsHomeView
            session={session}
            projects={projects}
            activeProjectId={activeProjectId}
            pinnedGroupIds={navPrefs.pinnedGroupIds}
            onTogglePin={handleTogglePinGroup}
            onSelectGroup={(gid) => navigateTo({ kind: "group", groupId: gid })}
            onCreateGroup={(ctx) => void handleCreateGroup(ctx)}
          />
        ) : route.kind === "group" && session ? (
          <GroupChatView
            session={session}
            groupId={route.groupId}
            onOpenDrawer={openGroupDrawer}
            onBackToGroups={() => navigateTo({ kind: "groups" })}
            onOpenModelSettings={() => openSettings({ initialTab: "advanced", initialAdvancedTab: "models" })}
            onInspectRun={(runId) => {
              void modal.open(ExecutionDetailModal, { session, runId }, { wide: true });
            }}
            onSelectCitation={(citation, siblings) => {
              setGroupDrawerOpen(false);
              setWorkflowDrawer(null);
              setProjectDrawerId(null);
              setInspectedArtifact(null);
              setInspectedCitation(citation, siblings);
            }}
          />
        ) : route.kind === "workflows" && session ? (
          <WorkflowsHomeView
            session={session}
            projects={projects}
            activeProjectId={activeProjectId}
            pinnedWorkflowIds={navPrefs.pinnedWorkflowIds}
            onTogglePin={handleTogglePinWorkflow}
            onSelectWorkflow={(wfId, opts) => {
              if (opts?.initialPrompt) {
                setPendingWorkflowPrompt({ workflowId: wfId, prompt: opts.initialPrompt });
              }
              navigateTo({ kind: "workflow", workflowId: wfId, runId: null });
            }}
          />
        ) : route.kind === "workflow" && session ? (
          <WorkflowDetailView
            key={route.workflowId}
            onFocusChange={setWorkflowFocus}
            session={session}
            workflowId={route.workflowId}
            pickerModels={pickerModels}
            initialRunId={route.runId}
            initialPrompt={
              pendingWorkflowPrompt?.workflowId === route.workflowId
                ? pendingWorkflowPrompt.prompt
                : null
            }
            onConsumeInitialPrompt={() => setPendingWorkflowPrompt(null)}
            isPinned={navPrefs.pinnedWorkflowIds.includes(route.workflowId)}
            onTogglePin={() => handleTogglePinWorkflow(route.workflowId)}
            onBackToList={() => navigateTo({ kind: "workflows" })}
            onWorkflowChanged={() => void refetchWorkflows()}
            onSelectCitation={(citation, siblings) => {
              setGroupDrawerOpen(false);
              setWorkflowDrawer(null);
              setProjectDrawerId(null);
              setInspectedArtifact(null);
              setInspectedCitation(citation, siblings);
            }}
          />
        ) : route.kind === "library" ? (() => {
          const libTotalPages = Math.max(1, Math.ceil(libraryFiles.length / libraryPageSize));
          const libSafePage = Math.min(Math.max(1, libraryPage), libTotalPages);
          const pagedLibraryFiles = libraryFiles.slice(
            (libSafePage - 1) * libraryPageSize,
            libSafePage * libraryPageSize,
          );
          return (
          <section data-testid="library-view" className="flex min-h-0 flex-1 flex-col overflow-hidden">
            <div className="shrink-0 px-4 pt-6 sm:px-8 sm:pt-8">
              <div className="mx-auto w-full max-w-[900px]">
                <div className="mb-5 flex items-center justify-between">
                  <h1 className="text-lg font-semibold">资料</h1>
                  <label className="cursor-pointer rounded-xl bg-neutral-900 px-3.5 py-2 text-xs font-medium text-white hover:bg-neutral-800 dark:bg-neutral-100 dark:text-neutral-900 dark:hover:bg-neutral-200">
                    上传文件
                    <input
                      type="file"
                      multiple
                      className="hidden"
                      onChange={(e) => {
                        if (e.target.files?.length) {
                          if (!session) return;
                          const files = Array.from(e.target.files);
                          e.target.value = "";
                          setUploadFailures(0);
                          void Promise.allSettled(files.map((f) => uploadLibraryFile(session, f))).then((results) => {
                            setUploadFailures(results.filter((r) => r.status === "rejected").length);
                            return refetchLibrary();
                          });
                        }
                      }}
                    />
                  </label>
                </div>
                {session && (
                  <KnowledgePanel
                    key={[session.tenantId, session.principalId].join(":")}
                    version={libraryFiles.map((f) => f.file_id).join(":")}
                    session={session}
                    refresh={() => void refetchLibrary()}
                    className="mb-0"
                    onAskInChat={(sp) => {
                      navigateTo({ kind: "chat-new" });
                      if (sp) {
                        setKnowledge({ ...sp, scope: draftScope });
                      } else {
                        setKnowledge(null);
                      }
                    }}
                  />
                )}
                {uploadFailures > 0 && <p role="alert" className="mt-2 text-sm text-destructive">{uploadFailures} 个文件上传失败，请重试。</p>}
                {deleteFailed && <p role="alert" className="mt-2 text-sm text-destructive">文件删除失败，请重试。</p>}
              </div>
            </div>

            <CollectionScrollArea
              scrollRef={libraryScrollRef}
              maskTestId="library-scroll-fade-mask"
              scrollTestId="library-scroll-container"
              ariaLabel="资料文件列表"
              viewportClassName="px-4 sm:px-8"
            >
              {libraryFiles.length === 0 ? (
                <div className="rounded-2xl border border-dashed border-border/80 bg-background/40 py-12 text-center text-sm text-muted-foreground">
                  暂无文件
                </div>
              ) : (
                <div className="divide-y divide-border/60 rounded-2xl border border-border/70 bg-background/70">
                  {pagedLibraryFiles.map((file) => (
                    <LibraryFileRow
                      key={file.file_id}
                      session={session}
                      file={file}
                      active={inspectedCitation?.active.fileId === file.file_id}
                      deleting={deleting}
                      onPreviewDocument={(f) => {
                        setGroupDrawerOpen(false);
                        setWorkflowDrawer(null);
                        setProjectDrawerId(null);
                        setInspectedArtifact(null);
                        setInspectedCitation(
                          {
                            id: f.file_id,
                            kind: "file",
                            label: f.filename,
                            title: "原件预览",
                            sourceName: f.filename,
                            fileId: f.file_id,
                            snippet: "",
                          },
                          [],
                        );
                      }}
                      onDelete={(f) => void handleDelete(f)}
                    />
                  ))}
                </div>
              )}
            </CollectionScrollArea>

            {libraryFiles.length > 0 && (
              <div className="shrink-0 px-4 pt-3 pb-4 sm:px-8 sm:pb-6">
                <div className="mx-auto w-full max-w-[900px]">
                  <ListPagination
                    className="mt-0"
                    totalItems={libraryFiles.length}
                    page={libSafePage}
                    pageSize={libraryPageSize}
                    onPageChange={(nextPage) => {
                      setLibraryPage(nextPage);
                      libraryScrollRef.current?.scrollTo({ top: 0, behavior: "smooth" });
                    }}
                    onPageSizeChange={(nextSize) => {
                      setLibraryPageSize(nextSize);
                      setLibraryPage(1);
                      libraryScrollRef.current?.scrollTo({ top: 0 });
                    }}
                    testId="library-pagination"
                  />
                </div>
              </div>
            )}
          </section>
          );
        })() : (
          <>
            {session && activeConversationId && activeBranchId && (
              <BranchNavigation key={activeConversationId} session={session} conversation={activeConversationId} branches={branches} current={activeBranchId}
                select={id => navigateTo({ kind: "chat", conversationId: activeConversationId, branchId: id })}
                waiting={new Set(branches.filter(b => runs[b.branch_id]?.pendingInteraction).map(b => b.branch_id))} />
            )}
            {/* Conversation Stream with Top Scroll Edge Fade Mask */}
            <div
              data-testid="chat-scroll-fade-mask"
              className="min-h-0 flex-1 overflow-hidden"
              style={{
                WebkitMaskImage:
                  "linear-gradient(to bottom, transparent 0px, rgba(0, 0, 0, 0.14) 20px, rgba(0, 0, 0, 0.68) 48px, #000 72px)",
                maskImage:
                  "linear-gradient(to bottom, transparent 0px, rgba(0, 0, 0, 0.14) 20px, rgba(0, 0, 0, 0.68) 48px, #000 72px)",
              }}
            >
              <MessageScrollerProvider key={activeBranchId} autoScroll defaultScrollPosition="end">
                <MessageScroller className="size-full">
                  <MessageScrollerViewport
                    ref={chatViewportRef}
                    onScroll={handleChatViewportScroll}
                    className="px-2 pt-[80px] pb-6 sm:px-4 sm:pb-8"
                    aria-label="对话消息"
                  >
                  <MessageScrollerContent className="mx-auto w-full max-w-3xl">
                {messages.length === 0 && !activeRunId && (
                  <MessageScrollerItem messageId="empty-state">
                  <div className="py-[min(10dvh,5rem)] text-center">
                    <div className="mb-6 flex justify-center">
                      <FluidOrb size={92} color="#6366F1" />
                    </div>
                    <h1
                      data-testid="home-greeting"
                      className="text-2xl font-semibold tracking-tight text-neutral-900 dark:text-neutral-100 sm:text-3xl"
                    >
                      {session?.displayName
                        ? `${getTimeGreeting()}，${session.displayName}`
                        : getTimeGreeting()}
                    </h1>
                    <p className="mt-2 text-sm text-neutral-600 dark:text-neutral-400 sm:text-base">
                      今天要推进哪项任务？
                    </p>
                  </div>
                  </MessageScrollerItem>
                )}

                {(() => {
                  let lastUserNodeId: string | null = null;
                  for (let i = messages.length - 1; i >= 0; i--) {
                    if (messages[i].role === "user") {
                      lastUserNodeId = messages[i].node_id;
                      break;
                    }
                  }
                  return messages.map((msg) => (
                  <MessageScrollerItem
                    key={msg.node_id}
                    messageId={msg.node_id}
                    scrollAnchor={msg.role === "user" && msg.node_id === lastUserNodeId}
                  >
                  <div className="group/message">
                  <div className={msg.role === "user" ? "flex justify-end" : "space-y-3"}>
                    {msg.role === "system" && msg.references ? (
                      <div className="flex flex-wrap items-center gap-2 text-sm text-muted-foreground">
                        引用分支
                        {Object.entries(msg.references).map(([id, node]) => {
                          const branch = branches.find(b => b.branch_id === id);
                          return branch && session && (
                            <button key={id} className="rounded-full border px-3 py-1 hover:bg-muted [overflow-wrap:anywhere]"
                              onClick={() => void modal.open(ReferencedMessage, { session, branch, node })}>
                              {branch.is_default ? "主干" : branch.name}
                            </button>
                          );
                        })}
                      </div>
                    ) : msg.role === "user" ? (() => {
                      const media = messageAttachments(msg.attachments);
                      const { files: otherAtts, hasMedia, audio: audioAtts } = media;
                      const hasText = msg.content.trim().length > 0;
                      const workflowIntent = parseWorkflowPromptIntent(msg.content);
                      const isPureMedia = hasMedia && otherAtts.length === 0 && !hasText;
                      if (isPureMedia) {
                        return (
                          <div
                            className="flex max-w-[80%] flex-col items-end gap-1.5"
                            data-voice-bubble={audioAtts.length > 0 ? "true" : undefined}
                            data-media-bubble="true"
                          >
                            <MessageMedia session={session!} media={media} />
                          </div>
                        );
                      }
                      const renderedOtherAtts = otherAtts.length > 0 && (
                        <div className="flex flex-wrap gap-1.5">
                          {otherAtts.map((a) => (
                            <Attachment key={a.file_id} size="xs" className="max-w-[min(220px,100%)]">
                              <AttachmentMedia>
                                <FileText />
                              </AttachmentMedia>
                              <AttachmentContent>
                                <AttachmentTitle>{a.filename}</AttachmentTitle>
                                <AttachmentDescription>
                                  {a.content_type.split("/").pop()?.toUpperCase()} ·{" "}
                                  {Math.max(1, Math.round(a.size_bytes / 1024))} KB
                                </AttachmentDescription>
                              </AttachmentContent>
                            </Attachment>
                          ))}
                        </div>
                      );
                      return (
                        <div className="flex max-w-[80%] flex-col items-end gap-1.5">
                          {hasMedia && (
                            <div className="flex flex-col items-end gap-1.5">
                              <MessageMedia session={session!} media={media} />
                            </div>
                          )}
                          {workflowIntent ? (
                            <WorkflowPromptBlock body={workflowIntent.body}>
                              {renderedOtherAtts}
                            </WorkflowPromptBlock>
                          ) : (
                            (hasText || otherAtts.length > 0) && (
                              <div className="space-y-2 rounded-2xl bg-white px-4 py-3 text-sm leading-relaxed text-neutral-900 shadow-sm dark:bg-neutral-800 dark:text-neutral-100">
                                {renderedOtherAtts}
                                {hasText && (
                                  <div className="whitespace-pre-wrap [overflow-wrap:anywhere]">{msg.content}</div>
                                )}
                              </div>
                            )
                          )}
                        </div>
                      );
                    })() : (
                      <div className="space-y-3">
                        {msg.run_id && session && (
                          <RunTrace
                            session={session}
                            runId={msg.run_id}
                            durationMs={msg.duration_ms}
                            onSelectSource={(citation, siblings) => {
                              setWorkflowDrawer(null);
                              setProjectDrawerId(null);
                              setInspectedArtifact(null);
                              setInspectedCitation(citation, siblings);
                            }}
                          />
                        )}
                        <AssistantMessageContent
                          session={session}
                          runId={msg.run_id}
                          content={msg.content}
                          onSelectCitation={(citation, siblings) => {
                            setWorkflowDrawer(null);
                            setProjectDrawerId(null);
                            setInspectedCitation(citation, siblings);
                          }}
                        />
                        {/* Layer 1 Conversation Workflow Cards when assistant created/edited a workflow */}
                        {session &&
                          extractWorkflowIds(msg.content).map((wfId) => (
                            <WorkflowCard
                              key={wfId}
                              session={session}
                              workflowId={wfId}
                              onOpenCanvas={(id, runId) => openWorkflowCanvas(id, runId)}
                              onWorkflowChanged={() => void refetchWorkflows()}
                            />
                          ))}
                        {/* Artifact cards generated by this run */}
                        {artifacts
                          .filter((art) => art.run_id === msg.run_id)
                          .map((art: ArtifactItem) => (
                            <button
                              key={art.artifact_id}
                              type="button"
                              onClick={() => {
                                setWorkflowDrawer(null);
                                setProjectDrawerId(null);
                                setInspectedCitation(null);
                                setInspectedArtifact(art);
                              }}
                              className="flex max-w-full items-center gap-3 [overflow-wrap:anywhere] rounded-xl border border-neutral-200 bg-neutral-50 px-3.5 py-2.5 text-left transition-colors hover:bg-neutral-100 dark:border-neutral-800 dark:bg-neutral-900 dark:hover:bg-neutral-800"
                            >
                              <FileText className="size-4 text-indigo-600" />
                              <div>
                                <div className="text-sm font-medium text-neutral-900 dark:text-neutral-100">
                                  {art.filename}
                                </div>
                                <div className="text-xs text-neutral-500">点击预览与下载 · v{art.latest_version}</div>
                              </div>
                            </button>
                          ))}
                      </div>
                    )}
                  </div>
                  {msg.role !== "system" && (() => {
                    const ts = formatMessageTimestamp(msg.created_at);
                    return (
                      <MessageActionBar
                        msg={msg}
                        timestamp={ts}
                        onFork={(nodeId) => void fork(nodeId)}
                        onInspectExecution={
                          session
                            ? (target) => {
                                if (!target.run_id) return;
                                void modal.open(ExecutionDetailModal, {
                                  session,
                                  runId: target.run_id,
                                  durationMs: target.duration_ms,
                                });
                              }
                            : undefined
                        }
                        onShowInfo={(target) => {
                          void modal.open(MessageInfoModal, {
                            msg: target,
                            fullTimestamp: ts.full,
                          });
                        }}
                      />
                    );
                  })()}
                  </div>
                  </MessageScrollerItem>
                  ));
                })()}

                {/* Active Run: Level 1 Single-Line AiStatus + Level 0 Streaming Response */}
                {activeRunId && !messages.some((m) => m.role === "assistant" && m.run_id === activeRunId) && (
                  <MessageScrollerItem messageId={`active-run-${activeRunId}`}>
                  <div className="space-y-3" data-testid="active-run-surface">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      {isRunning ? (
                        liveTrace.length === 0 ? (
                          <AiStatus
                            state={mapPhaseToAiStatus(activityPhase, activeRunStatus)}
                            label="执行中···"
                            className="h-6 gap-1.5 text-xs"
                          />
                        ) : (
                          <div className="min-w-0 flex-1">
                            {session && !pendingInteraction && (
                              <RunTrace
                                session={session}
                                runId={activeRunId}
                                liveItems={liveTrace}
                                active={isRunning}
                                onSelectSource={(citation, siblings) => {
                                  setWorkflowDrawer(null);
                                  setProjectDrawerId(null);
                                  setInspectedArtifact(null);
                                  setInspectedCitation(citation, siblings);
                                }}
                              />
                            )}
                          </div>
                        )
                      ) : !pendingInteraction && activeRunStatus !== "FAILED" && (
                        <span role="status" className="text-sm text-muted-foreground">
                          {activeRunStatus === "PAUSED" ? "任务已暂停"
                            : activeRunStatus === "CANCELLED" ? "任务已取消"
                            : activeRunStatus === "CANCELLING" ? "正在取消任务" : activitySummary}
                        </span>
                      )}
                      {isRunning && session && (
                        <div className="flex items-center gap-1.5">
                          <button
                            type="button"
                            onClick={() => void sendRunCommand(session, activeRunId, "pause")}
                            className="inline-flex items-center gap-1 rounded-lg border border-neutral-200 px-2.5 py-1 text-xs text-neutral-600 hover:bg-neutral-100 dark:border-neutral-800 dark:text-neutral-300"
                          >
                            <Pause className="size-3" /> 暂停
                          </button>
                        </div>
                      )}
                      {activeRunStatus === "PAUSED" && session && (
                        <button
                          type="button"
                          onClick={() => {
                            void sendRunCommand(session, activeRunId, "continue").then(() => {
                              if (activeBranchId && activeConversationId) {
                                subscribeToRun(activeRunId, activeBranchId, activeConversationId);
                              }
                            });
                          }}
                          className="inline-flex items-center gap-1 rounded-lg bg-neutral-900 px-2.5 py-1 text-xs font-medium text-white dark:bg-neutral-100 dark:text-neutral-900"
                        >
                          <Play className="size-3" /> 继续
                        </button>
                      )}
                    </div>

                    {!isRunning && session && !pendingInteraction && (
                      <RunTrace
                        session={session}
                        runId={activeRunId}
                        liveItems={liveTrace}
                        active={false}
                        onSelectSource={(citation, siblings) => {
                          setWorkflowDrawer(null);
                          setProjectDrawerId(null);
                          setInspectedArtifact(null);
                          setInspectedCitation(citation, siblings);
                        }}
                      />
                    )}

                    {activeRunStatus === "WAITING_INPUT" && (
                      <InteractionHost
                        key={activeRunId}
                        interaction={pendingInteraction}
                        busy={interactionBusy}
                        error={interactionError}
                        onHumanInput={(values, secrets) => void handleHumanInputSubmit(values, secrets)}
                      />
                    )}

                    {streamingText && <StreamingResponse text={streamingText} status="streaming" actions={false} />}
                  </div>
                  </MessageScrollerItem>
                )}
                {interactionReceipt && (
                  <MessageScrollerItem messageId={`interaction-receipt-${activeRunId ?? "last"}`}>
                    <InteractionReceipt text={interactionReceipt} />
                  </MessageScrollerItem>
                )}

                {/* Red Error Bubble with Retry Button when a message failed to send or latest run failed */}
                {(() => {
                  const failedAttentionForConv = activeConversationId
                    ? attentionItems.find(
                        (item) => item.kind === "run_failed" && item.conversation_id === activeConversationId,
                      ) ?? null
                    : null;
                  const showFailedBubble =
                    !isRunning &&
                    !pendingInteraction &&
                    (Boolean(sendError) ||
                      activeRunStatus === "FAILED" ||
                      Boolean(failedAttentionForConv));
                  if (!showFailedBubble) return null;

                  const lastUserMsg = [...messages].reverse().find((m) => m.role === "user");
                  const retryPrompt =
                    (lastFailedPrompt?.convId === activeConversationId ? lastFailedPrompt.text : null) ||
                    lastUserMsg?.content?.trim() ||
                    "";

                  const retryIdemKey =
                    lastFailedPrompt?.convId === activeConversationId ? lastFailedPrompt.idempotencyKey : undefined;

                  const handleRetryFailed = async () => {
                    if (!retryPrompt || sending) return;
                    const idem = retryIdemKey ?? `send-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
                    setSending(true);
                    setSendError(null);
                    setLastFailedPrompt(null);
                    if (failedAttentionForConv) {
                      void handleDismissAttention(failedAttentionForConv.item_id);
                    }
                    try {
                      await handleSend(retryPrompt, undefined, idem);
                    } catch {
                      setLastFailedPrompt({ text: retryPrompt, convId: activeConversationId, idempotencyKey: idem });
                      setSendError("消息未发出，请检查网络或服务后重试");
                    } finally {
                      setSending(false);
                    }
                  };

                  return (
                    <MessageScrollerItem messageId="chat-failed-bubble">
                      <div className="flex justify-end">
                        <div
                          role="alert"
                          data-testid="chat-failed-bubble"
                          className="inline-flex max-w-[85%] flex-wrap items-center gap-2.5 rounded-[20px] border border-rose-500/30 bg-rose-500/12 px-4 py-2.5 text-sm text-rose-700 shadow-2xs dark:border-rose-400/30 dark:bg-rose-500/18 dark:text-rose-200"
                        >
                          <AlertCircle className="size-4 shrink-0 text-rose-500 dark:text-rose-400" />
                          <span>{sendError || "消息发送失败，未能完成响应"}</span>
                          {retryPrompt && (
                            <button
                              type="button"
                              disabled={sending}
                              onClick={() => void handleRetryFailed()}
                              className="inline-flex cursor-pointer items-center gap-1 rounded-full bg-rose-500 px-2.5 py-1 text-xs font-medium text-white transition-opacity hover:opacity-90 disabled:opacity-50"
                            >
                              <RotateCcw className="size-3" />
                              <span>重试</span>
                            </button>
                          )}
                        </div>
                      </div>
                    </MessageScrollerItem>
                  );
                })()}
                  </MessageScrollerContent>
                </MessageScrollerViewport>
              </MessageScroller>
            </MessageScrollerProvider>
            </div>

            {/* Bottom Composer: ChatGPT-Style Attachment Tray + Rare UI PromptBox (unified 1000px width) */}
            <div className="px-3 pb-[max(env(safe-area-inset-bottom),0.75rem)] pt-1 sm:px-6" onPaste={handlePaste}>
              <div className="relative mx-auto w-full max-w-[1000px]">
                <ScrollToBottomButton
                  visible={chatAwayFromBottom}
                  onClick={() => scrollChatToBottom("smooth")}
                />
                <AttachmentTray
                  attachments={attachments}
                  onRemove={removeAttachment}
                  onRetry={(att: ComposerAttachment) => {
                    if (att.rawFile) void uploadSingleFile(att.rawFile, att.localId);
                  }}
                />
                {!session && connectionFailed && (
                  <p role="alert" className="mb-2 text-center text-sm text-muted-foreground">
                    无法连接工作空间。<button className="underline" onClick={() => location.reload()}>重试</button>
                  </p>
                )}
                {archived && <p className="mb-2 text-center text-sm text-muted-foreground">分支已归档</p>}
                {(selectedSpace ||
                  globalMemoryEnabled !== savedDefaults.defaultGlobalMemory) && (
                  <div className="mb-2 flex flex-wrap items-center gap-1.5" data-testid="composer-deviation-pills">
                    {selectedSpace && (
                      <div className="flex w-fit max-w-full items-center rounded-full border border-border bg-background/80 px-3 text-xs">
                        <button type="button" className="truncate py-1.5" onClick={() => void pickKnowledge()}>
                          知识来源 · {selectedSpace.name}
                        </button>
                        <button
                          type="button"
                          aria-label="清除知识来源限定"
                          className="ml-1.5 p-1 text-muted-foreground hover:text-foreground"
                          onClick={() => setKnowledge(null)}
                        >
                          ×
                        </button>
                      </div>
                    )}
                    {globalMemoryEnabled !== savedDefaults.defaultGlobalMemory && (
                      <div className="flex w-fit items-center rounded-full border border-border bg-background/80 px-3 py-1.5 text-xs">
                        <span>{globalMemoryEnabled ? "本次开启记忆" : "本次不启用记忆"}</span>
                        <button
                          type="button"
                          aria-label="恢复默认记忆设置"
                          disabled={updatingMemoryPolicy}
                          className="ml-1.5 text-muted-foreground hover:text-foreground"
                          onClick={() => void handleToggleGlobalMemory(savedDefaults.defaultGlobalMemory)}
                        >
                          ×
                        </button>
                      </div>
                    )}
                  </div>
                )}
                <PromptBox
                  disabled={archived || !session || sending || !!pendingInteraction || activeRunStatus === "PAUSED" || attachments.some(a => a.status !== "ready")}
                  allowEmpty={attachments.some((a) => a.status === "ready")}
                  className="mx-auto"
                  value={promptInput}
                  onValueChange={(nextVal) => {
                    chatDraftsRef.current.set(prevDraftScopeRef.current, nextVal);
                    setPromptInput(nextVal);
                  }}
                  modeBadge={
                    workflowComposeMode ? (
                      <WorkflowComposeBanner onExit={() => setWorkflowComposeMode(false)} />
                    ) : undefined
                  }
                  onSubmit={async (prompt, effort) => {
                    const finalPrompt =
                      workflowComposeMode && !parseWorkflowPromptIntent(prompt)
                        ? `${WORKFLOW_INTENT_PREFIX}${prompt}`
                        : prompt;
                    const idem = `send-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
                    setSending(true);
                    setSendError(null);
                    setLastFailedPrompt(null);
                    try {
                      await handleSend(finalPrompt, effort, idem);
                      if (workflowComposeMode) setWorkflowComposeMode(false);
                    } catch {
                      setLastFailedPrompt({ text: finalPrompt, convId: activeConversationId, idempotencyKey: idem });
                      setSendError("消息未发出，请检查网络或服务后重试");
                    } finally {
                      setSending(false);
                    }
                  }}
                  status={isRunning ? "streaming" : "idle"}
                  onStop={() => {
                    if (session && activeRunId) void sendRunCommand(session, activeRunId, "cancel");
                  }}
                  placeholder={workflowComposeMode ? "描述触发条件、执行步骤和预期产出…" : "输入任务或添加文件"}
                  hint="长按选择思考深度"
                  actions={
                    <div className="flex w-full min-w-0 items-center gap-1">
                      <ModelPicker models={pickerModels} value={selectedModelId} onChange={setSelectedModelId} />
                    </div>
                  }
                  voiceAction={
                    <VoiceRecorderButton
                      disabled={!session}
                      onRecorded={(file) => void uploadSingleFile(file)}
                    />
                  }
                  plusAction={
                    <AttachmentMenuButton
                      onSelectLocalFiles={handleFilesSelected}
                      onOpenLibrary={() => void handleOpenLibraryPicker()}
                      onOpenKnowledge={() => void pickKnowledge()}
                      globalMemoryEnabled={globalMemoryEnabled}
                      onToggleGlobalMemory={(next) => void handleToggleGlobalMemory(next)}
                      disabled={!session}
                    />
                  }
                />
              </div>
            </div>
          </>
        )}
        </div>
      </main>

      {/* Optional Right Inspector — mutually exclusive: at most ONE right drawer open at a time */}
      {session && inspectedArtifact && !inspectedCitation && !drawerProject && !workflowDrawer && !groupDrawerOpen && (
        <ArtifactInspector
          session={session}
          artifact={inspectedArtifact}
          onClose={() => setInspectedArtifact(null)}
        />
      )}
      {session && inspectedCitation && !drawerProject && !workflowDrawer && !groupDrawerOpen && (
        <CitationPreviewDrawer
          session={session}
          citation={inspectedCitation.active}
          siblings={inspectedCitation.siblings}
          jumpNonce={inspectedCitation.nonce}
          onSelectSibling={(next) => setInspectedCitation(next, inspectedCitation.siblings)}
          onClose={() => setInspectedCitation(null)}
        />
      )}
      {session && drawerProject && !workflowDrawer && !groupDrawerOpen && (
        <ProjectDrawer
          session={session}
          project={drawerProject}
          onClose={() => setProjectDrawerId(null)}
          onProjectUpdated={() => void refetchProjects()}
          onProjectArchived={(pid) => {
            if (activeProjectId === pid) setActiveProjectId(null);
            void refetchProjects();
          }}
          onOpenProjectSettings={(pid) => {
            setProjectDrawerId(null);
            openScopeManagement({ scopeType: "project", projectId: pid, initialTab: "overview" });
          }}
        />
      )}
      {session && workflowDrawer && !groupDrawerOpen && (
        <WorkflowCanvasDrawer
          key={workflowDrawer.workflowId}
          session={session}
          workflowId={workflowDrawer.workflowId}
          initialRunId={workflowDrawer.runId ?? null}
          onClose={() => setWorkflowDrawer(null)}
          onWorkflowChanged={() => void refetchWorkflows()}
        />
      )}
      {session && groupDrawerOpen && route.kind === "group" && (
        <GroupDrawer
          session={session}
          groupId={route.groupId}
          onClose={() => setGroupDrawerOpen(false)}
          onGroupArchived={() => {
            setGroupDrawerOpen(false);
            void refetchGroups();
            void queryClient.invalidateQueries({ queryKey: ["groups-list-all", session.tenantId, session.principalId] });
            navigateTo({ kind: "groups" });
          }}
        />
      )}

      <CommandPalette
        open={commandOpen}
        onOpenChange={setCommandOpen}
        conversations={conversations}
        files={libraryFiles}
        loading={conversationsLoading}
        error={conversationsError ? "无法加载对话" : null}
        onNewChat={startNewConversation}
        onNewProject={() => void handleCreateProject()}
        onNewGroup={isOrgSpace || groups.length > 0 ? () => void handleCreateGroup() : undefined}
        onSaveConversationWorkflow={
          activeConversationId
            ? () => {
                navigateTo({
                  kind: "chat",
                  conversationId: activeConversationId,
                  branchId: activeBranchId,
                });
                setPromptInput("请把当前对话中成功完成的任务提炼并保存为一个可复用的工作流草稿。");
              }
            : undefined
        }
        onCreateWorkflowPrompt={() => {
          navigateTo({ kind: "workflows" });
        }}
        onOpenLibrary={() => navigateTo({ kind: "library" })}
        onOpenSettings={() => openSettings()}
        onToggleTheme={() => setTheme(theme === "dark" ? "light" : "dark")}
        onAbout={() => void modal.open(AboutModal, {})}
        onSelectConversation={(conversation: ConversationItem) =>
          navigateTo({
            kind: "chat",
            conversationId: conversation.conversation_id,
            branchId: conversation.default_branch_id,
          })
        }
        onSelectFile={(file) =>
          addAttachment({
            localId: `lib_${file.file_id}`,
            fileId: file.file_id,
            filename: file.filename,
            contentType: file.content_type,
            sizeBytes: file.size_bytes,
            status: "ready",
          })
        }
      />
    </div>
  );
}
