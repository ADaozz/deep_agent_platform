import { useInfiniteQuery, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo } from "react";

import { groupsApi, subscribeGroupEvents, type AuthSession, type ConversationItem, type GroupMessageItem, type GroupTaskStatus } from "@/lib/api";
import { HttpError } from "@/lib/api/transport";

export const ACTIVE_TASK_STATUSES: ReadonlySet<GroupTaskStatus> = new Set([
  "QUEUED", "RUNNING", "WAITING_APPROVAL", "WAITING_INPUT",
]);

export function displayedSessionTasks(messages: GroupMessageItem[]) {
  const displayed = new Set<string>();
  for (const message of messages) {
    for (const block of message.blocks) {
      for (const item of block.type === "task_group" ? block.items : [block]) {
        if (item.type === "execution_session" && item.task_id) displayed.add(item.task_id);
      }
    }
  }
  return displayed;
}

export function groupKeys(session: AuthSession, groupId: string) {
  const scope = [session.tenantId, session.principalId, session.workspaceId, groupId];
  return {
    detail: ["group-detail", ...scope],
    view: ["group-view", ...scope],
    messages: ["group-messages", ...scope],
    tasks: ["group-tasks", ...scope],
    trace: ["group-task-trace", ...scope],
    sessions: ["group-managed-sessions", ...scope],
  };
}

const inaccessible = (error: unknown) => error instanceof HttpError && [401, 403, 404].includes(error.status);
const pollInterval = ({ state }: { state: { error: unknown } }) => inaccessible(state.error) ? false : 4000;

export function useGroupDetail(session: AuthSession, groupId: string) {
  const { data, error, refetch, isLoading } = useQuery({
    queryKey: groupKeys(session, groupId).detail,
    queryFn: ({ signal }) => groupsApi(session).detail(groupId, signal),
    retry: false,
    gcTime: 0,
  });
  return { data: inaccessible(error) ? undefined : data, error, refetch, isLoading };
}

export function useGroupFeed(session: AuthSession, groupId: string) {
  const client = useQueryClient();
  const keys = useMemo(() => groupKeys(session, groupId), [session, groupId]);
  const detail = useGroupDetail(session, groupId);
  const poll = { retry: false, refetchInterval: pollInterval, gcTime: 0, enabled: !inaccessible(detail.error) };
  const messages = useQuery({
    ...poll, queryKey: keys.messages,
    queryFn: ({ signal }) => groupsApi(session).messages(groupId, signal),
  });
  const history = useInfiniteQuery({
    ...poll, queryKey: keys.tasks,
    initialPageParam: 0,
    queryFn: ({ pageParam, signal }) => groupsApi(session).tasksPage(groupId, 30, pageParam, signal),
    getNextPageParam: (page, _, offset) => {
      // Active tasks precede the first page and are never counted in the server's history offset.
      const count = page.items.filter(t => !ACTIVE_TASK_STATUSES.has(t.status)).length;
      return page.hasMore && count ? offset + count : undefined;
    },
  });
  const sessionsQuery = useQuery({
    ...poll,
    queryKey: keys.sessions,
    queryFn: ({ signal }) => groupsApi(session).sessions(groupId, undefined, signal),
  });
  const tasks = useMemo(() => {
    const seen = new Set<string>();
    return history.data?.pages.flatMap(page => page.items.filter(task => {
      if (seen.has(task.task_id)) return false;
      seen.add(task.task_id);
      return true;
    })) ?? [];
  }, [history.data]);

  // A missing task history endpoint does not invalidate the group or its messages.
  const denied = [detail.error, messages.error,
    history.error instanceof HttpError && history.error.status !== 404 ? history.error : null,
  ].find(inaccessible);
  const { refetch: refetchDetail } = detail;
  useEffect(() => {
    if (denied && !inaccessible(detail.error)) void refetchDetail();
  }, [denied, detail.error, refetchDetail]);
  const { refetch: refetchMessages } = messages;
  const { refetch: refetchTasks } = history;
  const { refetch: refetchSessions } = sessionsQuery;
  useEffect(() => {
    if (denied) return;
    const ctrl = new AbortController();
    let timer: number | undefined;
    let refreshMessages = false;
    let refreshTasks = false;
    let refreshSessions = false;
    function flush() {
      timer = undefined;
      if (refreshMessages) void refetchMessages();
      if (refreshTasks) {
        void refetchTasks({ cancelRefetch: false });
        void client.invalidateQueries({ queryKey: keys.trace });
      }
      if (refreshSessions) {
        void refetchSessions();
        void client.invalidateQueries({
          queryKey: ["conversation-detail", session.tenantId, session.principalId],
          predicate: query => (query.state.data as ConversationItem | undefined)?.manager_group_id === groupId,
        });
        void client.invalidateQueries({
          queryKey: ["conversations", session.tenantId, session.principalId, session.workspaceId],
        });
      }
      refreshMessages = refreshTasks = refreshSessions = false;
    }
    subscribeGroupEvents(session, groupId, ({ type }) => {
      refreshMessages ||= type !== "task_activity";
      refreshTasks ||= type !== "message_created" && type !== "reaction_updated" && type !== "managed_session_updated";
      refreshSessions ||= type === "managed_session_updated" || type === "task_updated" || type === "reconnected";
      timer ??= window.setTimeout(flush, 64);
    }, ctrl.signal);
    return () => { ctrl.abort(); window.clearTimeout(timer); };
  }, [session, groupId, keys, denied, client, refetchMessages, refetchTasks, refetchSessions]);

  return {
    detail: denied ? undefined : detail.data,
    detailLoading: detail.isLoading,
    detailErrObj: denied ?? detail.error,
    refetchDetail: detail.refetch,
    queryKey: keys.messages,
    messages: messages.data ?? [],
    messagesLoading: messages.isLoading,
    refetchMessages, tasks: inaccessible(history.error) ? [] : tasks, refetchTasks,
    managedSessions: inaccessible(sessionsQuery.error) ? [] : (sessionsQuery.data ?? []),
    refetchSessions,
    hasMoreTasks: history.hasNextPage,
    loadingMoreTasks: history.isFetchingNextPage,
    handleLoadMoreTasks: () => history.fetchNextPage({ cancelRefetch: false }),
  };
}
