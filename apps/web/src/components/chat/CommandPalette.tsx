"use client";

import { Bot, FileText, FolderKanban, FolderOpen, Info, MessageSquarePlus, MoonStar, Settings, Users, Workflow } from "lucide-react";
import React from "react";

import {
  Command,
  CommandDialog,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
  CommandSeparator,
} from "@/components/ui/command";
import { Kbd, KbdGroup } from "@/components/ui/kbd";
import type { ConversationItem, LibraryFile } from "@/lib/api";

export function CommandPalette({
  open,
  onOpenChange,
  conversations,
  files = [],
  loading = false,
  error,
  onNewChat,
  onNewProject,
  onNewGroup,
  onSaveConversationWorkflow,
  onCreateWorkflowPrompt,
  onOpenLibrary,
  onOpenSettings,
  onToggleTheme,
  onAbout,
  onSelectConversation,
  onSelectFile,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  conversations: ConversationItem[];
  files?: LibraryFile[];
  loading?: boolean;
  error?: string | null;
  onNewChat: () => void;
  onNewProject?: () => void;
  onNewGroup?: () => void;
  onSaveConversationWorkflow?: () => void;
  onCreateWorkflowPrompt?: () => void;
  onOpenLibrary: () => void;
  onOpenSettings?: () => void;
  onToggleTheme: () => void;
  onAbout: () => void;
  onSelectConversation: (conversation: ConversationItem) => void;
  onSelectFile: (file: LibraryFile) => void;
}) {
  const run = (action: () => void) => {
    onOpenChange(false);
    action();
  };

  return (
    <CommandDialog
      open={open}
      onOpenChange={onOpenChange}
      title="命令面板"
      description="搜索对话或执行操作"
      className="max-h-[min(520px,70dvh)] w-[calc(100vw-32px)] max-w-[640px] p-0 sm:max-w-[640px] max-sm:top-[8vh]"
    >
      <Command className="flex max-h-[inherit] w-full flex-col gap-0 rounded-[16px] p-0">
        <CommandInput placeholder="搜索对话、文件或执行命令..." />
        <CommandList className="min-h-0 flex-1 overflow-y-auto p-2">
          <CommandEmpty>没有匹配结果</CommandEmpty>
          <CommandGroup heading="快捷操作">
            <CommandItem className="h-10 px-3 text-sm [&_svg:not([class*='size-'])]:size-[18px]" onSelect={() => run(onNewChat)}>
              <MessageSquarePlus />
              新建对话
            </CommandItem>
            {onNewProject && (
              <CommandItem className="h-10 px-3 text-sm [&_svg:not([class*='size-'])]:size-[18px]" onSelect={() => run(onNewProject)}>
                <FolderKanban />
                新建项目
              </CommandItem>
            )}
            {onNewGroup && (
              <CommandItem className="h-10 px-3 text-sm [&_svg:not([class*='size-'])]:size-[18px]" onSelect={() => run(onNewGroup)}>
                <Users />
                新建协作群组
              </CommandItem>
            )}
            {onSaveConversationWorkflow && (
              <CommandItem className="h-10 px-3 text-sm [&_svg:not([class*='size-'])]:size-[18px]" onSelect={() => run(onSaveConversationWorkflow)}>
                <Workflow />
                从当前对话保存为工作流
              </CommandItem>
            )}
            {onCreateWorkflowPrompt && (
              <CommandItem className="h-10 px-3 text-sm [&_svg:not([class*='size-'])]:size-[18px]" onSelect={() => run(onCreateWorkflowPrompt)}>
                <Workflow />
                创建自动化流程
              </CommandItem>
            )}
            <CommandItem className="h-10 px-3 text-sm [&_svg:not([class*='size-'])]:size-[18px]" onSelect={() => run(onOpenLibrary)}>
              <FolderOpen />
              文件库
            </CommandItem>
            {onOpenSettings && (
              <CommandItem className="h-10 px-3 text-sm [&_svg:not([class*='size-'])]:size-[18px]" onSelect={() => run(onOpenSettings)}>
                <Settings />
                设置
              </CommandItem>
            )}
            <CommandItem className="h-10 px-3 text-sm [&_svg:not([class*='size-'])]:size-[18px]" onSelect={() => run(onToggleTheme)}>
              <MoonStar />
              切换主题
            </CommandItem>
            <CommandItem className="h-10 px-3 text-sm [&_svg:not([class*='size-'])]:size-[18px]" onSelect={() => run(onAbout)}>
              <Info />
              关于平台
            </CommandItem>
          </CommandGroup>
          {loading && (
            <p className="px-3 py-4 text-center text-sm text-muted-foreground">正在加载对话…</p>
          )}
          {error && (
            <p className="px-3 py-4 text-center text-sm text-destructive">无法加载对话</p>
          )}
          {!loading && !error && conversations.length > 0 && (
            <>
              <CommandSeparator />
              <CommandGroup heading="最近对话">
                {conversations.map((conversation) => (
                  <CommandItem
                    key={conversation.conversation_id}
                    value={`${conversation.title} ${conversation.conversation_id}`}
                    className="h-10 px-3 text-sm [&_svg:not([class*='size-'])]:size-[18px]"
                    onSelect={() => run(() => onSelectConversation(conversation))}
                  >
                    {conversation.manager_kind === "group_agent" ? <Bot /> : <MessageSquarePlus />}
                    <span className="truncate">{conversation.title}</span>
                  </CommandItem>
                ))}
              </CommandGroup>
            </>
          )}
          {!loading && !error && files.length > 0 && (
            <>
              <CommandSeparator />
              <CommandGroup heading="文件">
                {files.map((file) => (
                  <CommandItem
                    key={file.file_id}
                    value={`${file.filename} ${file.file_id}`}
                    className="h-10 px-3 text-sm [&_svg:not([class*='size-'])]:size-[18px]"
                    onSelect={() => run(() => onSelectFile(file))}
                  >
                    <FileText />
                    <span className="truncate">{file.filename}</span>
                  </CommandItem>
                ))}
              </CommandGroup>
            </>
          )}
        </CommandList>
        <div className="flex h-9 shrink-0 items-center gap-4 border-t border-border px-4 text-xs text-muted-foreground">
          <span className="flex items-center gap-1">
            <KbdGroup>
              <Kbd>↑</Kbd>
              <Kbd>↓</Kbd>
            </KbdGroup>
            导航
          </span>
          <span className="flex items-center gap-1">
            <Kbd>↵</Kbd>
            打开
          </span>
          <span className="flex items-center gap-1">
            <Kbd>Esc</Kbd>
            关闭
          </span>
        </div>
      </Command>
    </CommandDialog>
  );
}
