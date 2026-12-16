import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ImageAttachment } from "@/components/chat/MediaAttachment";
import { LibraryFileRow } from "@/features/knowledge/LibraryFileRow";
import type { AuthSession, LibraryFile, MessageAttachment } from "@/lib/api";

const session: AuthSession = { token: "test", tenantId: "t1", principalId: "p", workspaceId: "w", email: "member@example.com", displayName: "Member" };
const photo: MessageAttachment = { file_id: "a", filename: "a.jpg", content_type: "image/jpeg", size_bytes: 2 };
const renderPhoto = (id: string) => <ImageAttachment session={session} attachment={{ ...photo, file_id: id }} />;

afterEach(() => vi.restoreAllMocks());

it("withdraws an old preview immediately and cancels a pending download on unmount", async () => {
  let signal: AbortSignal | null | undefined;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    signal = init?.signal;
    if (String(input).includes("/a/")) return new Response(new Blob(["ok"]));
    return new Promise(() => {});
  });
  const create = vi.fn(() => "blob:preview");
  const release = vi.fn();
  Object.defineProperties(URL, {
    createObjectURL: { value: create, configurable: true },
    revokeObjectURL: { value: release, configurable: true },
  });
  try {
    const { rerender, unmount } = render(renderPhoto("a"));
    fireEvent.click(await screen.findByTestId("image-attachment-a"));
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    rerender(renderPhoto("b"));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.queryByRole("img")).toBeNull();
    expect(release).toHaveBeenCalledExactlyOnceWith("blob:preview");
    unmount();
    expect(signal?.aborted).toBe(true);
  } finally {
    Reflect.deleteProperty(URL, "createObjectURL");
    Reflect.deleteProperty(URL, "revokeObjectURL");
  }
});

it("recovers from a failed attachment when the file changes", async () => {
  vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(new Response("", { status: 403 }))
    .mockImplementation(() => new Promise(() => {}));
  const { rerender } = render(renderPhoto("blocked"));
  await screen.findByText(photo.filename);
  rerender(renderPhoto("other"));
  expect(screen.getByTestId("image-loading-other")).toBeInTheDocument();
});

it("renders image thumbnail and unified preview + action menu in LibraryFileRow", async () => {
  vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(new Blob(["png"]), { status: 200 }));
  const create = vi.fn(() => "blob:lib-img");
  const release = vi.fn();
  Object.defineProperties(URL, {
    createObjectURL: { value: create, configurable: true },
    revokeObjectURL: { value: release, configurable: true },
  });
  const onPreviewDoc = vi.fn();
  const onDelete = vi.fn();
  const imgFile: LibraryFile = {
    file_id: "fil_img",
    workspace_id: "w",
    filename: "chart.png",
    content_type: "image/png",
    size_bytes: 2048,
    source: "upload",
    created_at: "2026-12-15T00:00:00Z",
  };
  const pdfFile: LibraryFile = {
    file_id: "fil_pdf",
    workspace_id: "w",
    filename: "spec.pdf",
    content_type: "application/pdf",
    size_bytes: 4096,
    source: "upload",
    created_at: "2026-12-15T00:00:00Z",
  };
  try {
    const { unmount } = render(
      <>
        <LibraryFileRow session={session} file={imgFile} deleting={false} onPreviewDocument={onPreviewDoc} onDelete={onDelete} />
        <LibraryFileRow session={session} file={pdfFile} deleting={false} onPreviewDocument={onPreviewDoc} onDelete={onDelete} />
      </>,
    );
    expect(await screen.findByTestId("library-file-thumb-fil_img")).toBeInTheDocument();
    fireEvent.click(screen.getByTestId("library-file-row-fil_img"));
    expect(onPreviewDoc).toHaveBeenCalledWith(imgFile);

    fireEvent.click(screen.getByTestId("library-file-row-fil_pdf"));
    expect(onPreviewDoc).toHaveBeenCalledWith(pdfFile);

    const moreButtons = screen.getAllByRole("button", { name: "更多文件操作" });
    fireEvent.click(moreButtons[1]!);
    fireEvent.click(screen.getByRole("menuitem", { name: /删除/ }));
    expect(onDelete).toHaveBeenCalledWith(pdfFile);
    expect(onPreviewDoc).toHaveBeenCalledTimes(2);
    unmount();
  } finally {
    Reflect.deleteProperty(URL, "createObjectURL");
    Reflect.deleteProperty(URL, "revokeObjectURL");
  }
});
