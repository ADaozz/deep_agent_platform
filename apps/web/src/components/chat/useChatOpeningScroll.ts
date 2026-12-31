import { useEffect, useRef, type RefObject } from "react";
import type { MessageItem, ResourceBlock } from "@/lib/api";

export type MessageFocus = { resource: ResourceBlock["resource"]; consume: () => void };

export function useChatOpeningScroll(
  viewport: RefObject<HTMLDivElement | null>, conversationId: string | null, branchId: string | null,
  messages: MessageItem[], scrollToBottom: (behavior: ScrollBehavior) => void, focus?: MessageFocus,
) {
  const opened = useRef<string | null>(null);
  const ref = focus?.resource;
  const target = ref?.type === "conversation" && ref.id === conversationId && (!ref.branch_id || ref.branch_id === branchId)
    ? ref.message_id : undefined;
  useEffect(() => {
    if (!branchId || !messages.length || !viewport.current) return;
    if (opened.current === branchId && !target) return;
    opened.current = branchId;
    const message = target && Array.from(viewport.current.querySelectorAll<HTMLElement>("[data-chat-message]"))
      .find(element => element.dataset.chatMessage === target);
    const reveal = () => {
      if (message) message.scrollIntoView({ block: "center" });
      else scrollToBottom("auto");
    };
    reveal();
    const frame = window.requestAnimationFrame(reveal);
    const timer = window.setTimeout(() => {
      reveal();
      if (target) focus?.consume();
    }, 90);
    return () => {
      window.cancelAnimationFrame(frame);
      window.clearTimeout(timer);
    };
  }, [viewport, branchId, messages.length, scrollToBottom, target, focus]);
}
