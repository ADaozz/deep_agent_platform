"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowLeft,
  Bot,
  Brain,
  ChevronDown,
  ChevronRight,
  Columns2,
  FileText,
  Folder,
  FolderOpen,
  Loader2,
  Menu,
  MessageSquare,
  MessageSquarePlus,
  MoreHorizontal,
  PanelLeftClose,
  PanelLeftOpen,
  Pin,
  Play,
  Plug,
  Plus,
  Search,
  SlidersHorizontal,
  Sparkles,
  Square,
  Trash2,
  Users,
  Workflow,
} from "lucide-react";
import dynamic from "next/dynamic";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { AssistantMessageContent } from "@/components/chat/AssistantMessageContent";
import { KnowledgePicker } from "@/features/knowledge/ChatKnowledge";
import { FilePreviewModal } from "@/features/knowledge/FilePreviewModal";
import type { KnowledgeSpace } from "@/lib/api";
import { AttentionCenter } from "@/features/attention/AttentionCenter";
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
import {
  ChatAttachmentDeck,
  artifactToDeckItem,
  messageAttachmentToDeckItem,
  messageAttachmentToLibraryFile,
} from "@/components/chat/ChatAttachmentDeck";
import { type CitationRef, openExternalWebCitation } from "@/components/citation/types";
import { ChatSelectionToolbar, QuoteCommentModal, type SelectionQuoteContext } from "@/components/chat/ChatSelectionActions";
import { CommandPalette } from "@/components/chat/CommandPalette";
import { ManagedComposerVeil } from "@/components/chat/ManagedTakeoverOverlay";
import { ExecutionDetailModal, MessageActionBar, MessageInfoModal } from "@/components/chat/MessageActionBar";
import { InlineFailureStatus, sanitizeFailureDetail } from "@/components/chat/InlineFailureStatus";
import { RunTrace } from "@/components/chat/RunTrace";
import { SidebarConversationItem } from "@/components/chat/SidebarConversationItem";
import { SidebarUserMenu } from "@/components/chat/SidebarUserMenu";
import { SplitChatPane } from "@/components/chat/SplitChatPane";
import {
  WorkspacePaneHeader,
  WorkspaceSplitPickerButton,
} from "@/components/chat/WorkspacePaneChrome";
import {
  PRIMARY_PANE_ID,
  computeMaxVisiblePanes,
  openSplitPane,
  paneTargetIdentity,
  selectVisiblePanes,
  type WorkspacePane,
  type WorkspacePaneTarget,
} from "@/components/chat/multiPane";
import { messageAttachments, MessageMedia } from "@/components/chat/MediaAttachment";
import { VoiceRecorderButton } from "@/components/chat/VoiceRecorderButton";
import { InteractionHost, InteractionReceipt } from "@/components/interaction/InteractionHost";
import { useDialogState, useModalHost } from "@/components/modal/ModalHost";
import { AboutModal, LibraryPickerModal } from "@/components/modal/Modals";
import { AddFileToConversationModal, AddFileToGroupModal } from "@/features/knowledge/AddFileTargetModals";
import { AiStatus, type AiStatusState } from "@/components/ui/ai-status";
import { Dialog, DialogContent, DialogTitle, DialogTrigger } from "@/components/ui/dialog";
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
  AUTH_EXPIRED_EVENT,
  type ArtifactItem,
  type AttentionItem,
  type ConversationItem,
  type HumanInputPrompt,
  type LibraryFile,
  type MessageAttachment,
  type MessageItem,
  type PresentationEventEnvelope,
  type ProjectItem,
  type TenantSpace,
  type TokenUsage,
  TENANT_ACCESS_REVOKED_EVENT,
  applyPresentationEventToTrace,
  clearStoredActiveSpaceId,
  clearStoredAuthToken,
  createConversation,
  createProject,
  createTenantSpace,
  deleteConversation,
  deleteLibraryFile,
  dismissAttention,
  fetchArtifacts,
  fetchAttention,
  fetchBranchRuns,
  fetchConversation,
  fetchConversations,
  fetchLibraryFiles,
  fetchMessages,
  fetchModels,
  fetchMySpaces,
  fetchProjects,
  groupsApi,
  logoutSession,
  redelegateConversation,
  refreshSessionFromCookie,
  restoreSessionFromToken,
  retryRun,
  sendRunCommand,
  setStoredActiveSpaceId,
  startRun,
  streamRunPresentationEvents,
  submitHumanInput,
  takeoverConversation,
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
  resolveWorkflowInitialOverlay,
  resolveWorkflowWorkspaceTab,
  saveNavPreferences,
  workspaceRouteToUrl,
} from "@/lib/navigation";
import { getTimeGreeting } from "@/lib/profile";
import { DEFAULT_USER_SETTINGS, loadUserSettings, type UserSettings } from "@/lib/settings";
import { emptyRun, type ComposerAttachment, useWorkspaceStore } from "@/lib/store";
import { useTheme } from "@/lib/theme";
import { cn } from "@/lib/utils";

const WorkflowCanvasDrawer = dynamic(() => import("@/features/workflows/WorkflowCanvasDrawer").then(m => m.WorkflowCanvasDrawer));
const WorkflowDetailView = dynamic(() => import("@/features/workflows/WorkflowDetailView").then(m => m.WorkflowDetailView));
const GroupChatView = dynamic(() => import("@/features/groups/GroupChatView").then(m => m.GroupChatView));
const GroupInviteJoinView = dynamic(() => import("@/features/groups/GroupInviteJoinView").then(m => m.GroupInviteJoinView));
const ArtifactInspector = dynamic(() => import("@/components/chat/ArtifactInspector").then(m => m.ArtifactInspector));
const CitationPreviewDrawer = dynamic(() => import("@/components/citation/CitationPreviewDrawer").then(m => m.CitationPreviewDrawer));
const GroupDrawer = dynamic(() => import("@/features/groups/GroupDrawer").then(m => m.GroupDrawer));
const LibraryHomeView = dynamic(() => import("@/features/knowledge/LibraryHomeView").then(m => m.LibraryHomeView));
const ProjectDrawer = dynamic(() => import("@/features/projects/ProjectDrawer").then(m => m.ProjectDrawer));
const ProjectsHomeView = dynamic(() => import("@/features/projects/ProjectsHomeView").then(m => m.ProjectsHomeView));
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

interface FailedUserSend {
  scopeKey: string;
  conversationId: string | null;
  branchId: string | null;
  text: string;
  attachmentIds: string[];
  attachments: MessageAttachment[];
  effort?: PromptEffort;
  idempotencyKey: string;
  createdAt: string;
  errorDetail: string | null;
  retrying: boolean;
}

function extractClientErrorDetail(err: unknown, fallback: string): string {
  if (err instanceof Error && err.message.trim()) {
    return sanitizeFailureDetail(err.message) ?? fallback;
  }
  return fallback;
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
  const lastSendScopeRef = useRef<{ conversationId: string | null; branchId: string | null }>({
    conversationId: null,
    branchId: null,
  });
  const sendInFlightRef = useRef(false);
  const retryRunLockRef = useRef(false);
  const [noticeError, setNoticeError] = useState<string | null>(null);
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
  const [deleteFailed, setDeleteFailed] = useState(false);
  const [navOpen, setNavOpen] = useDialogState();
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  useEffect(() => {
    try {
      if (window.localStorage.getItem("dap_sidebar_collapsed_v1") === "1") {
        setSidebarCollapsed(true);
      }
    } catch {
      // Ignore storage access errors.
    }
  }, []);
  const toggleSidebarCollapsed = useCallback(() => {
    setSidebarCollapsed((prev) => {
      const next = !prev;
      try {
        window.localStorage.setItem("dap_sidebar_collapsed_v1", next ? "1" : "0");
      } catch {
        // Ignore storage errors.
      }
      return next;
    });
  }, []);
  const [workflowFocus, setWorkflowFocus] = useState(false);
  const [compact, setCompact] = useState(false);
  const workspaceCardRef = useRef<HTMLDivElement>(null);
  const [workspaceCardWidth, setWorkspaceCardWidth] = useState(0);
  const [extraPanes, setExtraPanes] = useState<WorkspacePane[]>([]);
  const [focusedPaneId, setFocusedPaneId] = useState<string>(PRIMARY_PANE_ID);
  const [flashingPane, setFlashingPane] = useState<{ paneId: string; seq: number } | null>(null);
  const flashTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const triggerPaneFlash = useCallback((paneId: string) => {
    if (flashTimerRef.current) clearTimeout(flashTimerRef.current);
    setFlashingPane((prev) => ({ paneId, seq: (prev?.seq ?? 0) + 1 }));
    flashTimerRef.current = setTimeout(() => {
      setFlashingPane(null);
      flashTimerRef.current = null;
    }, 860);
  }, []);
  useEffect(
    () => () => {
      if (flashTimerRef.current) clearTimeout(flashTimerRef.current);
    },
    [],
  );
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
    clearSession,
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
  useEffect(() => {
    const el = workspaceCardRef.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const update = () => setWorkspaceCardWidth(Math.round(el.getBoundingClientRect().width));
    update();
    const ro = new ResizeObserver(update);
    ro.observe(el);
    return () => ro.disconnect();
  }, [session?.tenantId, session?.principalId]);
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
  const [previewChatFile, setPreviewChatFile] = useState<LibraryFile | null>(null);
  const [previewChatArtifact, setPreviewChatArtifact] = useState<ArtifactItem | null>(null);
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
      setExtraPanes((prev) =>
        prev.filter((p) => !(p.target.kind === "chat" && p.target.conversationId === conversationId)),
      );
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
      setExtraPanes((prev) =>
        prev.filter((p) => !(p.target.kind === "chat" && p.target.conversationId === conversationId)),
      );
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
    setGroupDrawerGroupId(null);
    setFocusedPaneId(PRIMARY_PANE_ID);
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
  const [failedUserSend, setFailedUserSend] = useState<FailedUserSend | null>(null);

  const [groupDrawerGroupId, setGroupDrawerGroupId] = useState<string | null>(null);
  const [pendingGroupAttachment, setPendingGroupAttachment] = useState<{
    groupId: string;
    file: LibraryFile;
  } | null>(null);
  const [navMoreOpen, setNavMoreOpen] = useState(false);

  // Unified persisted L3 Needs-Attention queue (cross-conversation, branch & connector auth).
  const { data: attentionItems = [], refetch: refetchAttention } = useQuery({
    queryKey: ["attention", session?.tenantId, session?.principalId],
    queryFn: () => fetchAttention(session!),
    enabled: !!session,
    refetchInterval: 30000,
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
            if (session) clearStoredActiveSpaceId(session.principalId);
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
      setGroupDrawerGroupId(null);
      setProjectDrawerId(projectId);
    },
    [setInspectedArtifact, setInspectedCitation],
  );

  const openWorkflowCanvas = useCallback(
    (workflowId: string, runId?: string | null) => {
      setInspectedArtifact(null);
      setInspectedCitation(null);
      setProjectDrawerId(null);
      setGroupDrawerGroupId(null);
      setWorkflowDrawer({ workflowId, runId: runId ?? null });
    },
    [setInspectedArtifact, setInspectedCitation],
  );

  const openGroupDrawer = useCallback(
    (targetGroupId: string) => {
      setInspectedArtifact(null);
      setInspectedCitation(null);
      setProjectDrawerId(null);
      setWorkflowDrawer(null);
      setGroupDrawerGroupId(targetGroupId);
    },
    [setInspectedArtifact, setInspectedCitation],
  );

  const handleCreateGroup = useCallback(
    async (context?: { scope?: "personal" | "project" | "organization"; projectId?: string | null }) => {
      if (!session) return null;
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
      if (!result) return null;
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
        openGroupDrawer(created.group_id);
      } else {
        setGroupDrawerGroupId(null);
      }
      return created;
    },
    [activeProjectId, isOrgSpace, modal, navigateTo, openGroupDrawer, projects, queryClient, refetchGroups, session],
  );

  const handleCreateProject = useCallback(async () => {
    if (!session) return;
    setNavOpen(false);
    const name = await modal.open(CreateProjectModal, {});
    if (!name) return;
    const created = await createProject(session, name);
    await Promise.all([
      refetchProjects(),
      queryClient.invalidateQueries({ queryKey: ["projects-list-all"] }),
    ]);
    setActiveProjectId(created.project_id);
    if (route.kind !== "projects") {
      navigateTo({ kind: "chat-new" });
    }
  }, [modal, navigateTo, queryClient, refetchProjects, route.kind, session]);

  const resetTransientTenantState = useCallback(() => {
    for (const { ctrl } of streams.current.values()) {
      ctrl.abort();
    }
    streams.current.clear();
    setInspectedArtifact(null);
    setInspectedCitation(null);
    setProjectDrawerId(null);
    setWorkflowDrawer(null);
    setGroupDrawerGroupId(null);
    setExtraPanes([]);
    setFocusedPaneId(PRIMARY_PANE_ID);
    setPendingGroupAttachment(null);
    setPendingWorkflowPrompt(null);
    setFailedUserSend(null);
    setNoticeError(null);
    clearAttachments();
    setKnowledge(null);
    queryClient.clear();
    lastSequencesRef.current = {};
    chatDraftsRef.current.clear();
  }, [clearAttachments, queryClient, setInspectedArtifact, setInspectedCitation]);

  const handleLogout = useCallback(() => {
    const token = session?.token ?? null;
    setNavOpen(false);
    modal.closeAll();
    resetTransientTenantState();
    setActiveProjectId(null);
    setExpandedProjectIds({});
    clearSession();
    void logoutSession(token);
    router.replace("/login");
  }, [clearSession, modal, resetTransientTenantState, router, session?.token]);

  const handleSwitchSpace = useCallback(
    (targetSpace: TenantSpace) => {
      if (!session || targetSpace.tenant_id === session.tenantId) return;
      try {
        window.localStorage.setItem(
          `dap.spacePos.${session.principalId}.${session.tenantId}`,
          JSON.stringify({
            routeUrl: workspaceRouteToUrl(route),
            projectId: activeProjectId,
          }),
        );
        setStoredActiveSpaceId(session.principalId, targetSpace.tenant_id);
      } catch {
        // Ignore storage quota errors.
      }
      resetTransientTenantState();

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

      let restored = false;
      try {
        const raw = window.localStorage.getItem(
          `dap.spacePos.${session.principalId}.${targetSpace.tenant_id}`,
        );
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
      navigateTo,
      resetTransientTenantState,
      route,
      router,
      session,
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

  const handleSelectCitation = useCallback(
    (citation: CitationRef, siblings: CitationRef[]) => {
      if (openExternalWebCitation(citation)) return;
      const previewSiblings = siblings.filter((s) => s.kind !== "web");
      setGroupDrawerGroupId(null);
      setWorkflowDrawer(null);
      setProjectDrawerId(null);
      setInspectedArtifact(null);
      setInspectedCitation(citation, previewSiblings.length ? previewSiblings : [citation]);
    },
    [setInspectedArtifact, setInspectedCitation],
  );

  const handleSelectAttention = useCallback(
    (item: AttentionItem) => {
      setNavOpen(false);
      if (item.kind === "connector_auth" || item.type === "connector_auth") {
        openSettings({ initialTab: "extensions", initialExtensionsTab: "connectors" });
        return;
      }
      if (item.workflow_id) {
        navigateTo({
          kind: "workflow",
          workflowId: item.workflow_id,
          runId: item.workflow_run_id ?? null,
          nodeId: item.node_id ?? null,
        });
        return;
      }
      const targetConvId = item.session_id || item.conversation_id;
      if (targetConvId) {
        navigateTo({
          kind: "chat",
          conversationId: targetConvId,
          branchId: item.branch_id ?? null,
        });
        return;
      }
      if (item.group_id) {
        navigateTo({ kind: "group", groupId: item.group_id });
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
    if (route.kind !== "group" && !extraPanes.some((p) => p.target.kind === "group" && p.target.groupId === groupDrawerGroupId)) {
      setGroupDrawerGroupId(null);
    }
    if (route.kind !== "chat" && route.kind !== "chat-new" && route.kind !== "group") {
      setWorkflowDrawer(null);
    }

    if (route.kind === "library") {
      setActiveView("library");
      return;
    }
    if (route.kind === "projects") {
      setActiveView("projects");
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
      if (activeView !== "workflow") setActiveView("workflow");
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

  // If user directly visits /chat/:conversationId without ?branch=..., resolve default_branch_id cleanly;
  // also ensure /chat/:conversationId?branch=... stays synced after session hydration (e.g. full page reload).
  useEffect(() => {
    if (!session || route.kind !== "chat") return;
    if (route.branchId) {
      if (activeConversationId !== route.conversationId || activeBranchId !== route.branchId) {
        setActiveConversation(route.conversationId, route.branchId, true);
      }
      return;
    }
    let cancelled = false;
    fetchBranches(session, route.conversationId)
      .then((list) => {
        if (cancelled || !list.length) return;
        const def = list.find((b) => b.is_default) ?? list[0];
        setActiveConversation(route.conversationId, def.branch_id, true);
      })
      .catch(() => {
        if (!cancelled) setNoticeError("无法加载该对话，可能不存在或无权限访问。");
      });
    return () => {
      cancelled = true;
    };
  }, [activeBranchId, activeConversationId, route, session, setActiveConversation]);
  const {
    activeRunId,
    activeRunStatus,
    streamingText,
    activitySummary,
    activityPhase,
    pendingInteraction,
    errorMessage: activeRunErrorMessage,
    retrying: retryingActiveRun,
    liveTrace,
  } = (activeBranchId && runs[activeBranchId]) || emptyRun;
  const isRunning =
    activeRunStatus === "RECOVERING" ||
    activeRunStatus === "RUNNING" ||
    activeRunStatus === "PREPARING" ||
    activeRunStatus === "QUEUED";
  const promptBoxInputRef = useRef<HTMLTextAreaElement>(null);
  const setRunStatus = useCallback((activeRunStatus: string, pendingInteraction: PendingInteraction | null) => {
    if (activeRunId && activeBranchId) patchRun(activeBranchId, activeRunId, () => ({ activeRunStatus, pendingInteraction }));
  }, [patchRun, activeBranchId, activeRunId]);

  const { data: branches = [] } = useQuery({
    queryKey: ["branches", activeConversationId],
    queryFn: () => fetchBranches(session!, activeConversationId!),
    enabled: !!session && !!activeConversationId,
  });

  const {
    data: activeConversationDetail,
    refetch: refetchActiveConversation,
  } = useQuery<ConversationItem>({
    queryKey: ["conversation-detail", session?.tenantId, session?.principalId, activeConversationId],
    queryFn: () => fetchConversation(session!, activeConversationId!),
    enabled: !!session && !!activeConversationId && route.kind === "chat",
    refetchInterval: (query) => {
      const data = query.state.data;
      if (!data || data.manager_kind !== "group_agent") return false;
      if (isRunning) return false;
      return data.session_status === "running" || data.session_status === "waiting" ? 2500 : 6000;
    },
  });

  const isManagedSession = activeConversationDetail?.manager_kind === "group_agent";
  const isManagedByAgent = isManagedSession && activeConversationDetail?.control_owner === "agent";
  const isTakeoverActive =
    isManagedByAgent &&
    !pendingInteraction &&
    (isRunning ||
      activeConversationDetail?.session_status === "running" ||
      activeConversationDetail?.session_status === "paused" ||
      activeConversationDetail?.session_status === "waiting");
  const isManagedIdleLocked =
    isManagedByAgent &&
    !isTakeoverActive &&
    activeConversationDetail?.session_status === "idle";
  const [controlBusy, setControlBusy] = useState(false);
  const [controlError, setControlError] = useState<string | null>(null);

  useEffect(() => {
    setControlError(null);
  }, [activeConversationId, activeRunId]);

  useEffect(() => {
    const pid = activeConversationDetail?.project_id ?? null;
    if (!pid) return;
    setExpandedProjectIds((prev) => (prev[pid] ? prev : { ...prev, [pid]: true }));
  }, [activeConversationDetail?.project_id]);

  const handleTakeoverManagedSession = useCallback(async () => {
    if (!session || !activeConversationId || !activeConversationDetail || controlBusy) return;
    setControlBusy(true);
    setControlError(null);
    try {
      const updated = await takeoverConversation(session, activeConversationId, activeConversationDetail.control_version);
      const detailKey = ["conversation-detail", session.tenantId, session.principalId, activeConversationId];
      queryClient.setQueryData<ConversationItem>(detailKey, (prev) => (prev ? { ...prev, ...updated } : updated));
      void refetchActiveConversation();
      if (activeConversationDetail.manager_group_id) {
        void queryClient.invalidateQueries({
          queryKey: ["group-managed-sessions", session.tenantId, session.principalId, session.workspaceId, activeConversationDetail.manager_group_id],
        });
      }
      window.requestAnimationFrame(() => {
        promptBoxInputRef.current?.focus();
      });
    } catch (err) {
      setControlError(err instanceof Error ? err.message : "接手会话失败，请刷新后重试");
    } finally {
      setControlBusy(false);
    }
  }, [session, activeConversationId, activeConversationDetail, controlBusy, refetchActiveConversation, queryClient]);

  const handleRedelegateManagedSession = useCallback(async () => {
    if (!session || !activeConversationId || !activeConversationDetail || controlBusy) return;
    setControlBusy(true);
    setControlError(null);
    try {
      const updated = await redelegateConversation(session, activeConversationId, activeConversationDetail.control_version);
      const detailKey = ["conversation-detail", session.tenantId, session.principalId, activeConversationId];
      queryClient.setQueryData<ConversationItem>(detailKey, (prev) => (prev ? { ...prev, ...updated } : updated));
      void refetchActiveConversation();
      if (activeConversationDetail.manager_group_id) {
        void queryClient.invalidateQueries({
          queryKey: ["group-managed-sessions", session.tenantId, session.principalId, session.workspaceId, activeConversationDetail.manager_group_id],
        });
      }
    } catch (err) {
      setControlError(err instanceof Error ? err.message : "交回托管失败，请刷新后重试");
    } finally {
      setControlBusy(false);
    }
  }, [session, activeConversationId, activeConversationDetail, controlBusy, refetchActiveConversation, queryClient]);

  async function fork(node: string) {
    if (!session || !activeConversationId || !activeBranchId) return;
    try {
      const created = await forkBranch(session, activeBranchId, node, "");
      await queryClient.invalidateQueries({ queryKey: ["branches", activeConversationId] });
      if (useWorkspaceStore.getState().activeBranchId === activeBranchId) {
        navigateTo({ kind: "chat", conversationId: activeConversationId, branchId: created.branch_id });
      }
    } catch {
      setNoticeError("未能创建分支，请检查消息及文件权限。");
    }
  }

  const redirectToLogin = useCallback(() => {
    const current =
      typeof window !== "undefined"
        ? `${window.location.pathname}${window.location.search}`
        : "/chat/new";
    const next = current && current !== "/" && !current.startsWith("/login")
      ? `?next=${encodeURIComponent(current)}`
      : "";
    router.replace(`/login${next}`);
  }, [router]);

  useEffect(() => {
    if (session) return;
    let cancelled = false;
    refreshSessionFromCookie()
      .then((s) => {
        if (cancelled) return;
        setSession(s);
        setConnectionFailed(false);
      })
      .catch((err) => {
        if (cancelled) return;
        const status = (err as { status?: number } | null)?.status;
        if (status === 401 || status === 403) {
          clearStoredAuthToken();
          redirectToLogin();
        } else {
          setConnectionFailed(true);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [redirectToLogin, session, setSession]);

  // Proactively rotate the HttpOnly refresh cookie and refresh the short-lived in-memory access token every 45m.
  useEffect(() => {
    if (!session) return;
    const timer = window.setInterval(() => {
      void refreshSessionFromCookie()
        .then((refreshed) => {
          setSession(refreshed);
        })
        .catch(() => {
          // If refresh fails, next API 401 will cleanly trigger AUTH_EXPIRED_EVENT -> /login.
        });
    }, 45 * 60 * 1000);
    return () => window.clearInterval(timer);
  }, [session, setSession]);

  // Redirect to /login cleanly whenever an authenticated request returns HTTP 401.
  useEffect(() => {
    const onAuthExpired = () => {
      clearStoredAuthToken();
      modal.closeAll();
      resetTransientTenantState();
      setActiveProjectId(null);
      setExpandedProjectIds({});
      clearSession();
      redirectToLogin();
    };
    window.addEventListener(AUTH_EXPIRED_EVENT, onAuthExpired);
    return () => window.removeEventListener(AUTH_EXPIRED_EVENT, onAuthExpired);
  }, [clearSession, modal, redirectToLogin, resetTransientTenantState]);

  // Auto-recover cleanly if the active org was deleted or current user's membership was revoked (HTTP 403).
  const recoveringTenantRef = useRef(false);
  useEffect(() => {
    const onTenantRevoked = (ev: Event) => {
      const revokedTid = (ev as CustomEvent<{ tenantId?: string | null }>).detail?.tenantId ?? null;
      if (recoveringTenantRef.current) return;
      if (revokedTid && session && revokedTid !== session.tenantId) return;
      const token = session?.token ?? null;
      if (!token) {
        redirectToLogin();
        return;
      }
      recoveringTenantRef.current = true;
      if (session) clearStoredActiveSpaceId(session.principalId);
      restoreSessionFromToken(token)
        .then((fresh) => {
          resetTransientTenantState();
          setActiveProjectId(null);
          setExpandedProjectIds({});
          setSession(fresh);
          navigateTo({ kind: "chat-new" }, true);
        })
        .catch((err) => {
          const status = (err as { status?: number } | null)?.status;
          if (status === 401) {
            clearStoredAuthToken();
            clearSession();
            redirectToLogin();
          } else {
            setConnectionFailed(true);
          }
        })
        .finally(() => {
          recoveringTenantRef.current = false;
        });
    };
    window.addEventListener(TENANT_ACCESS_REVOKED_EVENT, onTenantRevoked);
    return () => window.removeEventListener(TENANT_ACCESS_REVOKED_EVENT, onTenantRevoked);
  }, [clearSession, navigateTo, redirectToLogin, resetTransientTenantState, session, setSession]);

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
        return;
      }
      if ((event.metaKey || event.ctrlKey) && !event.shiftKey && !event.altKey && event.key.toLowerCase() === "b") {
        const activeEl = document.activeElement as HTMLElement | null;
        const isEditable =
          activeEl &&
          (activeEl.tagName === "INPUT" ||
            activeEl.tagName === "TEXTAREA" ||
            activeEl.tagName === "SELECT" ||
            activeEl.isContentEditable);
        if (!isEditable && !compact) {
          event.preventDefault();
          toggleSidebarCollapsed();
        }
      }
    };
    window.addEventListener("keydown", handleShortcut);
    return () => window.removeEventListener("keydown", handleShortcut);
  }, [commandOpen, compact, setCommandOpen, toggleSidebarCollapsed]);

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
        setNoticeError(null);
        await queryClient.invalidateQueries({
          queryKey: ["conversations", session.tenantId, session.principalId, session.workspaceId],
        });
      } catch {
        setNoticeError("未能更新记忆设置，请检查连接后重试。");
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
    isLoading: libraryLoading,
    isError: libraryIsError,
    error: libraryError,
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
    (runId: string, branchId: string, conversationId: string, afterSequence?: number) => {
      if (!session) return;
      const existing = streams.current.get(branchId);
      if (existing && existing.runId === runId && !existing.ctrl.signal.aborted && afterSequence === undefined) {
        return;
      }
      existing?.ctrl.abort();
      if (afterSequence !== undefined) {
        lastSequencesRef.current[runId] = afterSequence;
      }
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
            errorMessage: null,
            retrying: false,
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
          const nextRunStatus = String(evt.payload.status ?? "RUNNING");
          const eventError =
            typeof evt.payload.error === "string" && evt.payload.error.trim()
              ? evt.payload.error.trim()
              : undefined;
          patchRun(branchId, runId, (current) => ({
            activeRunStatus: nextRunStatus,
            errorMessage: nextRunStatus === "FAILED" ? (eventError ?? current.errorMessage) : null,
            retrying: false,
          }));
          const mappedSessionStatus =
            nextRunStatus === "PAUSED"
              ? "paused"
              : nextRunStatus === "WAITING_INPUT" || nextRunStatus === "WAITING_APPROVAL"
                ? "waiting"
                : nextRunStatus === "COMPLETED"
                  ? "completed"
                  : nextRunStatus === "CANCELLED"
                    ? "cancelled"
                    : nextRunStatus === "FAILED"
                      ? "failed"
                      : "running";
          const detailKey = ["conversation-detail", session.tenantId, session.principalId, conversationId];
          queryClient.setQueryData<ConversationItem>(detailKey, (prev) =>
            prev?.manager_kind === "group_agent" ? { ...prev, session_status: mappedSessionStatus } : prev,
          );
          void queryClient.invalidateQueries({ queryKey: detailKey });
        } else if (evt.event_type === "RunCompleted") {
          const finalStatus = String(evt.payload.status ?? "COMPLETED");
          const completedError =
            typeof evt.payload.error === "string" && evt.payload.error.trim()
              ? evt.payload.error.trim()
              : null;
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
          patchRun(branchId, runId, () => ({
            activeRunStatus: finalStatus,
            pendingInteraction: null,
            errorMessage:
              finalStatus === "FAILED"
                ? (completedError ?? "任务未完成。请核对已执行的操作后再试。")
                : null,
            retrying: false,
          }));
          const mappedTerminalSessionStatus =
            finalStatus === "COMPLETED"
              ? "completed"
              : finalStatus === "CANCELLED"
                ? "cancelled"
                : "failed";
          const detailKey = ["conversation-detail", session.tenantId, session.principalId, conversationId];
          queryClient.setQueryData<ConversationItem>(detailKey, (prev) =>
            prev?.manager_kind === "group_agent"
              ? { ...prev, session_status: mappedTerminalSessionStatus }
              : prev,
          );
          const refreshMessages = queryClient.refetchQueries({ queryKey: ["messages", branchId] });
          void queryClient.invalidateQueries({ queryKey: detailKey });
          void queryClient.invalidateQueries({
            queryKey: ["group-managed-sessions", session.tenantId, session.principalId, session.workspaceId],
          });
          void queryClient.invalidateQueries({ queryKey: ["run-trace", session.tenantId, session.principalId, runId] });
          void queryClient.invalidateQueries({ queryKey: ["artifacts", conversationId] });
          void queryClient.invalidateQueries({ queryKey: ["attention"] });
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
        if (ctrl.signal.aborted) return;
        void fetchBranchRuns(session, branchId)
          .then((branchRuns) => {
            const latest = branchRuns.find((r) => r.run_id === runId) ?? branchRuns[0];
            if (latest && latest.run_id === runId) {
              if (latest.status === "COMPLETED") {
                void queryClient.refetchQueries({ queryKey: ["messages", branchId] }).finally(() => {
                  patchRun(branchId, runId, () => emptyRun);
                });
                return;
              }
              patchRun(branchId, runId, () => ({
                activeRunStatus: latest.status,
                pendingInteraction: latest.pending_interaction,
                errorMessage:
                  latest.status === "FAILED"
                    ? (latest.error_message ?? "连接中断，请尝试重新生成。")
                    : null,
                retrying: false,
              }));
              return;
            }
            patchRun(branchId, runId, () => ({
              activeRunStatus: "FAILED",
              errorMessage: "连接中断，请尝试重新生成。",
              retrying: false,
            }));
          })
          .catch(() => {
            patchRun(branchId, runId, () => ({
              activeRunStatus: "FAILED",
              errorMessage: "连接中断，请尝试重新生成。",
              retrying: false,
            }));
          });
      }).finally(() => {
        if (streams.current.get(branchId)?.ctrl === ctrl) streams.current.delete(branchId);
      });
    },
    [session, patchRun, queryClient],
  );

  // Reconnect automatically if returning to a branch with an active, waiting, or failed background run
  const managedSessionStatus = activeConversationDetail?.session_status;
  useEffect(() => {
    if (!session || !activeBranchId || !activeConversationId) return;
    let cancelled = false;
    fetchBranchRuns(session, activeBranchId)
      .then((branchRuns) => {
        if (cancelled || streams.current.has(activeBranchId)) return;
        const latest = branchRuns[0];
        if (!latest) return;
        if (["QUEUED", "PREPARING", "RECOVERING", "RUNNING", "WAITING_INPUT", "PAUSED"].includes(latest.status)) {
          beginRun(activeBranchId, latest.run_id);
          patchRun(activeBranchId, latest.run_id, () => ({
            activeRunStatus: latest.status,
            pendingInteraction: latest.pending_interaction,
            errorMessage: null,
            retrying: false,
          }));
          if (["QUEUED", "PREPARING", "RECOVERING", "RUNNING"].includes(latest.status)) {
            subscribeToRun(latest.run_id, activeBranchId, activeConversationId);
          }
        } else if (latest.status === "FAILED") {
          beginRun(activeBranchId, latest.run_id);
          patchRun(activeBranchId, latest.run_id, () => ({
            activeRunStatus: "FAILED",
            pendingInteraction: null,
            errorMessage: latest.error_message ?? "任务未完成。请核对已执行的操作后再试。",
            retrying: false,
          }));
        } else if (useWorkspaceStore.getState().runs[activeBranchId]?.activeRunId === latest.run_id) {
          patchRun(activeBranchId, latest.run_id, () => emptyRun);
        }
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [session, activeBranchId, activeConversationId, managedSessionStatus, beginRun, patchRun, subscribeToRun]);

  useEffect(() => { setNoticeError(null); }, [activeConversationId, activeBranchId]);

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

  const handleAddFileToConversation = useCallback(
    async (file: LibraryFile) => {
      const choice = await modal.open(AddFileToConversationModal, { file, conversations });
      if (!choice) return;
      if (choice.kind === "new") {
        startNewConversation();
      } else {
        navigateTo({
          kind: "chat",
          conversationId: choice.conversation.conversation_id,
          branchId: choice.conversation.default_branch_id,
        });
      }
      addAttachment({
        localId: `lib_${file.file_id}`,
        fileId: file.file_id,
        filename: file.filename,
        contentType: file.content_type,
        sizeBytes: file.size_bytes,
        status: "ready",
      });
    },
    [modal, conversations, startNewConversation, navigateTo, addAttachment],
  );

  const handleAddFileToGroup = useCallback(
    async (file: LibraryFile) => {
      const choice = await modal.open(AddFileToGroupModal, { file, groups });
      if (!choice) return;
      if (choice.kind === "new") {
        const created = await handleCreateGroup();
        if (created) {
          setPendingGroupAttachment({ groupId: created.group_id, file });
        }
      } else {
        setPendingGroupAttachment({ groupId: choice.group.group_id, file });
        navigateTo({ kind: "group", groupId: choice.group.group_id });
      }
    },
    [modal, groups, handleCreateGroup, navigateTo],
  );

  const handleSend = useCallback(
    async (
      text: string,
      effort?: PromptEffort,
      idempotencyKey?: string,
      attachmentIdsOverride?: string[],
    ) => {
      if (!session) return;
      const readyIds =
        attachmentIdsOverride ?? attachments.filter((a) => a.status === "ready" && a.fileId).map((a) => a.fileId!);
      if (!text.trim() && readyIds.length === 0) return;

      let convId = activeConversationId;
      let branchId = activeBranchId;
      lastSendScopeRef.current = { conversationId: convId, branchId };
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
        lastSendScopeRef.current = { conversationId: convId, branchId };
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
      if (activeConversationDetail?.manager_kind === "group_agent") {
        const detailKey = ["conversation-detail", session.tenantId, session.principalId, convId];
        queryClient.setQueryData<ConversationItem>(detailKey, (prev) =>
          prev
            ? {
                ...prev,
                control_owner: "user",
                control_principal_id: session.principalId,
                session_status: "running",
              }
            : prev,
        );
        void queryClient.invalidateQueries({ queryKey: detailKey });
      }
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
      activeConversationDetail,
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

  const handleRetryActiveRun = useCallback(async () => {
    if (
      !session ||
      !activeRunId ||
      !activeBranchId ||
      !activeConversationId ||
      retryRunLockRef.current ||
      retryingActiveRun
    ) {
      return;
    }
    retryRunLockRef.current = true;
    const idem = `retry-${activeRunId}-${Date.now()}`;
    patchRun(activeBranchId, activeRunId, () => ({ retrying: true }));
    try {
      const resumed = await retryRun(session, activeRunId, idem);
      patchRun(activeBranchId, activeRunId, () => ({
        activeRunStatus: resumed.status || "RECOVERING",
        streamingText: "",
        activitySummary: "正在恢复执行···",
        activityPhase: "thinking",
        pendingInteraction: null,
        errorMessage: null,
        retrying: false,
      }));
      void queryClient.invalidateQueries({ queryKey: ["attention"] });
      void queryClient.invalidateQueries({
        queryKey: ["run-trace", session.tenantId, session.principalId, activeRunId],
      });
      subscribeToRun(activeRunId, activeBranchId, activeConversationId, resumed.resume_after_sequence ?? 0);
    } catch (err) {
      patchRun(activeBranchId, activeRunId, (cur) => ({
        activeRunStatus: "FAILED",
        retrying: false,
        errorMessage: extractClientErrorDetail(err, cur.errorMessage ?? "重新生成失败，请稍后重试。"),
      }));
    } finally {
      retryRunLockRef.current = false;
    }
  }, [
    session,
    activeRunId,
    activeBranchId,
    activeConversationId,
    retryingActiveRun,
    patchRun,
    queryClient,
    subscribeToRun,
  ]);

  const handleRetryUserSend = useCallback(async () => {
    if (!failedUserSend || failedUserSend.retrying || sendInFlightRef.current) return;
    sendInFlightRef.current = true;
    setSending(true);
    setNoticeError(null);
    setFailedUserSend((prev) => (prev ? { ...prev, retrying: true } : prev));
    try {
      await handleSend(
        failedUserSend.text,
        failedUserSend.effort,
        failedUserSend.idempotencyKey,
        failedUserSend.attachmentIds,
      );
      setFailedUserSend(null);
    } catch (err) {
      const target = lastSendScopeRef.current;
      const nextScope = target.branchId ?? target.conversationId ?? failedUserSend.scopeKey;
      setFailedUserSend((prev) =>
        prev
          ? {
              ...prev,
              scopeKey: nextScope,
              conversationId: target.conversationId ?? prev.conversationId,
              branchId: target.branchId ?? prev.branchId,
              retrying: false,
              errorDetail: extractClientErrorDetail(err, "消息未发出，请检查网络或服务后重试"),
            }
          : prev,
      );
    } finally {
      sendInFlightRef.current = false;
      setSending(false);
    }
  }, [failedUserSend, handleSend]);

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

  const handleOpenQuoteComment = useCallback(
    (ctx: SelectionQuoteContext) => {
      if (!session || archived) return;
      void modal.open(QuoteCommentModal, {
        quoteText: ctx.text,
        onSend: async (formatted: string) => {
          await handleSend(formatted);
        },
      });
    },
    [session, archived, modal, handleSend],
  );

  const handleRunControlCommand = useCallback(
    async (command: "pause" | "continue" | "cancel") => {
      if (!session || !activeRunId || controlBusy) return;
      setControlBusy(true);
      setControlError(null);
      try {
        await sendRunCommand(session, activeRunId, command);
        if (command === "continue" && activeBranchId && activeConversationId) {
          setRunStatus("RECOVERING", null);
          subscribeToRun(activeRunId, activeBranchId, activeConversationId);
        } else if (command === "cancel" && activeBranchId) {
          setRunStatus(activeRunStatus === "RUNNING" || activeRunStatus === "PREPARING" ? "CANCELLING" : "CANCELLED", null);
          if (isManagedSession && activeConversationId) {
            const detailKey = ["conversation-detail", session.tenantId, session.principalId, activeConversationId];
            queryClient.setQueryData<ConversationItem>(detailKey, (prev) =>
              prev ? { ...prev, session_status: "cancelled" } : prev,
            );
          }
        }
        if (isManagedSession) {
          void refetchActiveConversation();
        }
      } catch (err) {
        setControlError(err instanceof Error ? err.message : "操作失败，请稍后重试");
      } finally {
        setControlBusy(false);
      }
    },
    [
      session,
      activeRunId,
      activeBranchId,
      activeConversationId,
      activeRunStatus,
      controlBusy,
      isManagedSession,
      setRunStatus,
      subscribeToRun,
      refetchActiveConversation,
      queryClient,
    ],
  );

  const handleSteerRun = useCallback(
    async (instruction: string) => {
      const clean = instruction.trim();
      if (!session || !activeRunId || !clean) return;
      setControlError(null);
      try {
        await sendRunCommand(session, activeRunId, "steer", { text: clean });
      } catch (err) {
        setControlError(err instanceof Error ? err.message : "补充指令发送失败");
      }
    },
    [session, activeRunId],
  );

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

  const isMultiPaneRoute = route.kind === "chat" || route.kind === "chat-new" || route.kind === "group";
  const primaryPaneTarget = useMemo<WorkspacePaneTarget>(() => {
    if (route.kind === "group") return { kind: "group", groupId: route.groupId };
    if (route.kind === "chat") {
      return { kind: "chat", conversationId: route.conversationId, branchId: route.branchId };
    }
    return { kind: "chat-new" };
  }, [route]);

  const hasRightPreviewDrawer = Boolean(
    inspectedArtifact || inspectedCitation || drawerProject || workflowDrawer || groupDrawerGroupId,
  );
  const maxVisiblePanes = computeMaxVisiblePanes(workspaceCardWidth, hasRightPreviewDrawer, compact);

  const allPanes = useMemo<WorkspacePane[]>(() => {
    if (!isMultiPaneRoute) return [];
    return [{ paneId: PRIMARY_PANE_ID, target: primaryPaneTarget, isPrimary: true }, ...extraPanes];
  }, [isMultiPaneRoute, primaryPaneTarget, extraPanes]);

  const { visible: visiblePanes, hidden: hiddenPanes } = useMemo(
    () => selectVisiblePanes(allPanes, focusedPaneId, maxVisiblePanes),
    [allPanes, focusedPaneId, maxVisiblePanes],
  );
  const isSplitMode = isMultiPaneRoute && visiblePanes.length > 1;
  const openPaneTargets = useMemo(() => allPanes.map((p) => p.target), [allPanes]);

  const splitPickerConversations = useMemo(() => {
    const groupConvIds = new Set(groups.map((g) => g.conversation_id));
    const wfConvIds = new Set(
      workflows.map((w) => w.source_conversation_id).filter((id): id is string => Boolean(id)),
    );
    return conversations.filter(
      (c) =>
        !groupConvIds.has(c.conversation_id) &&
        !wfConvIds.has(c.conversation_id) &&
        !(c.title || "").startsWith("群组 · ") &&
        !(c.title || "").startsWith("工作流 · ") &&
        c.has_messages !== false,
    );
  }, [conversations, groups, workflows]);

  const navigatePaneTarget = useCallback(
    (target: WorkspacePaneTarget) => {
      if (target.kind === "group") {
        navigateTo({ kind: "group", groupId: target.groupId });
      } else if (target.kind === "chat") {
        navigateTo({ kind: "chat", conversationId: target.conversationId, branchId: target.branchId });
      } else {
        navigateTo({ kind: "chat-new" });
      }
    },
    [navigateTo],
  );

  const handleOpenInSplitPane = useCallback(
    (target: WorkspacePaneTarget) => {
      setNavOpen(false);
      if (!isMultiPaneRoute || compact || maxVisiblePanes < 2) {
        const targetIdentity = paneTargetIdentity(target);
        if (targetIdentity && paneTargetIdentity(primaryPaneTarget) === targetIdentity) {
          setFocusedPaneId(PRIMARY_PANE_ID);
          triggerPaneFlash(PRIMARY_PANE_ID);
          return;
        }
        setFocusedPaneId(PRIMARY_PANE_ID);
        navigatePaneTarget(target);
        return;
      }
      const result = openSplitPane(extraPanes, primaryPaneTarget, target, maxVisiblePanes, focusedPaneId);
      setExtraPanes(result.extraPanes);
      setFocusedPaneId(result.focusedPaneId);
      if (result.reused) {
        triggerPaneFlash(result.focusedPaneId);
      }
    },
    [
      compact,
      extraPanes,
      focusedPaneId,
      isMultiPaneRoute,
      maxVisiblePanes,
      navigatePaneTarget,
      primaryPaneTarget,
      triggerPaneFlash,
    ],
  );

  const handleLocateOrOpenPaneTarget = useCallback(
    (target: WorkspacePaneTarget, preferSplit = false) => {
      const targetId = paneTargetIdentity(target);
      if (targetId && isMultiPaneRoute) {
        const existing = allPanes.find((p) => paneTargetIdentity(p.target) === targetId);
        if (existing) {
          setNavOpen(false);
          setFocusedPaneId(existing.paneId);
          triggerPaneFlash(existing.paneId);
          return;
        }
      }
      if (preferSplit && isMultiPaneRoute && !compact && maxVisiblePanes >= 2) {
        handleOpenInSplitPane(target);
        return;
      }
      setNavOpen(false);
      navigatePaneTarget(target);
    },
    [allPanes, compact, handleOpenInSplitPane, isMultiPaneRoute, maxVisiblePanes, navigatePaneTarget, triggerPaneFlash],
  );

  const handleOpenManagedSession = useCallback(
    (conversationId: string, branchId?: string) => {
      setGroupDrawerGroupId(null);
      setWorkflowDrawer(null);
      setProjectDrawerId(null);
      setNoticeError(null);
      const target: WorkspacePaneTarget = {
        kind: "chat",
        conversationId,
        branchId: branchId ?? null,
      };
      const targetId = paneTargetIdentity(target);
      if (targetId && isMultiPaneRoute) {
        const existing = allPanes.find((p) => paneTargetIdentity(p.target) === targetId);
        if (existing) {
          setFocusedPaneId(existing.paneId);
          triggerPaneFlash(existing.paneId);
          return;
        }
      }
      if (isSplitMode) {
        handleOpenInSplitPane(target);
        return;
      }
      navigateTo({
        kind: "chat",
        conversationId,
        branchId: branchId ?? null,
      });
    },
    [allPanes, handleOpenInSplitPane, isMultiPaneRoute, isSplitMode, navigateTo, triggerPaneFlash],
  );

  const handleClosePane = useCallback(
    (paneId: string) => {
      if (paneId === PRIMARY_PANE_ID) {
        if (extraPanes.length === 0) return;
        const [promoted, ...rest] = extraPanes;
        setExtraPanes(rest);
        setFocusedPaneId(PRIMARY_PANE_ID);
        navigatePaneTarget(promoted.target);
        return;
      }
      setExtraPanes((prev) => prev.filter((p) => p.paneId !== paneId));
      setFocusedPaneId((cur) => (cur === paneId ? PRIMARY_PANE_ID : cur));
    },
    [extraPanes, navigatePaneTarget],
  );

  const handleSoloPane = useCallback(
    (pane: WorkspacePane) => {
      setExtraPanes([]);
      setFocusedPaneId(PRIMARY_PANE_ID);
      if (!pane.isPrimary) {
        navigatePaneTarget(pane.target);
      }
    },
    [navigatePaneTarget],
  );

  const handleUpdateExtraPaneTarget = useCallback((paneId: string, nextTarget: WorkspacePaneTarget) => {
    setExtraPanes((prev) => prev.map((p) => (p.paneId === paneId ? { ...p, target: nextTarget } : p)));
  }, []);

  const resolvePaneTitle = useCallback(
    (target: WorkspacePaneTarget) => {
      if (target.kind === "group") {
        return groups.find((g) => g.group_id === target.groupId)?.name || "群聊";
      }
      if (target.kind === "chat") {
        const listed = conversations.find((c) => c.conversation_id === target.conversationId);
        if (listed?.title) return listed.title;
        if (activeConversationDetail?.conversation_id === target.conversationId && activeConversationDetail.title) {
          return activeConversationDetail.title;
        }
        return "对话";
      }
      return "新建对话";
    },
    [activeConversationDetail?.conversation_id, activeConversationDetail?.title, conversations, groups],
  );

  const sidebar = (
      <aside
        data-testid="workspace-sidebar"
        data-sidebar-collapsed="false"
        className="flex h-full min-h-0 w-full shrink-0 flex-col overflow-hidden bg-background text-foreground transition-[width] duration-200 ease-out motion-reduce:transition-none lg:w-72 xl:w-80"
      >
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
            {!compact && (
              <Tooltip>
                <TooltipTrigger
                  type="button"
                  data-testid="sidebar-collapse-btn"
                  aria-label="收起侧边栏"
                  aria-keyshortcuts="Control+B Meta+B"
                  onClick={toggleSidebarCollapsed}
                  className="flex size-8 cursor-pointer items-center justify-center rounded-lg text-muted-foreground transition-colors hover:bg-muted hover:text-foreground active:scale-95 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
                >
                  <PanelLeftClose className="size-4" />
                </TooltipTrigger>
                <TooltipContent side="bottom">
                  收起菜单栏
                  <KbdGroup>
                    <Kbd>{isMac ? "⌘" : "Ctrl"}</Kbd>
                    <Kbd>B</Kbd>
                  </KbdGroup>
                </TooltipContent>
              </Tooltip>
            )}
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
          <div>
            <button
              type="button"
              data-testid="nav-more"
              aria-expanded={navMoreOpen}
              onClick={() => setNavMoreOpen((prev) => !prev)}
              className={`flex w-full cursor-pointer items-center justify-between gap-2 rounded-xl px-3 py-2 text-sm font-medium transition-colors ${
                navMoreOpen
                  ? "bg-neutral-200/65 text-neutral-950 dark:bg-neutral-800/80 dark:text-white"
                  : "text-neutral-700 hover:bg-neutral-200/60 dark:text-neutral-300 dark:hover:bg-neutral-800"
              }`}
            >
              <span className="flex items-center gap-2">
                <MoreHorizontal className="size-4" />
                <span>更多</span>
              </span>
              {navMoreOpen ? (
                <ChevronDown className="size-3.5 text-muted-foreground" />
              ) : (
                <ChevronRight className="size-3.5 text-muted-foreground" />
              )}
            </button>
            {navMoreOpen && (
              <div
                data-testid="nav-more-inline-list"
                aria-label="更多导航"
                className="mt-1 ml-4 space-y-0.5 border-l border-border/60 pl-2.5"
              >
                <button
                  type="button"
                  data-testid="nav-more-skills"
                  onClick={() => {
                    setNavOpen(false);
                    openSettings({ initialTab: "extensions", initialExtensionsTab: "skills" });
                  }}
                  className="flex w-full cursor-pointer items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-[13px] font-medium text-neutral-600 transition-colors hover:bg-neutral-200/50 hover:text-neutral-950 dark:text-neutral-300 dark:hover:bg-neutral-800/70 dark:hover:text-white"
                >
                  <Sparkles className="size-3.5 shrink-0 text-muted-foreground" />
                  <span>技能</span>
                </button>
                <button
                  type="button"
                  data-testid="nav-more-connectors"
                  onClick={() => {
                    setNavOpen(false);
                    openSettings({ initialTab: "extensions", initialExtensionsTab: "connectors" });
                  }}
                  className="flex w-full cursor-pointer items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-[13px] font-medium text-neutral-600 transition-colors hover:bg-neutral-200/50 hover:text-neutral-950 dark:text-neutral-300 dark:hover:bg-neutral-800/70 dark:hover:text-white"
                >
                  <Plug className="size-3.5 shrink-0 text-muted-foreground" />
                  <span>连接器</span>
                </button>
                <button
                  type="button"
                  data-testid="nav-more-memory"
                  onClick={() => {
                    setNavOpen(false);
                    openSettings({ initialTab: "memory" });
                  }}
                  className="flex w-full cursor-pointer items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-[13px] font-medium text-neutral-600 transition-colors hover:bg-neutral-200/50 hover:text-neutral-950 dark:text-neutral-300 dark:hover:bg-neutral-800/70 dark:hover:text-white"
                >
                  <Brain className="size-3.5 shrink-0 text-muted-foreground" />
                  <span>记忆管理</span>
                </button>
              </div>
            )}
          </div>
        </nav>

        <div className="mt-2 flex-1 overflow-y-auto px-2.5 pb-3">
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
            {projects.length === 0 ? (
              <button
                type="button"
                onClick={() => void handleCreateProject()}
                className="flex w-full cursor-pointer items-center gap-2 rounded-lg px-3 py-1.5 text-left text-xs text-muted-foreground/75 transition-colors hover:bg-neutral-200/40 hover:text-foreground dark:hover:bg-neutral-800/60"
              >
                <Plus className="size-3.5 shrink-0" />
                <span>新建第一个项目</span>
              </button>
            ) : (
            <div className="space-y-0.5">
                {projects.map((proj) => {
                  const isExpanded = Boolean(expandedProjectIds[proj.project_id]);
                  const projUserConvs = conversations.filter(
                    (c) =>
                      c.project_id === proj.project_id &&
                      c.manager_kind !== "group_agent" &&
                      c.has_messages !== false &&
                      !(c.title || "").startsWith("群组 · ") &&
                      !(c.title || "").startsWith("工作流 · "),
                  );
                  const projManagedConvs = conversations.filter(
                    (c) => c.project_id === proj.project_id && c.manager_kind === "group_agent",
                  );
                  const projGroups = groups.filter(
                    (g) => !g.archived && (g.project_id === proj.project_id || (g.linked_project_ids ?? []).includes(proj.project_id)),
                  );
                  const projGroupIds = new Set(projGroups.map((g) => g.group_id));
                  const orphanManagedConvs = projManagedConvs.filter(
                    (c) => !c.manager_group_id || !projGroupIds.has(c.manager_group_id),
                  );
                  const projWorkflows = workflows.filter(
                    (w) => !w.archived && (w.project_id === proj.project_id || (w.linked_project_ids ?? []).includes(proj.project_id)),
                  );
                  const renderManagedStatusDot = (status?: ConversationItem["session_status"]) => {
                    if (status === "running") {
                      return <span aria-label="执行中" className="size-1.5 shrink-0 rounded-full bg-emerald-500" />;
                    }
                    if (status === "waiting" || status === "paused") {
                      return <span aria-label="待处理" className="size-1.5 shrink-0 rounded-full bg-amber-500" />;
                    }
                    if (status === "failed") {
                      return <span aria-label="执行失败" className="size-1.5 shrink-0 rounded-full bg-rose-500" />;
                    }
                    return null;
                  };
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
                          className="flex min-w-0 flex-1 cursor-pointer items-center gap-2 text-left"
                        >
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
                          {projUserConvs.map((conv) => (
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
                          {orphanManagedConvs.map((conv) => (
                            <button
                              key={conv.conversation_id}
                              type="button"
                              data-testid={`project-managed-conv-${conv.conversation_id}`}
                              title={`${conv.agent_name || "Bot"} · ${conv.title}`}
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
                              <Bot className="size-3 shrink-0 opacity-70" />
                              <span className="min-w-0 flex-1 truncate">{conv.title}</span>
                              {renderManagedStatusDot(conv.session_status)}
                            </button>
                          ))}
                          {projGroups.map((grp) => {
                            const grpManagedConvs = projManagedConvs.filter(
                              (c) => c.manager_group_id === grp.group_id,
                            );
                            return (
                              <div key={grp.group_id} className="space-y-0.5">
                                <button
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
                                {grpManagedConvs.length > 0 && (
                                  <div
                                    data-testid={`project-group-managed-convs-${grp.group_id}`}
                                    className="ml-3 space-y-0.5 border-l border-border/45 pl-2"
                                  >
                                    {grpManagedConvs.map((conv) => (
                                      <button
                                        key={conv.conversation_id}
                                        type="button"
                                        data-testid={`project-managed-conv-${conv.conversation_id}`}
                                        title={`${conv.agent_name || "Bot"} · 来自群聊「${grp.name}」`}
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
                                        <Bot className="size-3 shrink-0 opacity-70" />
                                        <span className="min-w-0 flex-1 truncate">{conv.title}</span>
                                        {renderManagedStatusDot(conv.session_status)}
                                      </button>
                                    ))}
                                  </div>
                                )}
                              </div>
                            );
                          })}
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
            )}
          </div>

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
                    <div
                      key={grp.group_id}
                      className={`group/grp-row flex w-full items-center gap-1 rounded-lg px-2 py-1.5 text-sm transition-colors ${
                        route.kind === "group" && route.groupId === grp.group_id
                          ? "bg-neutral-200/80 font-medium text-neutral-950 dark:bg-neutral-800 dark:text-white"
                          : "text-neutral-600 hover:bg-neutral-200/40 dark:text-muted-foreground dark:hover:bg-neutral-800/60"
                      }`}
                    >
                      <button
                        type="button"
                        onClick={(e) => {
                          if (e.altKey && !compact && maxVisiblePanes >= 2) {
                            e.preventDefault();
                            handleOpenInSplitPane({ kind: "group", groupId: grp.group_id });
                            return;
                          }
                          setNavOpen(false);
                          handleLocateOrOpenPaneTarget({ kind: "group", groupId: grp.group_id });
                        }}
                        className="flex min-w-0 flex-1 cursor-pointer items-center gap-2 text-left"
                      >
                        <Users className="size-3.5 shrink-0" />
                        <span className="min-w-0 flex-1 truncate">{grp.name}</span>
                      </button>
                      {!compact && maxVisiblePanes >= 2 && (
                        <button
                          type="button"
                          aria-label={`分屏打开群聊 ${grp.name}`}
                          title="在分屏中打开"
                          onClick={(e) => {
                            e.stopPropagation();
                            handleOpenInSplitPane({ kind: "group", groupId: grp.group_id });
                          }}
                          className="inline-flex size-6 shrink-0 cursor-pointer items-center justify-center rounded-md text-muted-foreground opacity-0 transition-opacity hover:bg-neutral-300/60 hover:text-foreground group-hover/grp-row:opacity-100 focus-visible:opacity-100 dark:hover:bg-neutral-700/70"
                        >
                          <Columns2 className="size-3.5" />
                        </button>
                      )}
                      <Pin className="size-3 shrink-0 opacity-45" />
                    </div>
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
            if (failedUserSend?.conversationId) {
              failedConvIds.add(failedUserSend.conversationId);
            }
            const groupConvIds = new Set(groups.map((g) => g.conversation_id));
            const wfConvIds = new Set(
              workflows.map((w) => w.source_conversation_id).filter((id): id is string => Boolean(id)),
            );
            const nonGroupConvs = conversations.filter(
              (c) =>
                c.manager_kind !== "group_agent" &&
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
                          setNoticeError(null);
                          handleLocateOrOpenPaneTarget({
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
                        onViewDocuments={(cid) => {
                          setNavOpen(false);
                          navigateTo({ kind: "library", conversationId: cid });
                        }}
                        onOpenInSplit={
                          !compact && maxVisiblePanes >= 2
                            ? () =>
                                handleOpenInSplitPane({
                                  kind: "chat",
                                  conversationId: conv.conversation_id,
                                  branchId: conv.default_branch_id,
                                })
                            : undefined
                        }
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
          onLogout={handleLogout}
        />
      </aside>
  );

  const collapsedSidebarRail = (
    <aside
      data-testid="sidebar-collapsed-rail"
      data-sidebar-collapsed="true"
      aria-label="已收起侧边栏"
      className="flex h-full min-h-0 w-14 shrink-0 flex-col items-center justify-between overflow-hidden bg-background py-2.5 text-foreground transition-[width] duration-200 ease-out motion-reduce:transition-none"
    >
      <div className="flex flex-col items-center gap-1.5">
        <Tooltip>
          <TooltipTrigger
            type="button"
            data-testid="sidebar-expand-btn"
            aria-label="展开侧边栏"
            aria-keyshortcuts="Control+B Meta+B"
            onClick={toggleSidebarCollapsed}
            className="flex size-9 cursor-pointer items-center justify-center rounded-xl text-muted-foreground transition-colors hover:bg-muted hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
          >
            <PanelLeftOpen className="size-4" />
          </TooltipTrigger>
          <TooltipContent side="right">
            展开菜单栏
            <KbdGroup>
              <Kbd>{isMac ? "⌘" : "Ctrl"}</Kbd>
              <Kbd>B</Kbd>
            </KbdGroup>
          </TooltipContent>
        </Tooltip>

        <Tooltip>
          <TooltipTrigger
            type="button"
            aria-label="全局搜索"
            onClick={() => {
              commandReturnFocus.current =
                document.activeElement instanceof HTMLElement ? document.activeElement : null;
              setCommandOpen(true);
            }}
            className="flex size-9 cursor-pointer items-center justify-center rounded-xl text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
          >
            <Search className="size-4" />
          </TooltipTrigger>
          <TooltipContent side="right">全局搜索</TooltipContent>
        </Tooltip>

        <Tooltip>
          <TooltipTrigger
            type="button"
            aria-label="切换主题"
            onClick={() => setTheme(theme === "dark" ? "light" : "dark")}
            className="flex size-9 cursor-pointer items-center justify-center rounded-xl text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
          >
            <svg
              xmlns="http://www.w3.org/2000/svg"
              width="17"
              height="17"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinecap="round"
              strokeLinejoin="round"
              className="size-[17px]"
            >
              <path stroke="none" d="M0 0h24v24H0z" fill="none" />
              <path d="M12 12m-9 0a9 9 0 1 0 18 0a9 9 0 1 0 -18 0" />
              <path d="M12 3l0 18" />
              <path d="M12 9l4.65 -4.65" />
              <path d="M12 14.3l7.37 -7.37" />
              <path d="M12 19.6l8.85 -8.85" />
            </svg>
          </TooltipTrigger>
          <TooltipContent side="right">切换主题</TooltipContent>
        </Tooltip>

        <div className="my-1 h-px w-6 bg-border/70" />

        <nav className="flex flex-col items-center gap-1" aria-label="快捷导航">
          <Tooltip>
            <TooltipTrigger
              type="button"
              aria-label="新建对话"
              onClick={startNewConversation}
              className={`flex size-9 cursor-pointer items-center justify-center rounded-xl transition-colors ${
                route.kind === "chat-new"
                  ? "bg-neutral-200/80 text-neutral-950 dark:bg-neutral-800 dark:text-white"
                  : "text-muted-foreground hover:bg-muted hover:text-foreground"
              }`}
            >
              <MessageSquarePlus className="size-4" />
            </TooltipTrigger>
            <TooltipContent side="right">新建对话</TooltipContent>
          </Tooltip>
          <Tooltip>
            <TooltipTrigger
              type="button"
              aria-label="资料"
              onClick={() => navigateTo({ kind: "library" })}
              className={`flex size-9 cursor-pointer items-center justify-center rounded-xl transition-colors ${
                activePrimaryNav === "library"
                  ? "bg-neutral-200/80 text-neutral-950 dark:bg-neutral-800 dark:text-white"
                  : "text-muted-foreground hover:bg-muted hover:text-foreground"
              }`}
            >
              <FolderOpen className="size-4" />
            </TooltipTrigger>
            <TooltipContent side="right">资料</TooltipContent>
          </Tooltip>
          <Tooltip>
            <TooltipTrigger
              type="button"
              aria-label="群聊"
              onClick={() => navigateTo({ kind: "groups" })}
              className={`flex size-9 cursor-pointer items-center justify-center rounded-xl transition-colors ${
                activePrimaryNav === "groups"
                  ? "bg-neutral-200/80 text-neutral-950 dark:bg-neutral-800 dark:text-white"
                  : "text-muted-foreground hover:bg-muted hover:text-foreground"
              }`}
            >
              <Users className="size-4" />
            </TooltipTrigger>
            <TooltipContent side="right">群聊</TooltipContent>
          </Tooltip>
          <Tooltip>
            <TooltipTrigger
              type="button"
              aria-label="工作流"
              onClick={() => navigateTo({ kind: "workflows" })}
              className={`flex size-9 cursor-pointer items-center justify-center rounded-xl transition-colors ${
                activePrimaryNav === "workflows"
                  ? "bg-neutral-200/80 text-neutral-950 dark:bg-neutral-800 dark:text-white"
                  : "text-muted-foreground hover:bg-muted hover:text-foreground"
              }`}
            >
              <Workflow className="size-4" />
            </TooltipTrigger>
            <TooltipContent side="right">工作流</TooltipContent>
          </Tooltip>
        </nav>
      </div>

      <SidebarUserMenu
        session={session}
        collapsed
        isOrgSpace={isOrgSpace}
        onSwitchSpace={(sp) => handleSwitchSpace(sp)}
        onCreateSpace={handleCreateSpace}
        onOpenProfile={() => openProfile("profile")}
        onOpenScopeManagement={() => openScopeManagement()}
        onOpenSettings={(tab) => openSettings(tab ? { initialTab: tab } : undefined)}
        onOpenAbout={() => void modal.open(AboutModal, {})}
        onLogout={handleLogout}
      />
    </aside>
  );

  if (!session) {
    return (
      <div className="flex h-dvh w-full items-center justify-center bg-background text-foreground">
        {connectionFailed ? (
          <div className="space-y-3 text-center">
            <p className="text-sm text-muted-foreground">无法连接服务，请稍后重试。</p>
            <button
              type="button"
              onClick={() => window.location.reload()}
              className="cursor-pointer rounded-xl bg-foreground px-4 py-2 text-sm font-medium text-background"
            >
              重试
            </button>
          </div>
        ) : (
          <Loader2 className="size-5 animate-spin text-muted-foreground" />
        )}
      </div>
    );
  }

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
      {!compact && !(route.kind === "workflow" && workflowFocus) && (sidebarCollapsed ? collapsedSidebarRail : sidebar)}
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
            <div className="flex items-center gap-0.5">
              <button
                type="button"
                aria-label="切换主题"
                onClick={() => setTheme(theme === "dark" ? "light" : "dark")}
                className="grid size-10 place-items-center rounded-lg text-muted-foreground hover:bg-muted hover:text-foreground"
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
              <button aria-label="新建对话" className="grid size-10 place-items-center rounded-lg hover:bg-muted"
                onClick={startNewConversation}>
                <MessageSquarePlus className="size-5" />
              </button>
            </div>
          </header>
        )}
        <div
          ref={workspaceCardRef}
          className="squircle-card relative z-0 flex min-h-0 flex-1 flex-col overflow-hidden bg-[#ebebeb] p-2 dark:bg-muted/60 lg:rounded-[36px] lg:p-4"
        >
        {isDragging && (
          <div className="pointer-events-none absolute inset-4 z-40 flex items-center justify-center rounded-2xl border-2 border-dashed border-neutral-400 bg-white/85 text-sm font-medium text-neutral-700 dark:bg-neutral-950/85 dark:text-neutral-200">
            释放文件以添加为附件
          </div>
        )}

        {route.kind === "projects" && session ? (
          <ProjectsHomeView
            session={session}
            conversations={conversations}
            groups={groups}
            workflows={workflows}
            onCreateProject={() => void handleCreateProject()}
            onOpenProject={(pid) => {
              setActiveProjectId(pid);
              openProjectDrawer(pid);
            }}
            onOpenProjectSettings={(pid) => {
              setProjectDrawerId(null);
              openScopeManagement({ scopeType: "project", projectId: pid, initialTab: "overview" });
            }}
            onNewChatInProject={(pid) => {
              setProjectDrawerId(null);
              setActiveProjectId(pid);
              navigateTo({ kind: "chat-new" });
            }}
            onProjectsChanged={() => void refetchProjects()}
          />
        ) : route.kind === "groups" && session ? (
          <GroupsHomeView
            session={session}
            projects={projects}
            activeProjectId={activeProjectId}
            pinnedGroupIds={navPrefs.pinnedGroupIds}
            onTogglePin={handleTogglePinGroup}
            onSelectGroup={(gid) => navigateTo({ kind: "group", groupId: gid })}
            onOpenGroupInSplit={
              !compact && maxVisiblePanes >= 2
                ? (gid) => {
                    navigateTo({ kind: "group", groupId: gid });
                  }
                : undefined
            }
            onCreateGroup={(ctx) => void handleCreateGroup(ctx)}
          />
        ) : route.kind === "group-join" && session ? (
          <GroupInviteJoinView
            session={session}
            token={route.token}
            onBackToGroups={() => navigateTo({ kind: "groups" }, true)}
            onJoined={async (result) => {
              if (result.tenant_id !== session.tenantId) {
                try {
                  const spaces = await fetchMySpaces(session.token);
                  const targetSpace = spaces.find((s) => s.tenant_id === result.tenant_id);
                  if (targetSpace) {
                    setStoredActiveSpaceId(session.principalId, targetSpace.tenant_id);
                    resetTransientTenantState();
                    setSession({
                      ...session,
                      spaces,
                      tenantId: targetSpace.tenant_id,
                      workspaceId: targetSpace.workspace_id,
                      tenantName: targetSpace.tenant_name,
                      role: targetSpace.role,
                    });
                    setActiveProjectId(null);
                  }
                } catch {
                  // fall through to navigation even if space refresh fails
                }
              } else {
                await Promise.all([
                  queryClient.invalidateQueries({ queryKey: ["groups"] }),
                  queryClient.invalidateQueries({ queryKey: ["groups-list-all"] }),
                ]);
              }
              navigateTo({ kind: "group", groupId: result.group_id }, true);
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
            activeTab={resolveWorkflowWorkspaceTab(route)}
            initialOverlay={resolveWorkflowInitialOverlay(route)}
            initialRunId={route.runId}
            initialNodeId={route.nodeId ?? null}
            initialPrompt={
              pendingWorkflowPrompt?.workflowId === route.workflowId
                ? pendingWorkflowPrompt.prompt
                : null
            }
            onConsumeInitialPrompt={() => setPendingWorkflowPrompt(null)}
            onNavigateTab={(tab, opts) => {
              navigateTo({
                kind: "workflow",
                workflowId: route.workflowId,
                tab,
                runId: opts?.runId !== undefined ? opts.runId : tab === "runs" ? route.runId : null,
                nodeId: opts?.nodeId ?? null,
              });
            }}
            isPinned={navPrefs.pinnedWorkflowIds.includes(route.workflowId)}
            onTogglePin={() => handleTogglePinWorkflow(route.workflowId)}
            onBackToList={() => navigateTo({ kind: "workflows" })}
            onWorkflowChanged={() => void refetchWorkflows()}
            onSelectCitation={handleSelectCitation}
          />
        ) : route.kind === "library" ? (
          <LibraryHomeView
            session={session}
            files={libraryFiles}
            isLoading={libraryLoading}
            isError={libraryIsError}
            error={libraryError}
            projects={projects}
            conversationFilter={
              route.conversationId
                ? {
                    conversationId: route.conversationId,
                    title: conversations.find((c) => c.conversation_id === route.conversationId)?.title,
                  }
                : null
            }
            onClearConversationFilter={() => navigateTo({ kind: "library" })}
            deleting={deleting}
            deleteFailed={deleteFailed}
            onRefresh={() => refetchLibrary()}
            onDelete={(f) => handleDelete(f)}
            onAddToConversation={(f) => void handleAddFileToConversation(f)}
            onAddToGroup={(f) => void handleAddFileToGroup(f)}
          />
        ) : (() => {
          const primaryChatNode = (
          <>
            {isManagedSession && activeConversationDetail && (
              <div
                data-testid="managed-session-header"
                className="relative z-30 mx-auto flex w-full max-w-3xl shrink-0 flex-wrap items-center justify-between gap-x-3 gap-y-1.5 px-3 pt-1 pb-2 sm:flex-nowrap sm:px-6"
              >
                <div className="flex min-w-0 flex-1 basis-full items-center gap-1.5 overflow-hidden sm:basis-auto">
                  {activeConversationDetail.manager_group_id && (
                    <button
                      type="button"
                      data-testid="managed-session-back-group"
                      onClick={() =>
                        navigateTo({ kind: "group", groupId: activeConversationDetail.manager_group_id! })
                      }
                      className="inline-flex shrink-0 cursor-pointer items-center gap-1 rounded-full px-2 py-1 text-xs font-medium text-muted-foreground transition-colors hover:bg-black/[0.05] hover:text-foreground dark:hover:bg-white/[0.08]"
                    >
                      <ArrowLeft className="size-3.5 shrink-0" />
                      <span className="max-w-[112px] truncate sm:max-w-[140px]">
                        {activeConversationDetail.group_name || "返回群聊"}
                      </span>
                    </button>
                  )}
                  <span className="shrink-0 text-muted-foreground/40">/</span>
                  <span className="inline-flex min-w-0 flex-1 items-center gap-1.5 overflow-hidden text-xs text-foreground">
                    <span className="flex size-5 shrink-0 items-center justify-center rounded-full bg-indigo-500/15 text-indigo-600 dark:text-indigo-400">
                      <Bot className="size-3" />
                    </span>
                    <span className="shrink-0 font-medium">
                      {activeConversationDetail.agent_name || "群组角色"}
                    </span>
                    <span className="min-w-0 truncate text-muted-foreground">
                      · {activeConversationDetail.title}
                    </span>
                  </span>
                </div>
                <div className="ml-auto flex shrink-0 items-center gap-2">
                  <span
                    data-testid="managed-session-control-badge"
                    data-emphasis={isTakeoverActive ? "secondary" : "default"}
                    className={cn(
                      "inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-[11px]",
                      isTakeoverActive
                        ? "bg-foreground/[0.045] font-normal text-muted-foreground"
                        : isManagedByAgent
                          ? "bg-foreground/[0.05] font-normal text-muted-foreground"
                          : "bg-foreground/[0.08] font-medium text-foreground/85",
                    )}
                  >
                    {isTakeoverActive && (
                      <span
                        aria-hidden="true"
                        className="size-1.5 shrink-0 rounded-full bg-muted-foreground/55"
                      />
                    )}
                    {isTakeoverActive
                      ? "角色托管中"
                      : isManagedByAgent
                        ? activeConversationDetail.session_status === "completed"
                          ? "托管已完成"
                          : activeConversationDetail.session_status === "cancelled"
                            ? "托管已终止"
                            : activeConversationDetail.session_status === "failed"
                              ? "托管已中断"
                              : "角色待命"
                        : activeConversationDetail.control_principal_id === session?.principalId
                          ? "你已接手"
                          : "成员已接管"}
                  </span>
                  {!isManagedByAgent && (
                    <button
                      type="button"
                      data-testid="managed-session-redelegate-btn"
                      disabled={controlBusy}
                      onClick={() => void handleRedelegateManagedSession()}
                      className="inline-flex cursor-pointer items-center rounded-full border border-border/80 bg-background/80 px-3 py-1 text-xs font-medium text-foreground transition-colors hover:bg-muted disabled:opacity-50"
                    >
                      交回托管
                    </button>
                  )}
                </div>
              </div>
            )}
            {controlError && (
              <div className="px-3 sm:px-6">
                <div
                  role="alert"
                  className="mx-auto mb-1 flex w-full max-w-3xl items-center justify-between gap-2 px-1 py-1 text-xs"
                >
                  <span className="text-destructive/80">{controlError}</span>
                  <button
                    type="button"
                    onClick={() => setControlError(null)}
                    className="shrink-0 rounded-md px-1.5 py-0.5 text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
                  >
                    关闭
                  </button>
                </div>
              </div>
            )}
            {session && activeConversationId && activeBranchId && (!isManagedSession || branches.length > 1) && (
              <BranchNavigation
                key={activeConversationId}
                session={session}
                conversation={activeConversationId}
                branches={branches}
                current={activeBranchId}
                select={id => navigateTo({ kind: "chat", conversationId: activeConversationId, branchId: id })}
                waiting={new Set(branches.filter(b => runs[b.branch_id]?.pendingInteraction).map(b => b.branch_id))}
                running={new Set(branches.filter(b => {
                  const st = String(runs[b.branch_id]?.activeRunStatus ?? "").toUpperCase();
                  return st === "QUEUED" || st === "RUNNING" || st === "EXECUTING";
                }).map(b => b.branch_id))}
              />
            )}
            {/* Conversation Stream with Top Scroll Edge Fade Mask (always crisp, scrollable & selectable even during Bot execution) */}
            <div className="relative min-h-0 flex-1 overflow-hidden">
            <div
              data-testid="chat-scroll-fade-mask"
              data-takeover-active={isTakeoverActive ? "true" : "false"}
              className="size-full overflow-hidden"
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
                    className="dap-chat-selectable px-3 pt-[80px] pb-6 sm:px-6 sm:pb-8"
                    aria-label="对话消息"
                  >
                  <MessageScrollerContent className="mx-auto w-full max-w-3xl">
                {(() => {
                  const currentScopeKey = activeBranchId ?? activeConversationId ?? "new";
                  const visibleFailedUserSend =
                    failedUserSend &&
                    failedUserSend.scopeKey === currentScopeKey &&
                    !messages.some(
                      (m) =>
                        m.role === "user" &&
                        m.content.trim() === failedUserSend.text.trim() &&
                        Math.abs(Date.parse(m.created_at) - Date.parse(failedUserSend.createdAt)) < 60_000,
                    )
                      ? failedUserSend
                      : null;

                  const renderUserBubbleContent = (content: string, attList: MessageAttachment[]) => {
                    const media = messageAttachments(attList);
                    const { images, videos, audio: audioAtts, files: otherAtts } = media;
                    const nonAudioAtts = [...images, ...videos, ...otherAtts];
                    const useDeck = otherAtts.length > 0 || nonAudioAtts.length >= 2;
                    const inlineMedia = useDeck
                      ? { images: [], videos: [], audio: audioAtts, files: [], hasMedia: audioAtts.length > 0 }
                      : media;
                    const hasText = content.trim().length > 0;
                    const workflowIntent = parseWorkflowPromptIntent(content);
                    const isPureInlineMedia = !useDeck && inlineMedia.hasMedia && !hasText;
                    if (isPureInlineMedia) {
                      return (
                        <div
                          className="flex max-w-[80%] flex-col items-end gap-1.5"
                          data-voice-bubble={audioAtts.length > 0 ? "true" : undefined}
                          data-media-bubble="true"
                        >
                          <MessageMedia session={session!} media={inlineMedia} />
                        </div>
                      );
                    }
                    const renderedDeck = useDeck && (
                      <ChatAttachmentDeck
                        session={session}
                        items={nonAudioAtts.map(messageAttachmentToDeckItem)}
                        align="end"
                        onSelectItem={(item) => {
                          if (!session) return;
                          const found = nonAudioAtts.find((a) => a.file_id === item.id);
                          if (found) {
                            setPreviewChatArtifact(null);
                            setPreviewChatFile(messageAttachmentToLibraryFile(found, session.workspaceId));
                          }
                        }}
                      />
                    );
                    return (
                      <div className="flex w-full flex-col items-end gap-2">
                        {inlineMedia.hasMedia && (
                          <div className="flex max-w-[85%] flex-col items-end gap-1.5 sm:max-w-[80%]">
                            <MessageMedia session={session!} media={inlineMedia} />
                          </div>
                        )}
                        {renderedDeck}
                        {workflowIntent ? (
                          <div className="max-w-[85%] sm:max-w-[80%]">
                            <WorkflowPromptBlock body={workflowIntent.body} />
                          </div>
                        ) : (
                          hasText && (
                            <div className="max-w-[85%] rounded-2xl bg-white px-4 py-3 text-sm leading-relaxed text-neutral-900 shadow-sm dark:bg-neutral-800 dark:text-neutral-100 sm:max-w-[80%]">
                              <div className="whitespace-pre-wrap [overflow-wrap:anywhere]">{content}</div>
                            </div>
                          )
                        )}
                      </div>
                    );
                  };

                  let lastUserNodeId: string | null = null;
                  for (let i = messages.length - 1; i >= 0; i--) {
                    if (messages[i].role === "user") {
                      lastUserNodeId = messages[i].node_id;
                      break;
                    }
                  }

                  const failedUserMessageNode: MessageItem | null = visibleFailedUserSend
                    ? {
                        node_id: `failed-send-${visibleFailedUserSend.idempotencyKey}`,
                        branch_id: activeBranchId ?? "new",
                        role: "user",
                        content: visibleFailedUserSend.text,
                        run_id: null,
                        attachments: visibleFailedUserSend.attachments,
                        created_at: visibleFailedUserSend.createdAt,
                      }
                    : null;

                  return (
                    <>
                      {messages.length === 0 && !activeRunId && !visibleFailedUserSend && (
                        <MessageScrollerItem messageId="empty-state">
                          <div className="py-[min(10dvh,5rem)] text-center">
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

                      {messages.map((msg) => (
                        <MessageScrollerItem
                          key={msg.node_id}
                          messageId={msg.node_id}
                          scrollAnchor={msg.role === "user" && msg.node_id === lastUserNodeId && !failedUserMessageNode}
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
                              ) : msg.role === "user" ? (
                                renderUserBubbleContent(msg.content, msg.attachments)
                              ) : (
                                <div className="space-y-3">
                                  {msg.run_id && session && (
                                    <RunTrace
                                      session={session}
                                      runId={msg.run_id}
                                      durationMs={msg.duration_ms}
                                      onSelectSource={handleSelectCitation}
                                    />
                                  )}
                                  <AssistantMessageContent
                                    session={session}
                                    runId={msg.run_id}
                                    content={msg.content}
                                    onSelectCitation={handleSelectCitation}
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
                                  {/* Artifact deck generated by this run */}
                                  {(() => {
                                    const runArtifacts = artifacts.filter((art) => art.run_id === msg.run_id);
                                    if (runArtifacts.length === 0) return null;
                                    return (
                                      <ChatAttachmentDeck
                                        session={session}
                                        items={runArtifacts.map(artifactToDeckItem)}
                                        align="start"
                                        onSelectItem={(item) => {
                                          const art = runArtifacts.find((a) => a.artifact_id === item.id);
                                          if (!art) return;
                                          setPreviewChatFile(null);
                                          setPreviewChatArtifact(art);
                                        }}
                                      />
                                    );
                                  })()}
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
                      ))}

                      {visibleFailedUserSend && failedUserMessageNode && (() => {
                        const ts = formatMessageTimestamp(failedUserMessageNode.created_at);
                        return (
                          <MessageScrollerItem
                            key={failedUserMessageNode.node_id}
                            messageId={failedUserMessageNode.node_id}
                            scrollAnchor
                          >
                            <div className="group/message" data-testid="failed-user-message-item">
                              <div className="flex justify-end">
                                {renderUserBubbleContent(
                                  failedUserMessageNode.content,
                                  failedUserMessageNode.attachments,
                                )}
                              </div>
                              <MessageActionBar
                                msg={failedUserMessageNode}
                                timestamp={ts}
                                inlineStatus={
                                  <InlineFailureStatus
                                    testId="user-send-failure-inline"
                                    label="发送失败"
                                    actionLabel="重试"
                                    retrying={visibleFailedUserSend.retrying}
                                    detail={visibleFailedUserSend.errorDetail}
                                    onRetry={() => void handleRetryUserSend()}
                                  />
                                }
                              />
                            </div>
                          </MessageScrollerItem>
                        );
                      })()}
                    </>
                  );
                })()}

                {/* Active Run: Level 1 Single-Line AiStatus, Level 0 Streaming Response, or Inline Agent Failure */}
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
                                onSelectSource={handleSelectCitation}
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
                      {activeRunStatus === "PAUSED" && session && (
                        <div className="flex items-center gap-1.5">
                          <button
                            type="button"
                            disabled={controlBusy}
                            onClick={() => void handleRunControlCommand("continue")}
                            className="inline-flex cursor-pointer items-center gap-1 rounded-lg bg-neutral-900 px-2.5 py-1 text-xs font-medium text-white disabled:opacity-50 dark:bg-neutral-100 dark:text-neutral-900"
                          >
                            <Play className="size-3" /> 继续
                          </button>
                          <button
                            type="button"
                            disabled={controlBusy}
                            onClick={() => void handleRunControlCommand("cancel")}
                            className="inline-flex cursor-pointer items-center gap-1 rounded-lg border border-neutral-200 px-2.5 py-1 text-xs text-neutral-600 hover:bg-neutral-100 disabled:opacity-50 dark:border-neutral-800 dark:text-neutral-300 dark:hover:bg-neutral-800"
                          >
                            <Square className="size-3" /> 取消
                          </button>
                        </div>
                      )}
                      {activeRunStatus === "WAITING_INPUT" && session && (
                        <button
                          type="button"
                          disabled={controlBusy}
                          onClick={() => void handleRunControlCommand("cancel")}
                          className="inline-flex cursor-pointer items-center gap-1 rounded-lg border border-neutral-200 px-2.5 py-1 text-xs text-neutral-600 hover:bg-neutral-100 disabled:opacity-50 dark:border-neutral-800 dark:text-neutral-300 dark:hover:bg-neutral-800"
                        >
                          <Square className="size-3" /> 取消
                        </button>
                      )}
                    </div>

                    {!isRunning && session && !pendingInteraction && (
                      <RunTrace
                        session={session}
                        runId={activeRunId}
                        liveItems={liveTrace}
                        active={false}
                        onSelectSource={handleSelectCitation}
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

                    {!isRunning && !pendingInteraction && activeRunStatus === "FAILED" && (
                      <InlineFailureStatus
                        testId="agent-failure-inline"
                        label="未能生成回复"
                        actionLabel="重新生成"
                        retrying={retryingActiveRun}
                        detail={activeRunErrorMessage}
                        onRetry={session ? () => void handleRetryActiveRun() : undefined}
                      />
                    )}
                  </div>
                  </MessageScrollerItem>
                )}
                {interactionReceipt && (
                  <MessageScrollerItem messageId={`interaction-receipt-${activeRunId ?? "last"}`}>
                    <InteractionReceipt text={interactionReceipt} />
                  </MessageScrollerItem>
                )}
                  </MessageScrollerContent>
                </MessageScrollerViewport>
              </MessageScroller>
            </MessageScrollerProvider>
            <ChatSelectionToolbar
              containerRef={chatViewportRef}
              onComment={handleOpenQuoteComment}
              disabled={!session || Boolean(archived)}
            />
            </div>
            </div>

            {/* Bottom Composer: ChatGPT-Style Attachment Tray + Rare UI PromptBox (aligned with max-w-3xl conversation stream) */}
            <div className="px-3 pb-[max(env(safe-area-inset-bottom),0.75rem)] pt-1 sm:px-6" onPaste={handlePaste}>
              <div className="relative mx-auto w-full max-w-3xl">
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
                {noticeError && (
                  <p role="alert" className="mb-2 text-center text-xs text-destructive/80">
                    {noticeError}
                  </p>
                )}
                {!session && connectionFailed && (
                  <p role="alert" className="mb-2 text-center text-sm text-muted-foreground">
                    无法连接工作空间。<button className="underline" onClick={() => location.reload()}>重试</button>
                  </p>
                )}
                {archived && <p className="mb-2 text-center text-sm text-muted-foreground">分支已归档</p>}
                {(selectedSpace ||
                  (!isManagedSession && globalMemoryEnabled !== savedDefaults.defaultGlobalMemory)) && (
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
                    {!isManagedSession && globalMemoryEnabled !== savedDefaults.defaultGlobalMemory && (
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
                <div className="relative">
                <PromptBox
                  inputRef={promptBoxInputRef}
                  disabled={
                    archived ||
                    !session ||
                    sending ||
                    !!pendingInteraction ||
                    activeRunStatus === "PAUSED" ||
                    attachments.some((a) => a.status !== "ready") ||
                    isTakeoverActive ||
                    isManagedIdleLocked
                  }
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
                  onSteer={!isTakeoverActive && isRunning && activeRunId ? (text) => void handleSteerRun(text) : undefined}
                  onSubmit={async (prompt, effort) => {
                    if (sendInFlightRef.current) return;
                    const finalPrompt =
                      workflowComposeMode && !parseWorkflowPromptIntent(prompt)
                        ? `${WORKFLOW_INTENT_PREFIX}${prompt}`
                        : prompt;
                    const readyAtts = attachments.filter((a) => a.status === "ready" && a.fileId);
                    const readyIds = readyAtts.map((a) => a.fileId!);
                    const readyMeta: MessageAttachment[] = readyAtts.map((a) => ({
                      file_id: a.fileId!,
                      filename: a.filename,
                      content_type: a.contentType,
                      size_bytes: a.sizeBytes,
                    }));
                    const idem = `send-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
                    sendInFlightRef.current = true;
                    setSending(true);
                    setNoticeError(null);
                    setFailedUserSend(null);
                    try {
                      await handleSend(finalPrompt, effort, idem, readyIds);
                      if (workflowComposeMode) setWorkflowComposeMode(false);
                    } catch (err) {
                      const target = lastSendScopeRef.current;
                      const targetConvId = target.conversationId ?? activeConversationId;
                      const targetBranchId = target.branchId ?? activeBranchId;
                      clearAttachments();
                      setFailedUserSend({
                        scopeKey: targetBranchId ?? targetConvId ?? "new",
                        conversationId: targetConvId,
                        branchId: targetBranchId,
                        text: finalPrompt,
                        attachmentIds: readyIds,
                        attachments: readyMeta,
                        effort,
                        idempotencyKey: idem,
                        createdAt: new Date().toISOString(),
                        errorDetail: extractClientErrorDetail(err, "消息未发出，请检查网络或服务后重试"),
                        retrying: false,
                      });
                    } finally {
                      sendInFlightRef.current = false;
                      setSending(false);
                    }
                  }}
                  status={isRunning && !isTakeoverActive ? "streaming" : "idle"}
                  onStop={() => {
                    if (session && activeRunId) void handleRunControlCommand("cancel");
                  }}
                  placeholder={
                    isTakeoverActive
                      ? "角色托管执行中，可随时点击「接手会话」恢复输入"
                      : isManagedIdleLocked
                        ? "角色待命中，点击上方「接手会话」即可直接对话"
                        : isRunning
                          ? "输入补充指令以实时调整方向…"
                          : workflowComposeMode
                            ? "描述触发条件、执行步骤和预期产出…"
                            : "输入任务或添加文件"
                  }
                  hint="长按选择思考深度"
                  actions={
                    <div className="flex w-full min-w-0 items-center gap-1">
                      <ModelPicker models={pickerModels} value={selectedModelId} onChange={setSelectedModelId} />
                    </div>
                  }
                  voiceAction={
                    <VoiceRecorderButton
                      disabled={!session || isTakeoverActive || isManagedIdleLocked}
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
                      disabled={!session || isTakeoverActive || isManagedIdleLocked}
                    />
                  }
                />
                <ManagedComposerVeil
                  active={isTakeoverActive || isManagedIdleLocked}
                  mode={isTakeoverActive ? "active" : "idle"}
                  agentName={activeConversationDetail?.agent_name}
                  busy={controlBusy}
                  canTerminate={isTakeoverActive && isRunning && Boolean(activeRunId)}
                  onTakeover={() => void handleTakeoverManagedSession()}
                  onTerminate={() => void handleRunControlCommand("cancel")}
                />
                </div>
              </div>
            </div>
          </>
          );

          const primaryPaneBody =
            route.kind === "group" && session ? (
              <GroupChatView
                session={session}
                groupId={route.groupId}
                compactHeader={isSplitMode}
                pendingAttachment={
                  pendingGroupAttachment?.groupId === route.groupId ? pendingGroupAttachment.file : null
                }
                onConsumePendingAttachment={() => setPendingGroupAttachment(null)}
                onOpenDrawer={() => openGroupDrawer(route.groupId)}
                onBackToGroups={isSplitMode ? undefined : () => navigateTo({ kind: "groups" })}
                onOpenModelSettings={() => openSettings({ initialTab: "advanced", initialAdvancedTab: "models" })}
                onInspectRun={(runId) => {
                  void modal.open(ExecutionDetailModal, { session, runId }, { wide: true });
                }}
                onOpenManagedSession={handleOpenManagedSession}
                onSelectCitation={handleSelectCitation}
              />
            ) : (
              primaryChatNode
            );

          const renderExtraPaneBody = (pane: WorkspacePane) => {
            if (!session) return null;
            if (pane.target.kind === "group") {
              const targetGroupId = pane.target.groupId;
              return (
                <GroupChatView
                  session={session}
                  groupId={targetGroupId}
                  compactHeader
                  pendingAttachment={
                    pendingGroupAttachment?.groupId === targetGroupId ? pendingGroupAttachment.file : null
                  }
                  onConsumePendingAttachment={() => setPendingGroupAttachment(null)}
                  onOpenDrawer={() => openGroupDrawer(targetGroupId)}
                  onOpenModelSettings={() => openSettings({ initialTab: "advanced", initialAdvancedTab: "models" })}
                  onInspectRun={(runId) => {
                    void modal.open(ExecutionDetailModal, { session, runId }, { wide: true });
                  }}
                  onOpenManagedSession={(cid, bid) =>
                    handleOpenInSplitPane({ kind: "chat", conversationId: cid, branchId: bid ?? null })
                  }
                  onSelectCitation={handleSelectCitation}
                />
              );
            }
            return (
              <SplitChatPane
                session={session}
                paneId={pane.paneId}
                target={pane.target}
                pickerModels={pickerModels}
                selectedModelId={selectedModelId}
                onChangeModelId={setSelectedModelId}
                onTargetChange={(next) => handleUpdateExtraPaneTarget(pane.paneId, next)}
                onSubscribeToRun={subscribeToRun}
                onSelectCitation={handleSelectCitation}
                onPreviewFile={(file) => {
                  setPreviewChatArtifact(null);
                  setPreviewChatFile(file);
                }}
                onPreviewArtifact={(art) => {
                  setPreviewChatFile(null);
                  setPreviewChatArtifact(art);
                }}
                onOpenWorkflowCanvas={(id, runId) => openWorkflowCanvas(id, runId)}
                onOpenGroup={(gid) => handleOpenInSplitPane({ kind: "group", groupId: gid })}
                onWorkflowsChanged={() => void refetchWorkflows()}
              />
            );
          };

          if (!isSplitMode) {
            const singlePane = visiblePanes[0];
            return (
              <div
                data-testid="workspace-multi-pane-grid"
                data-pane-count="1"
                data-max-panes={String(maxVisiblePanes)}
                data-has-preview-drawer={hasRightPreviewDrawer ? "true" : "false"}
                className="relative flex min-h-0 flex-1 flex-col overflow-hidden"
              >
                {!compact && session && (
                  <div
                    className={`pointer-events-auto absolute z-30 flex items-center gap-1.5 ${
                      route.kind === "group" && singlePane?.isPrimary
                        ? "top-2.5 left-20 sm:left-24"
                        : "top-2 right-2 sm:top-2.5 sm:right-3"
                    }`}
                  >
                    {hiddenPanes.length > 0 && (
                      <span
                        data-testid="workspace-hidden-panes-pill"
                        className="inline-flex h-8 items-center rounded-full border border-border/75 bg-background/85 px-2.5 text-[11px] font-medium text-muted-foreground shadow-2xs backdrop-blur-sm"
                      >
                        已折叠 {hiddenPanes.length} 个窗口
                      </span>
                    )}
                    <WorkspaceSplitPickerButton
                      conversations={splitPickerConversations}
                      groups={groups}
                      openTargets={openPaneTargets}
                      visibleCount={visiblePanes.length}
                      maxVisible={maxVisiblePanes}
                      hasPreviewDrawer={hasRightPreviewDrawer}
                      variant="floating"
                      onSelectTarget={handleOpenInSplitPane}
                    />
                  </div>
                )}
                {singlePane && !singlePane.isPrimary ? renderExtraPaneBody(singlePane) : primaryPaneBody}
                {singlePane && flashingPane?.paneId === singlePane.paneId && (
                  <div
                    key={flashingPane.seq}
                    data-testid="workspace-pane-flash-ring"
                    aria-hidden="true"
                    className="dap-pane-locate-flash pointer-events-none absolute inset-0 z-40 rounded-2xl"
                  />
                )}
              </div>
            );
          }

          return (
            <div
              data-testid="workspace-multi-pane-grid"
              data-pane-count={String(visiblePanes.length)}
              data-max-panes={String(maxVisiblePanes)}
              data-has-preview-drawer={hasRightPreviewDrawer ? "true" : "false"}
              className={`grid min-h-0 flex-1 gap-2 overflow-hidden ${
                visiblePanes.length === 3 ? "grid-cols-3" : "grid-cols-2"
              }`}
            >
              {visiblePanes.map((pane, idx) => {
                const isFocused = focusedPaneId === pane.paneId;
                const isFlashing = flashingPane?.paneId === pane.paneId;
                const isLast = idx === visiblePanes.length - 1;
                const paneTarget = pane.target;
                const paneTitle = resolvePaneTitle(paneTarget);
                const paneConv =
                  paneTarget.kind === "chat"
                    ? conversations.find((c) => c.conversation_id === paneTarget.conversationId)
                    : null;
                return (
                  <div
                    key={pane.paneId}
                    data-testid={`workspace-pane-${idx}`}
                    data-pane-kind={pane.target.kind}
                    data-pane-flashing={isFlashing ? "true" : undefined}
                    onMouseDownCapture={() => {
                      if (focusedPaneId !== pane.paneId) setFocusedPaneId(pane.paneId);
                    }}
                    className={`relative flex min-h-0 min-w-0 flex-col overflow-hidden rounded-2xl border transition-colors ${
                      isFocused
                        ? "border-blue-500/45 bg-background/50 shadow-sm dark:border-blue-400/45 dark:bg-background/40"
                        : "border-border/70 bg-background/20 dark:border-white/[0.07] dark:bg-background/15"
                    }`}
                  >
                    {isFlashing && flashingPane && (
                      <div
                        key={flashingPane.seq}
                        data-testid="workspace-pane-flash-ring"
                        aria-hidden="true"
                        className="dap-pane-locate-flash pointer-events-none absolute inset-0 z-40 rounded-2xl"
                      />
                    )}
                    <WorkspacePaneHeader
                      pane={pane}
                      paneIndex={idx}
                      title={paneTitle}
                      isManagedBot={paneConv?.manager_kind === "group_agent"}
                      focused={isFocused}
                      hiddenPanes={hiddenPanes}
                      resolveTitle={resolvePaneTitle}
                      showAddButton={isLast}
                      addButtonSlot={
                        <WorkspaceSplitPickerButton
                          conversations={splitPickerConversations}
                          groups={groups}
                          openTargets={openPaneTargets}
                          visibleCount={visiblePanes.length}
                          maxVisible={maxVisiblePanes}
                          hasPreviewDrawer={hasRightPreviewDrawer}
                          variant="header"
                          onSelectTarget={handleOpenInSplitPane}
                        />
                      }
                      onFocus={() => setFocusedPaneId(pane.paneId)}
                      onRestoreHiddenPane={(hid) => setFocusedPaneId(hid)}
                      onSolo={() => handleSoloPane(pane)}
                      onClose={() => handleClosePane(pane.paneId)}
                    />
                    <div className="relative flex min-h-0 flex-1 flex-col overflow-hidden">
                      {pane.isPrimary ? primaryPaneBody : renderExtraPaneBody(pane)}
                    </div>
                  </div>
                );
              })}
            </div>
          );
        })()}
        </div>
      </main>

      {/* Optional Right Inspector — mutually exclusive: at most ONE right drawer open at a time */}
      {session && inspectedArtifact && !inspectedCitation && !drawerProject && !workflowDrawer && !groupDrawerGroupId && (
        <ArtifactInspector
          session={session}
          artifact={inspectedArtifact}
          compact={isSplitMode}
          onClose={() => setInspectedArtifact(null)}
        />
      )}
      {session && inspectedCitation && !drawerProject && !workflowDrawer && !groupDrawerGroupId && (
        <CitationPreviewDrawer
          session={session}
          citation={inspectedCitation.active}
          siblings={inspectedCitation.siblings}
          jumpNonce={inspectedCitation.nonce}
          compact={isSplitMode}
          onSelectSibling={(next) => setInspectedCitation(next, inspectedCitation.siblings)}
          onClose={() => setInspectedCitation(null)}
        />
      )}
      {session && drawerProject && !workflowDrawer && !groupDrawerGroupId && (
        <ProjectDrawer
          session={session}
          project={drawerProject}
          onClose={() => setProjectDrawerId(null)}
          onProjectUpdated={() => {
            void refetchProjects();
            void queryClient.invalidateQueries({ queryKey: ["projects-list-all"] });
          }}
          onProjectArchived={(pid) => {
            if (activeProjectId === pid) setActiveProjectId(null);
            void refetchProjects();
            void queryClient.invalidateQueries({ queryKey: ["projects-list-all"] });
          }}
          onOpenProjectSettings={(pid) => {
            setProjectDrawerId(null);
            openScopeManagement({ scopeType: "project", projectId: pid, initialTab: "overview" });
          }}
        />
      )}
      {session && workflowDrawer && !groupDrawerGroupId && (
        <WorkflowCanvasDrawer
          key={workflowDrawer.workflowId}
          session={session}
          workflowId={workflowDrawer.workflowId}
          initialRunId={workflowDrawer.runId ?? null}
          onClose={() => setWorkflowDrawer(null)}
          onWorkflowChanged={() => void refetchWorkflows()}
        />
      )}
      {session && groupDrawerGroupId && (
        <GroupDrawer
          session={session}
          groupId={groupDrawerGroupId}
          onClose={() => setGroupDrawerGroupId(null)}
          onOpenManagedSession={handleOpenManagedSession}
          onGroupArchived={() => {
            const archivedGid = groupDrawerGroupId;
            setGroupDrawerGroupId(null);
            setExtraPanes((prev) =>
              prev.filter((p) => !(p.target.kind === "group" && p.target.groupId === archivedGid)),
            );
            void refetchGroups();
            void queryClient.invalidateQueries({ queryKey: ["groups-list-all", session.tenantId, session.principalId] });
            if (route.kind === "group" && route.groupId === archivedGid) {
              navigateTo({ kind: "groups" });
            }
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

      <FilePreviewModal
        session={session}
        file={previewChatFile}
        artifact={previewChatArtifact}
        onClose={() => {
          setPreviewChatFile(null);
          setPreviewChatArtifact(null);
        }}
      />

      <AttentionCenter
        session={session}
        onSelectAttention={handleSelectAttention}
        onOpenGroup={(gid) => navigateTo({ kind: "group", groupId: gid })}
        onSelectStandalone={(item) => {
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
        }}
      />
    </div>
  );
}
