import { AlertCircle, Ban, CheckCircle2, Clock, HelpCircle, Loader2, PauseCircle } from "lucide-react";
import type { ManagedSessionStatus } from "@/lib/api";

export const SESSION_STATUS_META: Record<
  ManagedSessionStatus,
  { label: string; textClass: string; icon: React.ComponentType<{ className?: string }>; spin?: boolean }
> = {
  queued: { label: "排队中", textClass: "text-muted-foreground", icon: Clock },
  idle: { label: "待命", textClass: "text-muted-foreground", icon: Clock },
  running: { label: "执行中", textClass: "text-sky-600 dark:text-sky-400", icon: Loader2, spin: true },
  waiting: { label: "等待处理", textClass: "text-violet-600 dark:text-violet-400", icon: HelpCircle },
  paused: { label: "已暂停", textClass: "text-amber-600 dark:text-amber-400", icon: PauseCircle },
  completed: { label: "已完成", textClass: "text-emerald-600 dark:text-emerald-400", icon: CheckCircle2 },
  cancelled: { label: "已取消", textClass: "text-muted-foreground", icon: Ban },
  failed: { label: "失败", textClass: "text-rose-600 dark:text-rose-400", icon: AlertCircle },
};

export function sessionStatus(status: string | undefined) {
  return status && Object.hasOwn(SESSION_STATUS_META, status) ? SESSION_STATUS_META[status as ManagedSessionStatus] : null;
}
