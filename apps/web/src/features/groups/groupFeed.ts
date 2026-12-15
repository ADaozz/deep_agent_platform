import { useInfiniteQuery, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo } from "react";

import { groupsApi, subscribeGroupEvents, type AuthSession, type GroupTaskStatus } from "@/lib/api";
import { HttpError } from "@/lib/api/transport";

export const ACTIVE_TASK_STATUSES: ReadonlySet<GroupTaskStatus> = new Set([
  "RUNNING", "WAITING_APPROVAL", "WAITING_INPUT",
]);

export function groupKeys(session: AuthSession, groupId: string) {
  const scope = [session.tenantId, session.principalId, session.workspaceId, groupId];
  return {
    detail: ["group-detail", ...scope],
    messages: ["group-messages", ...scope],
    tasks: ["group-tasks", ...scope],
    trace: ["group-task-trace", ...scope],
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
  useEffect(() => {
    if (denied) return;
    const ctrl = new AbortController();
    let timer: number | undefined;
    let refreshMessages = false;
    let refreshTasks = false;
    function flush() {
      timer = undefined;
      if (refreshMessages) void refetchMessages();
      if (refreshTasks) {
        void refetchTasks({ cancelRefetch: false });
        void client.invalidateQueries({ queryKey: keys.trace });
      }
      refreshMessages = refreshTasks = false;
    }
    subscribeGroupEvents(session, groupId, ({ type }) => {
      refreshMessages ||= type !== "task_activity" && type !== "task_updated";
      refreshTasks ||= type !== "message_created" && type !== "reaction_updated";
      timer ??= window.setTimeout(flush, 64);
    }, ctrl.signal);
    return () => { ctrl.abort(); window.clearTimeout(timer); };
  }, [session, groupId, keys, denied, client, refetchMessages, refetchTasks]);

  return {
    detail: denied ? undefined : detail.data,
    detailLoading: detail.isLoading,
    detailErrObj: denied ?? detail.error,
    refetchDetail: detail.refetch,
    queryKey: keys.messages,
    messages: messages.data ?? [],
    messagesLoading: messages.isLoading,
    refetchMessages, tasks: inaccessible(history.error) ? [] : tasks, refetchTasks,
    hasMoreTasks: history.hasNextPage,
    loadingMoreTasks: history.isFetchingNextPage,
    handleLoadMoreTasks: () => history.fetchNextPage({ cancelRefetch: false }),
  };
}
