import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ChatAttachmentDeck, type ChatDeckItem } from "@/components/chat/ChatAttachmentDeck";
import type { AuthSession } from "@/lib/api";

const session: AuthSession = {
  token: "tok",
  tenantId: "ten_1",
  principalId: "usr_1",
  workspaceId: "ws_1",
  email: "dev@example.com",
  displayName: "Dev User",
};

function makeItems(n: number): ChatDeckItem[] {
  const exts = [
    { ext: "pdf", ct: "application/pdf" },
    { ext: "xlsx", ct: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" },
    { ext: "docx", ct: "application/vnd.openxmlformats-officedocument.wordprocessingml.document" },
    { ext: "pptx", ct: "application/vnd.openxmlformats-officedocument.presentationml.presentation" },
    { ext: "py", ct: "text/x-python" },
  ];
  return Array.from({ length: n }, (_, i) => {
    const spec = exts[i % exts.length]!;
    return {
      id: `fil_${i + 1}`,
      fileId: `fil_${i + 1}`,
      filename: `report_${i + 1}.${spec.ext}`,
      contentType: spec.ct,
      sizeBytes: (i + 1) * 4096,
    };
  });
}

describe("ChatAttachmentDeck", () => {
  it("renders a single flat square card without stacking for 1 attachment and previews directly on click", () => {
    const onSelect = vi.fn();
    const items = makeItems(1);
    render(<ChatAttachmentDeck session={session} items={items} align="end" onSelectItem={onSelect} />);

    const deck = screen.getByTestId("chat-attachment-deck");
    expect(deck).toHaveAttribute("data-deck-mode", "single");
    expect(screen.queryByTestId("chat-attachment-deck-count")).not.toBeInTheDocument();

    const card = screen.getByTestId("chat-attachment-card-fil_1");
    expect(card).toHaveTextContent("report_1.pdf");
    fireEvent.click(card);
    expect(onSelect).toHaveBeenCalledWith(items[0]);
  });

  it("fans out 3 attachments on mouse hover and selects clicked item", () => {
    const onSelect = vi.fn();
    const items = makeItems(3);
    render(<ChatAttachmentDeck session={session} items={items} align="end" onSelectItem={onSelect} />);

    const deck = screen.getByTestId("chat-attachment-deck");
    expect(deck).toHaveAttribute("data-deck-mode", "stack");
    expect(deck).toHaveAttribute("data-deck-expanded", "false");
    expect(screen.getByTestId("chat-attachment-deck-count")).toHaveTextContent("3 items");
    expect(screen.queryByTestId("chat-attachment-deck-more")).not.toBeInTheDocument();

    fireEvent.pointerEnter(deck, { pointerType: "mouse" });
    expect(deck).toHaveAttribute("data-deck-expanded", "true");

    fireEvent.click(screen.getByTestId("chat-attachment-card-fil_2"));
    expect(onSelect).toHaveBeenCalledWith(items[1]);
  });

  it("shows all 6 cards directly on desktop without +N more while keeping at most 3 cards visible in collapsed stack", () => {
    const onSelect = vi.fn();
    const items = makeItems(6);
    render(<ChatAttachmentDeck session={session} items={items} align="end" onSelectItem={onSelect} />);

    const deck = screen.getByTestId("chat-attachment-deck");
    expect(screen.getByTestId("chat-attachment-deck-count")).toHaveTextContent("6 items");

    // Collapsed stack keeps only top 3 visible; cards 4-6 stay tucked behind (opacity 0 / aria-hidden)
    expect(screen.getByTestId("chat-attachment-card-fil_3")).toHaveAttribute("aria-hidden", "false");
    expect(screen.getByTestId("chat-attachment-card-fil_4")).toHaveAttribute("aria-hidden", "true");
    expect(screen.queryByTestId("chat-attachment-deck-more")).not.toBeInTheDocument();

    // Hovering fans out all 6 cards directly
    fireEvent.pointerEnter(deck, { pointerType: "mouse" });
    expect(deck).toHaveAttribute("data-deck-expanded", "true");
    expect(screen.getByTestId("chat-attachment-card-fil_6")).toHaveAttribute("aria-hidden", "false");
    fireEvent.click(screen.getByTestId("chat-attachment-card-fil_6"));
    expect(onSelect).toHaveBeenCalledWith(items[5]);
  });

  it("fans out 10 items into 5 preview cards + +5 more on desktop and opens full attachment list", () => {
    const onSelect = vi.fn();
    const items = makeItems(10);
    render(<ChatAttachmentDeck session={session} items={items} align="end" onSelectItem={onSelect} />);

    const deck = screen.getByTestId("chat-attachment-deck");
    expect(screen.getByTestId("chat-attachment-deck-count")).toHaveTextContent("10 items");

    // Collapsed stack shows at most 3 front cards visibly; 6th item is in overflow
    expect(screen.getByTestId("chat-attachment-card-fil_1")).toHaveAttribute("aria-hidden", "false");
    expect(screen.getByTestId("chat-attachment-card-fil_3")).toHaveAttribute("aria-hidden", "false");
    expect(screen.getByTestId("chat-attachment-card-fil_4")).toHaveAttribute("aria-hidden", "true");
    expect(screen.queryByTestId("chat-attachment-card-fil_6")).not.toBeInTheDocument();

    // Hover expands into 5 attachment cards + "+5 more" overflow card (6 slots total)
    fireEvent.pointerEnter(deck, { pointerType: "mouse" });
    expect(screen.getByTestId("chat-attachment-card-fil_5")).toHaveAttribute("aria-hidden", "false");
    const moreCard = screen.getByTestId("chat-attachment-deck-more");
    expect(moreCard).toHaveTextContent("+5 more");

    // Clicking +5 more opens full attachment list modal with all 10 items
    fireEvent.click(moreCard);
    expect(screen.getByTestId("chat-attachment-list-modal")).toBeInTheDocument();
    expect(screen.getByTestId("chat-attachment-list-item-fil_10")).toBeInTheDocument();

    // Clicking an item inside the modal selects it for preview
    fireEvent.click(screen.getByRole("button", { name: "预览 report_10.py" }));
    expect(onSelect).toHaveBeenCalledWith(items[9]);
  });

  it("supports touch/mobile tap-to-expand and collapse without triggering preview on first tap", () => {
    const onSelect = vi.fn();
    const items = makeItems(4);
    render(<ChatAttachmentDeck session={session} items={items} align="start" onSelectItem={onSelect} />);

    const deck = screen.getByTestId("chat-attachment-deck");
    expect(deck).toHaveAttribute("data-deck-expanded", "false");

    // First tap on collapsed card expands rather than immediately launching preview
    fireEvent.click(screen.getByTestId("chat-attachment-card-fil_1"));
    expect(deck).toHaveAttribute("data-deck-expanded", "true");
    expect(onSelect).not.toHaveBeenCalled();

    // Collapse button appears for touch users
    const collapseBtn = screen.getByTestId("chat-attachment-deck-collapse");
    expect(collapseBtn).toBeInTheDocument();

    // Tapping a card while expanded opens preview
    fireEvent.click(screen.getByTestId("chat-attachment-card-fil_2"));
    expect(onSelect).toHaveBeenCalledWith(items[1]);

    // Tapping collapse folds back to square deck
    fireEvent.click(collapseBtn);
    expect(deck).toHaveAttribute("data-deck-expanded", "false");
  });

  afterEach(() => vi.restoreAllMocks());

  it("supports batch downloading all attachments from the expanded deck toolbar", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async () => {
      return new Response(new Blob(["file-bytes"], { type: "application/pdf" }), { status: 200 });
    });
    const createUrl = vi.fn(() => "blob:batch-dl");
    const revokeUrl = vi.fn();
    Object.defineProperties(URL, {
      createObjectURL: { value: createUrl, configurable: true },
      revokeObjectURL: { value: revokeUrl, configurable: true },
    });
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});

    try {
      const items = makeItems(3);
      render(<ChatAttachmentDeck session={session} items={items} align="end" onSelectItem={vi.fn()} />);

      const deck = screen.getByTestId("chat-attachment-deck");
      fireEvent.pointerEnter(deck, { pointerType: "mouse" });

      const batchBtn = screen.getByTestId("chat-attachment-deck-batch-download");
      expect(batchBtn).toHaveTextContent("批量下载");
      fireEvent.click(batchBtn);

      await waitFor(() => {
        expect(fetchMock).toHaveBeenCalledTimes(3);
        expect(clickSpy).toHaveBeenCalledTimes(3);
      });
      expect(String(fetchMock.mock.calls[0]?.[0])).toContain("/api/v1/files/fil_1/content");
      expect(String(fetchMock.mock.calls[2]?.[0])).toContain("/api/v1/files/fil_3/content");
    } finally {
      Reflect.deleteProperty(URL, "createObjectURL");
      Reflect.deleteProperty(URL, "revokeObjectURL");
    }
  });
});
