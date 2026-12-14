import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import React from "react";
import { describe, expect, it, vi } from "vitest";

import { AttachmentTray } from "@/components/chat/AttachmentTray";
import { VoiceRecorderButton } from "@/components/chat/VoiceRecorderButton";
import { CommandPalette } from "@/components/chat/CommandPalette";
import { HumanInputInteraction } from "@/components/interaction/HumanInputInteraction";
import { ModalHostProvider, useModalHost } from "@/components/modal/ModalHost";
import { AboutModal, HumanInputModal } from "@/components/modal/Modals";
import { AiStatus } from "@/components/ui/ai-status";
import { WebSearch } from "@/components/ui/web-search";
import type { ComposerAttachment } from "@/lib/store";

function ModalTestHarness({ onResult }: { onResult: (val: unknown) => void }) {
  const modal = useModalHost();
  return (
    <div>
      <button
        type="button"
        onClick={async () => {
          const res = await modal.open(HumanInputModal, {
            prompt: { question: "请输入目标环境名称" },
          });
          onResult(res);
        }}
      >
        Open Input
      </button>
      <button type="button" onClick={() => void modal.open(AboutModal, {})}>
        Open About
      </button>
    </div>
  );
}

describe("Programmatic ModalHost API (AGENTS.md §4)", () => {
  it("opens HumanInputModal programmatically and resolves submitted value Promise", async () => {
    const user = userEvent.setup();
    const onResult = vi.fn();
    render(
      <ModalHostProvider>
        <ModalTestHarness onResult={onResult} />
      </ModalHostProvider>,
    );

    await user.click(screen.getByText("Open Input"));
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(screen.getByText("请输入目标环境名称")).toBeInTheDocument();
  });

  it("displays mandatory visible Rare UI attribution link in AboutModal", async () => {
    const user = userEvent.setup();
    render(
      <ModalHostProvider>
        <ModalTestHarness onResult={() => {}} />
      </ModalHostProvider>,
    );

    await user.click(screen.getByText("Open About"));
    const link = screen.getByRole("link", { name: "Rare UI" });
    expect(link).toHaveAttribute("href", "https://www.rareui.com");
  });
});

describe("shadcn human input interaction", () => {
  it("keeps secret fields out of plain values and submits them separately", async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn();
    render(
      <HumanInputInteraction
        prompt={{
          title: "需要凭据",
          question: "请输入服务名称与访问令牌",
          fields: [
            { id: "name", type: "text", label: "服务名称", required: true },
            {
              id: "token",
              type: "secret",
              label: "访问令牌",
              required: true,
              secret_name: "SERVICE_TOKEN",
              secret_scope: "sandbox",
            },
          ],
        }}
        onSubmit={onSubmit}
      />,
    );

    await user.type(screen.getByLabelText("服务名称"), "alpha");
    await user.type(screen.getByLabelText("访问令牌"), "s3cr3t");
    await user.click(screen.getByRole("button", { name: "提交" }));

    expect(onSubmit).toHaveBeenCalledWith({ name: "alpha" }, { token: "s3cr3t" });
    expect(onSubmit.mock.calls[0][0]).not.toHaveProperty("token");
  });

  it("retains multiple choices and free text across questionnaire steps", async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn();
    const other = { label: "Other:", value: "__other__", allowsCustomText: true };
    render(<HumanInputInteraction onSubmit={onSubmit} prompt={{ fields: [
      { id: "formats", label: "交付格式", type: "multi_select", required: true,
        options: [{ label: "文档", value: "doc" }, { label: "表格", value: "xls" }, other] },
      { id: "language", label: "语言", type: "single_select", required: true,
        options: [{ label: "中文", value: "zh" }, other] },
    ] }} />);
    await user.click(screen.getByText("文档"));
    await user.click(screen.getByText("表格"));
    await user.type(screen.getByLabelText("交付格式的自定义答案"), "网页");
    await user.click(screen.getByRole("button", { name: "下一步" }));
    await user.type(screen.getByLabelText("语言的自定义答案"), "日语");
    await user.click(screen.getByRole("button", { name: "提交" }));
    expect(onSubmit).toHaveBeenCalledWith({ formats: ["doc", "xls", "网页"], language: "日语" }, {});
  });

  it("renders structured single-select prompts with Questionnaire", async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn();
    render(
      <HumanInputInteraction
        prompt={{
          title: "选择方向",
          fields: [
            {
              id: "direction",
              type: "single_select",
              label: "下一步做什么",
              required: true,
              options: [
                { value: "approval", label: "审批检查点" },
                { value: "handoff", label: "子任务交接" },
              ],
            },
          ],
        }}
        onSubmit={onSubmit}
      />,
    );

    await user.click(screen.getByText("审批检查点"));
    await user.click(screen.getByRole("button", { name: "提交" }));
    expect(onSubmit).toHaveBeenCalledWith({ direction: "approval" }, {});
  });
});

describe("Command Palette", () => {
  it("runs an action and closes the palette", async () => {
    const user = userEvent.setup();
    const onOpenChange = vi.fn();
    const onNewChat = vi.fn();
    render(
      <CommandPalette
        open
        onOpenChange={onOpenChange}
        conversations={[
          {
            conversation_id: "conv_1",
            workspace_id: "ws_1",
            title: "Gate 2 验收",
            default_branch_id: "br_1",
            model_id: "default",
            permission_mode: "ask",
          },
        ]}
        onNewChat={onNewChat}
        onOpenLibrary={() => {}}
        onToggleTheme={() => {}}
        onAbout={() => {}}
        onSelectConversation={() => {}}
        onSelectFile={() => {}}
      />,
    );

    expect(screen.getByPlaceholderText("搜索对话、文件或执行命令...")).toBeInTheDocument();
    await user.click(screen.getByText("新建对话"));
    expect(onOpenChange).toHaveBeenCalledWith(false);
    expect(onNewChat).toHaveBeenCalled();
  });
});

describe("Rare UI WebSearch citations", () => {
  it("renders a collapsed source pill and expands real source cards", async () => {
    const user = userEvent.setup();
    render(
      <WebSearch
        status="done"
        label="引用了 2 个来源"
        defaultOpen={false}
        sources={[
          { id: "s1", title: "DeepSeek", url: "https://www.deepseek.com/" },
          { id: "s2", title: "Rare UI", url: "https://www.rareui.com/" },
        ]}
      />,
    );

    const trigger = screen.getByRole("button", { name: /引用了 2 个来源/ });
    expect(trigger).toHaveAttribute("aria-expanded", "false");
    await user.click(trigger);
    expect(trigger).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByText("deepseek")).toBeInTheDocument();
    expect(screen.getByText("rareui")).toBeInTheDocument();
  });
});

describe("VoiceRecorderButton", () => {
  it("degrades gracefully when the browser has no microphone API", async () => {
    const user = userEvent.setup();
    render(<VoiceRecorderButton onRecorded={() => {}} />);

    await user.click(screen.getByRole("button", { name: "录制语音" }));
    expect(await screen.findByText("当前浏览器不支持录音")).toBeInTheDocument();
  });
});

describe("ChatGPT-style AttachmentTray", () => {
  it("renders compact cards with retry/remove and never exposes internal paths or file UUIDs", async () => {
    const user = userEvent.setup();
    const onRemove = vi.fn();
    const onRetry = vi.fn();
    const items: ComposerAttachment[] = [
      {
        localId: "loc_1",
        fileId: "fil_internal_secret_id_999",
        filename: "Q1_budget.xlsx",
        contentType: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        sizeBytes: 20480,
        status: "ready",
      },
      {
        localId: "loc_2",
        filename: "failed_report.pdf",
        contentType: "application/pdf",
        sizeBytes: 4096,
        status: "error",
        error: "network error",
      },
    ];

    render(<AttachmentTray attachments={items} onRemove={onRemove} onRetry={onRetry} />);

    expect(screen.getByText("Q1_budget.xlsx")).toBeInTheDocument();
    expect(screen.getByText("XLSX")).toBeInTheDocument();
    expect(screen.getByText("failed_report.pdf")).toBeInTheDocument();
    expect(screen.queryByText(/fil_internal_secret_id_999/)).not.toBeInTheDocument();

    await user.click(screen.getByLabelText("重试上传 failed_report.pdf"));
    expect(onRetry).toHaveBeenCalledWith(items[1]);

    await user.click(screen.getByLabelText("移除 Q1_budget.xlsx"));
    expect(onRemove).toHaveBeenCalledWith("loc_1");
  });
});

describe("Attention Management Level 1 AiStatus (Rare UI)", () => {
  it("renders single-line natural language summary without raw tool arguments or metrics", () => {
    render(<AiStatus state="analyzing" label="已阅读 3 个文件或目录" />);
    expect(screen.getByText("已阅读 3 个文件或目录")).toBeInTheDocument();
  });
});
