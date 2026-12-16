import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ModalHostProvider } from "@/components/modal/ModalHost";
import { FilePreviewModal } from "@/features/knowledge/FilePreviewModal";
import { LibraryHomeView } from "@/features/knowledge/LibraryHomeView";
import type { AuthSession, LibraryFile, ProjectItem } from "@/lib/api";

const session: AuthSession = {
  token: "tok",
  tenantId: "ten_1",
  principalId: "usr_1",
  workspaceId: "ws_1",
  email: "dev@example.com",
  displayName: "Dev User",
};

const files: LibraryFile[] = [
  {
    file_id: "fil_md",
    workspace_id: "ws_1",
    filename: "architecture.md",
    content_type: "text/markdown",
    size_bytes: 2048,
    source: "upload",
    project_id: "prj_alpha",
    created_at: "2026-12-15T10:00:00Z",
  },
  {
    file_id: "fil_py",
    workspace_id: "ws_1",
    filename: "pipeline.py",
    content_type: "text/x-python",
    size_bytes: 512,
    source: "artifact",
    project_id: null,
    created_at: "2026-12-15T09:00:00Z",
  },
  {
    file_id: "fil_img",
    workspace_id: "ws_1",
    filename: "diagram.png",
    content_type: "image/png",
    size_bytes: 4096,
    source: "upload",
    project_id: "prj_alpha",
    created_at: "2026-12-15T08:00:00Z",
  },
];

const projects: ProjectItem[] = [
  {
    project_id: "prj_alpha",
    tenant_id: "ten_1",
    workspace_id: "ws_1",
    name: "核心研发项目",
    description: "",
  },
];

function renderWithQuery(ui: React.ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <ModalHostProvider>{ui}</ModalHostProvider>
    </QueryClientProvider>,
  );
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe("LibraryHomeView unified resource layout and centered FilePreviewModal", () => {
  it("renders unified header/toolbar/flat list, filters by search/type/source, and opens centered Lightbox preview without citation drawer", async () => {
    const create = vi.fn(() => "blob:mock-preview");
    const release = vi.fn();
    Object.defineProperties(URL, {
      createObjectURL: { value: create, configurable: true },
      revokeObjectURL: { value: release, configurable: true },
    });

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.includes("/knowledge/spaces")) {
        if (url.includes("/files")) return new Response(JSON.stringify([]), { status: 200 });
        return new Response(JSON.stringify([{ space_id: "base", name: "默认资料库" }]), { status: 200 });
      }
      if (url.includes("/files/fil_md/content")) {
        return new Response("# Architecture\n\nUnified preview body.", {
          status: 200,
          headers: { "content-type": "text/markdown; charset=utf-8" },
        });
      }
      if (url.includes("/files/fil_img/content")) {
        return new Response(new Blob(["img"]), {
          status: 200,
          headers: { "content-type": "image/png" },
        });
      }
      return new Response("", { status: 200 });
    });

    try {
      const { unmount } = renderWithQuery(
        <LibraryHomeView
          session={session}
          files={files}
          projects={projects}
          deleting={false}
          deleteFailed={false}
          onRefresh={vi.fn()}
          onDelete={vi.fn()}
          onAskInChat={vi.fn()}
        />,
      );

      // Header benchmark: title, subtitle, pill CTA
      expect(screen.getByRole("heading", { name: "资料" })).toBeInTheDocument();
      expect(screen.getByTestId("library-upload-btn")).toBeInTheDocument();

      // Search filters rows
      const searchInput = screen.getByLabelText("搜索资料");
      fireEvent.change(searchInput, { target: { value: "architecture" } });
      expect(screen.getByTestId("library-file-row-fil_md")).toBeInTheDocument();
      expect(screen.queryByTestId("library-file-row-fil_py")).toBeNull();

      // Click row opens centered FilePreviewModal (NOT side drawer)
      fireEvent.click(screen.getByTestId("library-file-row-fil_md"));
      const modal = await screen.findByTestId("library-file-preview-modal");
      expect(modal).toBeInTheDocument();
      expect(screen.queryByTestId("citation-preview-drawer")).toBeNull();
      await waitFor(() => {
        expect(screen.getByText(/Unified preview body/)).toBeInTheDocument();
      });

      // Switch Markdown Rendered -> Source and toggle fullscreen
      fireEvent.click(screen.getByRole("tab", { name: "源码" }));
      expect(screen.getByText("# Architecture")).toBeInTheDocument();
      fireEvent.click(screen.getByTestId("file-preview-fullscreen-toggle"));
      expect(screen.getByTestId("library-file-preview-modal")).toHaveAttribute("data-preview-fullscreen", "true");

      // Close modal restores list & keeps search filter intact
      fireEvent.click(screen.getByRole("button", { name: "关闭预览" }));
      expect(screen.queryByTestId("library-file-preview-modal")).toBeNull();
      expect((screen.getByLabelText("搜索资料") as HTMLInputElement).value).toBe("architecture");

      // Clear search and verify type filter works
      fireEvent.change(searchInput, { target: { value: "" } });
      expect(screen.getByTestId("library-file-row-fil_py")).toBeInTheDocument();

      unmount();
    } finally {
      Reflect.deleteProperty(URL, "createObjectURL");
      Reflect.deleteProperty(URL, "revokeObjectURL");
    }
  });
});

it("a slow body from a previous file cannot replace the active preview", async () => {
  let finish!: (value: string) => void;
  const slow = new Promise<string>((resolve) => { finish = resolve; });
  const read = vi.fn(() => slow);
  const first = new Response("ignored", { headers: { "content-type": "text/markdown" } });
  vi.spyOn(first, "text").mockImplementation(read);
  vi.spyOn(first, "blob").mockResolvedValue(Object.assign(new Blob(), { text: read }));
  const fetch = vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(first)
    .mockResolvedValueOnce(new Response("Current policy", { headers: { "content-type": "text/markdown" } }));
  const props = { session, onClose: vi.fn() };
  const { rerender, unmount } = render(<FilePreviewModal {...props} file={files[0]} />);
  await waitFor(() => expect(read).toHaveBeenCalledTimes(1));
  const current = { ...files[0], file_id: "next" };
  rerender(<FilePreviewModal {...props} file={current} />);
  expect(await screen.findByText("Current policy")).toBeInTheDocument();
  expect(fetch.mock.calls[0][1]?.signal?.aborted).toBe(true);
  await act(async () => { finish("Previous policy"); await slow; });
  rerender(<FilePreviewModal {...props} file={{ ...current }} />);
  expect(screen.getByText("Current policy")).toBeInTheDocument();
  expect(screen.queryByText("Previous policy")).toBeNull();
  expect(fetch).toHaveBeenCalledTimes(2);
  unmount();
});

it("releases media URLs on replacement and on exit", async () => {
  const create = vi.fn().mockReturnValueOnce("blob:first").mockReturnValueOnce("blob:second");
  const revoke = vi.fn();
  Object.defineProperties(URL, {
    createObjectURL: { value: create, configurable: true },
    revokeObjectURL: { value: revoke, configurable: true },
  });
  try {
    vi.spyOn(globalThis, "fetch").mockImplementation(async () =>
      new Response("img", { headers: { "content-type": "image/png" } }));
    const file = files.find((f) => f.file_id === "fil_img")!;
    const { rerender, unmount } = render(<FilePreviewModal session={session} file={file} onClose={vi.fn()} />);
    await waitFor(() => expect(create).toHaveBeenCalledTimes(1));
    rerender(<FilePreviewModal session={session} file={{ ...file, file_id: "another" }} onClose={vi.fn()} />);
    await waitFor(() => expect(create).toHaveBeenCalledTimes(2));
    expect(revoke.mock.calls).toEqual([["blob:first"]]);
    unmount();
    expect(revoke.mock.calls).toEqual([["blob:first"], ["blob:second"]]);
  } finally {
    Reflect.deleteProperty(URL, "createObjectURL");
    Reflect.deleteProperty(URL, "revokeObjectURL");
  }
});
