# Frontend Component & Ecosystem Research

## 1. Component Library Evaluation

| Library | URL / Repo | License | Distribution Model | Candidate surface (see verification scope below) | Gaps / Constraints |
|---|---|---|---|---|---|
| **Rare UI** | `rareui.com` / `github.com/swamimalode07/rare-ui` | **MIT + Commons Clause + Mandatory Attribution** | Copy-paste via `npx shadcn@latest add swamimalode07/rare-ui/{name}` | AI Kit: `AI Prompt Box` (effort charge send/stop), `Streaming Response` (copy, retry, feedback, expandable citations), `Model Picker`, `Inline AI Status`. Built on Next.js, Tailwind CSS, `motion` with `prefers-reduced-motion`. | Requires visible attribution link to `rareui.com` (footer/about/README). Does NOT include ChatGPT-style multi-file attachment tray, Library picker, or Conversation DAG graph — those will be composed on top of Rare UI + shadcn/ui. |
| **Vercel AI Elements** | `elements.ai-sdk.dev` | **Apache-2.0** | Copy-paste via shadcn CLI registry | Built on `shadcn/ui` + `@xyflow/react`: `Canvas`, `Node` (`NodeHeader`, `NodeTitle`, `NodeDescription`, `NodeContent`, `NodeFooter`), `Edge.Animated`, `Edge.Temporary`, `Connection`, `Controls`, `Panel`, `Toolbar`. | UI primitives only; must NOT pull in Vercel AI SDK backend runtime (our runtime is Python `deep_agent_cli`). |
| **React Flow / XYFlow UI** | `reactflow.dev` / `reactflow.dev/ui` | **MIT** | `@xyflow/react` npm + copy-paste via `npx shadcn@latest add https://ui.reactflow.dev/{name}` | `BaseNode`, `BaseNodeHeader`, `NodeStatusIndicator` (`initial`, `loading`, `success`, `error`; `border`/`overlay` variants), `DataEdge`, `AnimatedSvgEdge`. | Workflow execution state, undo/redo history, and DSL validation must be managed in Zustand + platform contracts. |
| **shadcn/ui** | `ui.shadcn.com` | **MIT** | Copy-paste via shadcn CLI | Project preset base-nova uses Base UI for Dialog, Drawer, Popover, Command (Cmd+K), DropdownMenu, Tabs, Tooltip, Sheet, Badge, Button, Input. | Styling must be unified via platform Design Tokens. |
| **Streamdown** | `streamdown.ai` / `npm: streamdown` | **Apache-2.0** | npm (`streamdown`, `@streamdown/code`, `@streamdown/math`, `@streamdown/mermaid`, `@streamdown/cjk`) | Streaming-safe Markdown renderer with `remend` incomplete-block recovery, GFM tables, Shiki code highlighting, KaTeX math, Mermaid, CJK formatting, link safety modals. | Requires Tailwind v4 `@source "../node_modules/streamdown/dist/*.js"`. |
| **ELK.js** | `eclipse.dev/elk` / `npm: elkjs` | **EPL-2.0 OR GPL-3.0-or-later** | npm (`elkjs`) | Deterministic hierarchical DAG auto-layout (`layered` algorithm) for both Conversation Graph and Workflow Studio. | Run layout in a Web Worker for large graphs (100+ nodes) to avoid main-thread jank. |
| **Motion** | `motion.dev` / `npm: motion` | **MIT** | npm (`motion`) | Smooth, interruptible micro-interactions; required by Rare UI. | Enforce `prefers-reduced-motion` and forbid simultaneous animations across all workflow nodes. |
| **TipTap / Monaco / PDF.js / TanStack** | Standard open-source packages | **MIT / Apache-2.0** | npm | Rich text editing (TipTap), Code/Diff preview (Monaco), PDF preview (PDF.js), Server state (TanStack Query), Data tables (TanStack Table). | Lazy-load Monaco and PDF.js via dynamic imports to protect initial page load performance. |

---

## 2. License Compliance Notes

1. **Rare UI Attribution**: Include a visible attribution link to `https://www.rareui.com` in the application About/Credits modal and repository `README.md`.
2. **Apache-2.0 Notice**: Preserve copyright notices for Vercel AI Elements and Streamdown in `THIRD_PARTY_NOTICES.md`.
3. **EPL-2.0 (`elkjs`)**: Planned as an unmodified npm dependency. Verify notices before distribution.

---

## 3. Competitive Interaction Takeaways (Adopted vs. Rejected)

| Reference | Adopted Patterns | Explicitly Rejected |
|---|---|---|
| **ChatGPT Web / Work** | Clean linear chat default; `+` attachment menu, drag-and-drop, clipboard image paste, compact file cards; Global Memory toggle & management UI. | Hiding branching behind linear "edit & regenerate" without graph navigation or merge. |
| **Claude Cowork / Artifacts** | Dedicated right-side Artifact preview pane on demand; deliverable-first presentation. | Exposing raw tool JSON by default in the main message stream. |
| **Cursor** | Keyboard-first command palette, diff review, scoped context pills (`@files`, `@knowledge`). | Full Web IDE chrome in the default workspace. |
| **Linear** | Restrained typography, low visual noise, progressive disclosure, strict information hierarchy. | Enterprise admin dashboard clutter, dense KPI card walls. |
| **Flowith / n8n / Dify** | Visual DAG exploration, node status badges, inspector drawer on node click. | Infinite canvas mandatory for reading chat; hundreds of redundant format-specific nodes; Dify backend lock-in. |

## 当前核验边界

- [Rare UI 许可](https://github.com/swamimalode07/rare-ui/blob/main/LICENSE)和在库 PromptBox、ModelPicker、StreamingResponse 已核对。保留可见署名。商用分发前复核 Commons Clause 限制。动效参考 [Motion 无障碍说明](https://motion.dev/docs/react-accessibility)，按减少动态效果偏好测试。
- [shadcn/ui 目录](https://ui.shadcn.com/docs/components)配合仓库 components.json 及已安装源码核验。base-nova/confirmation.json 请求返回 404，采用 Item、Button、Collapsible 和 AlertDialog 组合。未安装独立 Confirmation，也未引入另一套底层实现。审批、问卷、自定义回答和敏感输入见交互测试。
- [AI Elements Node 源码](https://github.com/vercel/ai-elements/blob/main/packages/elements/src/node.tsx)引用 @xyflow/react 和仓库内部 shadcn 别名，接入前需映射本地组件。[React Flow](https://reactflow.dev/ui)需保留键盘导航、可读节点标签与 ariaLabelConfig。[Pro 模板](https://reactflow.dev/pro/content)需单独确认许可，不能将核心 MIT 许可外推到模板。[elkjs](https://github.com/kieler/elkjs) 0.12.2 按 npm 声明记录双许可。画布、自动布局和工作流模板均未在此阶段安装验收。
