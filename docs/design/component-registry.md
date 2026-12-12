# Frontend Component Registry (Phase 2)

| Component | Source | License | Usage | Dependencies | Customization | Accessibility & Tests |
|---|---|---|---|---|---|---|
| `PromptBox` | Rare UI (`swamimalode07/rare-ui` `components/ui/prompt-box.tsx`) | MIT + Commons Clause (Attribution required) | Main chat input with effort/send/stop morphing | `motion`, `lucide-react` | Composed with ChatGPT-style attachment tray, `+` menu, drag-drop, clipboard paste, and ModelPicker slot | Keyboard `Enter` submit, `Shift+Enter` newline, `prefers-reduced-motion`, Vitest tests |
| `StreamingResponse` | Rare UI (`swamimalode07/rare-ui` `components/ui/streaming-response.tsx`) | MIT + Commons Clause (Attribution required) | Assistant streaming & completed answer surface | `motion`, `lucide-react`, `streamdown` | Integrated with `Streamdown` for GFM tables and copy/retry actions; streaming uses `status="streaming"`, persisted history uses `status="done"` | Semantic landmarks, copy feedback, Vitest tests |
| `ModelPicker` | Rare UI (`swamimalode07/rare-ui` `components/ui/model-picker.tsx`) | MIT + Commons Clause (Attribution required) | Compact model profile switcher inside PromptBox footer | `motion`, `lucide-react` | Bound to `/api/v1/models` profiles | ARIA listbox/menu semantics, keyboard navigation |
| `AIStatus` | Rare UI (`swamimalode07/rare-ui` `components/ui/ai-status.tsx`) | MIT + Commons Clause (Attribution required) | Level 1 single-line deterministic execution summary pill | `motion`, `react-use-measure` | Displays only `ActivitySummaryUpdated.summary` + Pause/Cancel controls; never displays raw logs | `aria-live="polite"`, Vitest tests |
| `Streamdown` | Vercel `streamdown` npm | Apache-2.0 | Streaming-safe Markdown rendering with incomplete-block recovery | `streamdown` | Configured with Tailwind v4 `@source`; used for GFM tables | Safe link rendering |
| `ThemeSelector` | Rare UI (`components/ui/theme-selector.tsx`) | MIT + Commons Clause (Attribution required) | About → 外观; preview-based light/dark selection | React only | Controlled by `ThemeProvider` (`html.dark` + `localStorage`); sidebar uses the official one-click `Toggle theme` button | Keyboard radiogroup, visible focus ring, 2 official preview cards |
| `GridReveal` | Rare UI (`components/ui/grid-reveal.tsx`) | MIT + Commons Clause (Attribution required) | Image artifact preview loading state; reveals the real image | `motion` | Used in `ArtifactInspector` for `image/*` with 4:3 frame | Canvas with `role="img"` and alt label |
| `WebSearch` | Rare UI (`components/ui/web-search.tsx`) | MIT + Commons Clause (Attribution required) | Cited web sources under assistant answers | `motion` | Sources extracted from real Markdown links by `lib/citations.ts`; collapsed by default | Link previews, `aria-expanded`, external-link safety |
| `VoiceNote` | Rare UI (`components/ui/voice-note.tsx`) | MIT + Commons Clause (Attribution required) | Playback for recorded voice attachments in user messages | `motion` | `VoiceRecorderButton` records via MediaRecorder and uploads through the normal Library path | Scrubbable slider, keyboard seek, reduced-motion support |
| `MatrixOrb` | Rare UI (`components/ui/matrix-orb.tsx`) | MIT + Commons Clause (Attribution required) | Listening indicator while recording a voice note | none (canvas) | Compact 22px orb in `VoiceRecorderButton` | Canvas is decorative; timer is the accessible live value |
| `FluidOrb` | Rare UI (`components/ui/fluid-orb.tsx`) | MIT + Commons Clause (Attribution required) | Empty-conversation hero accent | none (WebGL) | 92px indigo orb; degrades when WebGL is unavailable | `aria-hidden` decorative canvas |
| `InteractionHost` | Platform UI (`src/components/interaction/InteractionHost.tsx`) + shadcn/ui Base UI | MIT (Internal) / shadcn MIT | Single dynamic HITL renderer for approval and human-input events | shadcn `Item`, `Button`, `AlertDialog`, `Collapsible`, `Questionnaire`, `Field`, `InputGroup`, `InputOTP` | Per-item approval decisions, second confirmation, inline receipt, structured human input, isolated secrets | `role="group"`, busy/error states, focus management, Vitest tests |
| `Questionnaire` | shadcn/ui Base UI (`@shadcn/react` primitive) | MIT | Multi-step single/multi-select and freeform clarification prompts | `@shadcn/react`, `@base-ui/react` | Adapted to deep_agent_cli field schema (`single_select`, `multi_select`, `text`, `allowsCustomText`) | Native fieldset/radio/checkbox semantics, keyboard shortcuts, focus management |
| `MessageScroller` | shadcn/ui Base UI (`@shadcn/react/message-scroller`) | MIT | Transcript anchoring and scroll-to-end behavior | `@shadcn/react` | Replaces the hand-rolled overflow container | Auto-scroll, scroll anchor, keyboard-accessible scroll button |
| `Trace` | shadcn/ui Base UI | MIT | On-demand execution summary disclosure | shadcn `Collapsible` | Reads only `ActivitySummaryUpdated`; raw tool logs remain excluded | `Collapsible` keyboard semantics |
| `Attachment` | shadcn/ui Base UI | MIT | Composer and user-message file attachments | `@base-ui/react` | Replaces custom attachment chips; keeps retry/remove and never exposes storage IDs | File name/status accessible names, error state |
| `CommandPalette` | shadcn/ui Base UI `Command` + `Dialog` + `Kbd` + `Tooltip` | MIT | Global search / command palette from header search button and `Ctrl/Cmd+K` | `cmdk`, `@base-ui/react` | Groups 快捷操作 / 最近对话 / 文件; 640px panel, fixed 22vh top, internal scroll, fixed footer | Portal, focus restoration, Esc/arrow/Enter, IME guard, loading/empty/error states |
| `ModalHost` | Platform UI (`src/components/modal/ModalHost.tsx`) | MIT (Internal) | Programmatic Promise-based modal API (`AGENTS.md` §4) | React Context, `lucide-react` | Unified lifecycle for Library Picker, Theme Selector, and About dialogs | Focus trap, `Escape` cancel, `role="dialog"`, `aria-modal="true"`, Vitest tests |

> Attribution Notice: Rare UI (`https://www.rareui.com`) is credited visibly in the application About modal and repository README.
| `InteractionHost` | shadcn/ui base-nova + platform | MIT primitives | Inline human input and per-item decisions | Questionnaire, Field, Input Group, Input OTP, Item, Collapsible | Separate secrets payload and compact receipt | Vitest covers custom answers, secret separation, batch expansion and decisions |
| `ModalHost.confirm` | shadcn/ui base-nova | MIT primitives | Deletion and high-risk confirmation | Base UI AlertDialog | Promise result, abort on stale approval, bounded height | Alert title/description, keyboard dismissal, Vitest and Chromium |
| `AttachmentTray` | shadcn/ui base-nova | MIT primitives | Composer file references | Attachment, AbortController | Truncate long filenames, retry or cancel | Accessible labels, Vitest and Chromium |

## 对话图谱与分支

| 能力 | 组件与许可证 | 验证 |
|---|---|---|
| 分支导航、命名和引用 | 复用 ModalHost、Button、Input、Checkbox、Dialog 和 Lucide。宽图谱沿用 ModalHost 的关闭和返回值管理 | Chromium 创建、改名、归档、恢复、比较、回看来源 |
| 完整图谱 | [React Flow UI](https://reactflow.dev/ui) 的画布、默认节点、BaseEdge、Controls、Background。@xyflow/react 12.12.1，MIT，保留画布署名 | 点击节点切换，真实响应式布局和深浅色 |
| 自动布局 | [ELK 示例](https://reactflow.dev/examples/layout/elkjs)，elkjs 0.11.1，EPL-2.0。按需加载，复用布局输出的折点 | Vitest 验证共享节点、引用和路径，浏览器复核跨层连线 |

对话只在显式请求图谱时加载画布。Skill 包没有定义界面组件的入口。工作流编辑器及其节点状态不在本轮验收范围。
