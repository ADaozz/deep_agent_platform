"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import React, { useCallback, useEffect } from "react";

import {
  type ActivityOverview,
  type AttentionItem,
  type AuthSession,
  type StandaloneActivityItem,
  dismissAttention,
  fetchAttention,
  fetchAttentionActivity,
  subscribeAttentionEvents,
} from "@/lib/api";
import { useAttentionStore } from "./attentionStore";
import { FloatingPanel } from "./FloatingPanel";
import { FloatingTrigger } from "./FloatingTrigger";
import { useDraggableAnchor } from "./useDraggableAnchor";
import { useNotificationMotion } from "./useNotificationMotion";

export function AttentionCenter({
  session,
  bottomInset,
  onSelectAttention,
  onOpenGroup,
  onSelectStandalone,
}: {
  session: AuthSession | null;
  bottomInset?: number;
  onSelectAttention: (item: AttentionItem) => void;
  onOpenGroup: (groupId: string) => void;
  onSelectStandalone: (item: StandaloneActivityItem) => void;
}) {
  const queryClient = useQueryClient();
  const isOpen = useAttentionStore((s) => s.isOpen);
  const activeTab = useAttentionStore((s) => s.activeTab);
  const anchor = useAttentionStore((s) => s.anchor);
  const collapsedNodeIds = useAttentionStore((s) => s.collapsedNodeIds);
  const identityKey = useAttentionStore((s) => s.identityKey);
  const closePanel = useAttentionStore((s) => s.closePanel);
  const togglePanel = useAttentionStore((s) => s.togglePanel);
  const setActiveTab = useAttentionStore((s) => s.setActiveTab);
  const setAnchor = useAttentionStore((s) => s.setAnchor);
  const toggleTreeNode = useAttentionStore((s) => s.toggleTreeNode);
  const syncIdentity = useAttentionStore((s) => s.syncIdentity);

  useEffect(() => {
    syncIdentity(session?.principalId ?? null, session?.tenantId ?? null);
  }, [session?.principalId, session?.tenantId, syncIdentity]);

  const attentionKey = React.useMemo(
    () => ["attention", session?.tenantId, session?.principalId] as const,
    [session?.tenantId, session?.principalId],
  );
  const activityKey = React.useMemo(
    () => ["attention-activity", session?.tenantId, session?.principalId] as const,
    [session?.tenantId, session?.principalId],
  );

  // Blocking items maintained while closed via SSE + safe fallback interval
  const { data: items = [] } = useQuery<AttentionItem[]>({
    queryKey: attentionKey,
    queryFn: () => fetchAttention(session!),
    enabled: Boolean(session),
    refetchInterval: 30_000,
  });

  // Lazy-loaded Activity Overview with Stale-While-Revalidate (ONLY fetched when panel is open on Activity tab)
  const {
    data: activityOverview,
    isLoading: activityLoading,
    isError: activityError,
  } = useQuery<ActivityOverview>({
    queryKey: activityKey,
    queryFn: () => fetchAttentionActivity(session!, 24),
    enabled: Boolean(session) && isOpen && activeTab === "activity",
    staleTime: 20_000,
    refetchInterval: isOpen && activeTab === "activity" ? 25_000 : false,
  });

  // Real-time SSE push for blocking attention items + activity cache invalidation
  useEffect(() => {
    if (!session) return;
    const ctrl = new AbortController();
    subscribeAttentionEvents(
      session,
      (evt) => {
        if (evt.event_type === "activity.invalidated") {
          void queryClient.invalidateQueries({ queryKey: activityKey });
          void queryClient.invalidateQueries({
            queryKey: ["conversations", session.tenantId, session.principalId, session.workspaceId],
          });
          return;
        }
        if (evt.event_type === "attention.snapshot" && Array.isArray(evt.items)) {
          queryClient.setQueryData(attentionKey, evt.items);
          return;
        }
        if (
          (evt.event_type === "attention.created" ||
            evt.event_type === "attention.updated" ||
            evt.event_type === "attention.transferred") &&
          evt.item
        ) {
          queryClient.setQueryData<AttentionItem[]>(attentionKey, (prev = []) => {
            const incoming = evt.item!;
            const uid = incoming.id || incoming.item_id;
            const exists = prev.some((it) => (it.id || it.item_id) === uid || it.item_id === incoming.item_id);
            if (!exists) return [incoming, ...prev];
            return prev.map((it) =>
              (it.id || it.item_id) === uid || it.item_id === incoming.item_id ? incoming : it,
            );
          });
          return;
        }
        if (evt.event_type === "attention.resolved") {
          if (evt.item_id) {
            queryClient.setQueryData<AttentionItem[]>(attentionKey, (prev = []) =>
              prev.filter((it) => it.id !== evt.item_id && it.item_id !== evt.item_id),
            );
          } else {
            void queryClient.invalidateQueries({ queryKey: attentionKey });
          }
          return;
        }
        if (evt.event_type === "attention.reconcile") {
          void queryClient.invalidateQueries({ queryKey: attentionKey });
        }
      },
      ctrl.signal,
    );
    return () => ctrl.abort();
  }, [activityKey, attentionKey, queryClient, session]);

  const blockingItems = React.useMemo(
    () =>
      items.filter(
        (it) =>
          (it.type === "execution_failed" || it.kind !== "run_failed") &&
          (!it.status || it.status === "open"),
      ),
    [items],
  );

  const handleTriggerClick = useCallback(() => {
    togglePanel(blockingItems.length);
  }, [blockingItems.length, togglePanel]);

  const { coords, viewport, isDragging, handlers } = useDraggableAnchor({
    anchor,
    bottomInset,
    onCommitAnchor: setAnchor,
    onClickTrigger: handleTriggerClick,
  });

  const motion = useNotificationMotion({
    items: blockingItems,
    identityKey,
    isDragging,
  });

  const handleDismiss = useCallback(
    async (itemId: string) => {
      if (!session) return;
      try {
        await dismissAttention(session, itemId);
        queryClient.setQueryData<AttentionItem[]>(attentionKey, (prev = []) =>
          prev.filter((it) => it.id !== itemId && it.item_id !== itemId),
        );
      } catch {
        void queryClient.invalidateQueries({ queryKey: attentionKey });
      }
    },
    [attentionKey, queryClient, session],
  );

  if (!session) return null;

  return (
    <>
      <FloatingTrigger
        count={blockingItems.length}
        isOpen={isOpen}
        isDragging={isDragging}
        isAlerting={motion.isAlerting}
        motionKey={motion.motionKey}
        badgePopKey={motion.badgePopKey}
        coords={coords}
        handlers={handlers}
      />

      <FloatingPanel
        isOpen={isOpen}
        activeTab={activeTab}
        onTabChange={setActiveTab}
        onClose={closePanel}
        triggerCoords={coords}
        viewport={viewport}
        items={blockingItems}
        collapsedNodeIds={collapsedNodeIds}
        onToggleCollapse={toggleTreeNode}
        onSelectAttention={(item) => {
          closePanel();
          onSelectAttention(item);
        }}
        onDismissAttention={(id) => void handleDismiss(id)}
        activityOverview={activityOverview}
        activityLoading={activityLoading}
        activityError={activityError}
        onOpenGroup={(gid) => {
          closePanel();
          onOpenGroup(gid);
        }}
        onSelectStandalone={(item) => {
          closePanel();
          onSelectStandalone(item);
        }}
      />
    </>
  );
}
