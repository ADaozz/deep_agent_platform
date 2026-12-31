"use client";

import { useQueryClient } from "@tanstack/react-query";
import type { ModalComponentProps, ModalHostApi } from "@/components/modal/ModalHost";
import { useAttentionStore } from "@/features/attention/attentionStore";
import type { AdvancedSubTab, ExtensionsSubTab, SettingsTab } from "@/features/settings/SettingsModal";
import { KnowledgePanel } from "@/features/knowledge/KnowledgePanel";
import {
  fetchArtifactDetail, fetchAttentionItems,
  type ArtifactItem, type AttentionItem, type AuthSession, type LibraryFile, type ProjectItem, type ResourceBlock,
} from "@/lib/api";
import type { WorkspaceRoute } from "@/lib/navigation";
import { messageAttachmentToLibraryFile } from "./ChatAttachmentDeck";
import type { WorkspacePaneTarget } from "./multiPane";

function GroupKnowledgeSpace({ session, block }: {
  session: AuthSession; block: ResourceBlock;
} & ModalComponentProps<void>) {
  const client = useQueryClient();
  return (
    <div className="min-w-0 space-y-3">
      <h2 className="break-words font-semibold">{block.title}</h2>
      <KnowledgePanel session={session} initialSpace={block.resource.id} version={block.resource.id}
        refresh={() => void client.invalidateQueries({ queryKey: ["library"] })} />
    </div>
  );
}

interface ResourceNavigation {
  session: AuthSession;
  modal: ModalHostApi;
  locate: (target: WorkspacePaneTarget, split?: boolean, resource?: ResourceBlock["resource"]) => void;
  navigate: (route: WorkspaceRoute) => void;
  openFile: (file: LibraryFile) => void;
  openArtifact: (artifact: ArtifactItem) => void;
  openAttention: (item: AttentionItem) => void;
  openProject: (id: string) => void;
  openGroup: (id: string) => void;
  openProfile: () => void;
  openManagement: () => void;
  openSettings: (tabs: { initialTab: SettingsTab; initialExtensionsTab?: ExtensionsSubTab; initialAdvancedTab?: AdvancedSubTab }) => void;
  refreshProjects: () => Promise<{ data?: ProjectItem[] }>;
}

function manualEntry(actions: ResourceNavigation, ref: ResourceBlock["resource"]) {
  switch (ref.destination) {
    case "groups":
    case "conversations":
      if (!ref.group_id) throw new Error("资源不可用");
      return actions.openGroup(ref.group_id);
    case "attention": {
      const inbox = useAttentionStore.getState();
      if (!inbox.isOpen) inbox.openPanel(0);
      inbox.setActiveTab("attention");
      return;
    }
    case "credentials":
    case "models":
      return actions.openSettings({ initialTab: "advanced", initialAdvancedTab: ref.destination });
    case "connectors":
    case "skills":
      return actions.openSettings({ initialTab: "extensions", initialExtensionsTab: ref.destination });
    case "memory":
      return actions.openSettings({ initialTab: "memory" });
    case "management":
      return actions.openManagement();
    case "profile":
      return actions.openProfile();
    case "workflows":
      return actions.navigate({ kind: "workflows" });
    case "projects":
      return ref.project_id ? actions.openProject(ref.project_id) : actions.navigate({ kind: "projects" });
    case "knowledge":
    case "files":
      return actions.navigate({ kind: "library" });
    default:
      throw new Error("资源不可用");
  }
}

export function groupResourceNavigation(actions: ResourceNavigation) {
  const { session, modal, locate, navigate, openFile, openArtifact, openAttention, openProject, refreshProjects } = actions;
  return async (block: ResourceBlock, split: boolean, signal: AbortSignal) => {
    const ref = block.resource;
    if (signal.aborted) return;
    switch (block.type) {
      case "manual_action":
        return manualEntry(actions, ref);
      case "execution_session":
      case "conversation":
        locate({ kind: "chat", conversationId: ref.id, branchId: ref.branch_id ?? null }, split, ref);
        return;
      case "group":
        locate({ kind: "group", groupId: ref.id }, split, ref);
        return;
      case "workflow":
      case "workflow_run":
        navigate({
          kind: "workflow", workflowId: block.type === "workflow" ? ref.id : ref.workflow_id!,
          runId: block.type === "workflow_run" ? ref.id : null, nodeId: ref.node_id,
          versionId: block.type === "workflow" ? ref.version_id : undefined,
        });
        return;
      case "file":
        openFile(messageAttachmentToLibraryFile({
          file_id: ref.id, filename: block.title,
          content_type: block.content_type ?? "application/octet-stream", size_bytes: block.size_bytes ?? 0,
        }, ref.workspace_id ?? session.workspaceId));
        return;
      case "artifact": {
        const artifact = await fetchArtifactDetail(session, ref.id);
        if (signal.aborted) return;
        if (artifact.artifact_id !== ref.id) throw new Error("资源不可用");
        openArtifact(artifact);
        return;
      }
      case "project": {
        const { data } = await refreshProjects();
        if (signal.aborted) return;
        if (!data?.some(p => p.project_id === ref.id && p.tenant_id === session.tenantId && !p.archived)) {
          throw new Error("资源不可用");
        }
        openProject(ref.id);
        return;
      }
      case "knowledge_space":
        void modal.open(GroupKnowledgeSpace, { session, block }, { wide: true, signal });
        return;
      case "attention":
      case "approval": {
        const { items } = await fetchAttentionItems(session);
        if (signal.aborted) return;
        const item = items.find(i => (i.item_id === ref.id || i.id === ref.id)
          && (!i.tenant_id || i.tenant_id === session.tenantId) && (!i.status || i.status === "open"));
        if (!item) throw new Error("资源不可用");
        const conversationId = item.session_id || item.conversation_id;
        if (item.type === "connector_auth" || item.kind === "connector_auth") {
          openAttention(item);
        } else if (!item.workflow_id && conversationId) {
          locate({ kind: "chat", conversationId, branchId: item.branch_id ?? null }, split);
        } else if (item.workflow_id) {
          openAttention(item);
        } else if (item.group_id) {
          locate({ kind: "group", groupId: item.group_id }, split);
        } else throw new Error("资源不可用");
      }
    }
  };
}
