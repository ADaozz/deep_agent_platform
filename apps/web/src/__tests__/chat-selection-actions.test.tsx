import React, { useRef } from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  ChatSelectionToolbar,
  QuoteCommentModal,
  formatQuotedComment,
  type QuoteMentionCandidate,
  type SelectionQuoteContext,
} from "@/components/chat/ChatSelectionActions";
import { ModalHostProvider, useModalHost } from "@/components/modal/ModalHost";

function TestChatHarness({
  onSend,
  mentionCandidates = [],
}: {
  onSend: (content: string, ctx: SelectionQuoteContext) => void;
  mentionCandidates?: QuoteMentionCandidate[];
}) {
  const containerRef = useRef<HTMLDivElement>(null);
  const modal = useModalHost();

  const handleComment = (ctx: SelectionQuoteContext) => {
    void modal.open(QuoteCommentModal, {
      quoteText: ctx.text,
      mentionCandidates,
      currentUserPrincipalId: "usr_me",
      onSend: (formatted: string) => {
        onSend(formatted, ctx);
      },
    });
  };

  return (
    <div>
      <div ref={containerRef} className="dap-chat-selectable" aria-label="对话消息">
        <div data-testid="group-bubble-node_42">
          <p data-testid="msg-text">地球是太阳系中距太阳第三近的行星。</p>
        </div>
      </div>
      <ChatSelectionToolbar containerRef={containerRef} onComment={handleComment} />
    </div>
  );
}

function mockWindowSelection(textNode: Node, selectedText: string) {
  const range = {
    commonAncestorContainer: textNode,
    getBoundingClientRect: () => ({
      top: 120,
      bottom: 140,
      left: 100,
      right: 320,
      width: 220,
      height: 20,
      x: 100,
      y: 120,
      toJSON: () => ({}),
    }),
    getClientRects: () => [],
  };
  const removeAllRanges = vi.fn();
  vi.spyOn(window, "getSelection").mockReturnValue({
    isCollapsed: false,
    rangeCount: 1,
    toString: () => selectedText,
    getRangeAt: () => range,
    removeAllRanges,
  } as unknown as Selection);
  return { removeAllRanges };
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe("ChatSelectionToolbar & QuoteCommentModal", () => {
  it("formats multiline quoted comments cleanly", () => {
    expect(formatQuotedComment("第一行\n第二行", "请确认")).toBe("> 第一行\n> 第二行\n\n请确认");
  });

  it("shows floating 评论 and 复制 toolbar on selection and copies selected text", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText },
      configurable: true,
    });

    render(
      <ModalHostProvider>
        <TestChatHarness onSend={vi.fn()} />
      </ModalHostProvider>,
    );

    const textNode = screen.getByTestId("msg-text").firstChild!;
    mockWindowSelection(textNode, "第三近的行星");

    fireEvent.mouseUp(screen.getByTestId("msg-text"));

    const toolbar = await screen.findByTestId("chat-selection-toolbar");
    expect(toolbar).toBeInTheDocument();
    expect(screen.getByTestId("chat-selection-comment-btn")).toHaveTextContent("评论");
    expect(screen.getByTestId("chat-selection-copy-btn")).toHaveTextContent("复制");

    fireEvent.click(screen.getByTestId("chat-selection-copy-btn"));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith("第三近的行星"));
  });

  it("opens QuoteCommentModal with @ mention support in group chat and sends formatted quote", async () => {
    const onSend = vi.fn();
    const candidates: QuoteMentionCandidate[] = [
      { id: "ag_1", name: "事实核验员", subtitle: "核验 Agent", kind: "agent" },
      { id: "usr_2", name: "Alice", subtitle: "alice@example.com", kind: "user" },
    ];

    render(
      <ModalHostProvider>
        <TestChatHarness onSend={onSend} mentionCandidates={candidates} />
      </ModalHostProvider>,
    );

    const textNode = screen.getByTestId("msg-text").firstChild!;
    mockWindowSelection(textNode, "第三近的行星");
    fireEvent.mouseUp(screen.getByTestId("msg-text"));

    fireEvent.click(await screen.findByTestId("chat-selection-comment-btn"));

    expect(await screen.findByTestId("quote-comment-modal")).toBeInTheDocument();
    expect(screen.getByTestId("quote-comment-excerpt")).toHaveTextContent("第三近的行星");

    // Click @ 提及 button and select an Agent
    fireEvent.click(screen.getByTestId("quote-comment-mention-btn"));
    expect(screen.getByTestId("quote-comment-mention-popover")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("option", { name: /事实核验员/ }));

    const textarea = screen.getByLabelText("输入评论内容") as HTMLTextAreaElement;
    expect(textarea.value).toBe("@事实核验员 ");

    fireEvent.change(textarea, { target: { value: "@事实核验员 请补充出处" } });
    fireEvent.click(screen.getByTestId("quote-comment-send-btn"));

    await waitFor(() => {
      expect(onSend).toHaveBeenCalledWith("> 第三近的行星\n\n@事实核验员 请补充出处", {
        text: "第三近的行星",
        nodeId: "node_42",
      });
    });
  });
});
