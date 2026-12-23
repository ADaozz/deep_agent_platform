import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ModalHostProvider } from "@/components/modal/ModalHost";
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
    owner_principal_id: "usr_1",
    participated: true,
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
    owner_principal_id: "usr_2",
    participated: true,
    filename: "pipeline.py",
    content_type: "text/x-python",
    size_bytes: 512,
    source: "upload",
    project_id: null,
    created_at: "2026-12-15T09:00:00Z",
  },
  {
    file_id: "fil_img",
    workspace_id: "ws_1",
    owner_principal_id: "usr_2",
    participated: false,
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

    const onAddToConversation = vi.fn();
    const onAddToGroup = vi.fn();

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
          onAddToConversation={onAddToConversation}
          onAddToGroup={onAddToGroup}
        />,
      );

      // Header benchmark: title, subtitle, pill CTA
      expect(screen.getByRole("heading", { name: "资料" })).toBeInTheDocument();
      expect(screen.getByTestId("library-upload-btn")).toBeInTheDocument();

      // KnowledgePanel ("默认资料库（自动检索）" / "新建资料集") is removed
      expect(screen.queryByText("默认资料库（自动检索）")).toBeNull();
      expect(screen.queryByText("新建资料集")).toBeNull();

      // Source filter has exactly: 全部, 我参与的, 我上传的
      fireEvent.click(screen.getByLabelText("按来源或项目筛选资料"));
      expect(screen.getByRole("option", { name: "全部" })).toBeInTheDocument();
      expect(screen.getByRole("option", { name: "我参与的" })).toBeInTheDocument();
      expect(screen.getByRole("option", { name: "我上传的" })).toBeInTheDocument();
      expect(screen.queryByRole("option", { name: "手动上传" })).toBeNull();

      // Filter by 我参与的 -> fil_md & fil_py visible, fil_img hidden
      fireEvent.click(screen.getByRole("option", { name: "我参与的" }));
      expect(screen.getByTestId("library-file-row-fil_md")).toBeInTheDocument();
      expect(screen.getByTestId("library-file-row-fil_py")).toBeInTheDocument();
      expect(screen.queryByTestId("library-file-row-fil_img")).toBeNull();

      // Filter by 我上传的 -> only fil_md visible
      fireEvent.click(screen.getByLabelText("按来源或项目筛选资料"));
      fireEvent.click(screen.getByRole("option", { name: "我上传的" }));
      expect(screen.getByTestId("library-file-row-fil_md")).toBeInTheDocument();
      expect(screen.queryByTestId("library-file-row-fil_py")).toBeNull();

      // Reset to 全部
      fireEvent.click(screen.getByLabelText("按来源或项目筛选资料"));
      fireEvent.click(screen.getByRole("option", { name: "全部" }));

      // More file actions include 添加到对话 and 添加到群聊
      const moreButtons = screen.getAllByRole("button", { name: "更多文件操作" });
      fireEvent.click(moreButtons[0]);
      fireEvent.click(screen.getByRole("menuitem", { name: "添加到对话" }));
      expect(onAddToConversation).toHaveBeenCalledWith(files[0]);

      fireEvent.click(moreButtons[0]);
      fireEvent.click(screen.getByRole("menuitem", { name: "添加到群聊" }));
      expect(onAddToGroup).toHaveBeenCalledWith(files[0]);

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
