# Attention Management & Attachment Interaction Design (Phase 2)

## 1. Progressive Disclosure Levels

- **Level 0 (Default Main Surface)**: User message, streaming assistant answer, and deliverable `ArtifactCard`s.
- **Level 1 (Subtle Inline Status)**: Single-line deterministic `AIStatus` bar (`正在定位并阅读相关文件`, `已更新 2 个文件`, `正在并行处理 2 项子任务`). Collapses quietly once completed.
- **Level 2 (On-Demand Inspector)**: Right-side Artifact preview pane opens ONLY when the user clicks an artifact card (closed by default).
- **Level 3 (Developer / Audit)**: Strictly isolated to authorized audit endpoints; never transmitted over default chat SSE.

## 2. ChatGPT-Style Attachment Interaction

- **Entry Points**: `+` attachment button (Upload Local File / Select from Library), drag-and-drop onto composer, and clipboard image paste (`Ctrl+V`).
- **Compact Card Anatomy**: Icon or image thumbnail + filename + file type badge + upload status (`uploading`/`ready`/`error` with retry) + remove button.
- **Explicitly Hidden in Composer**: Internal object keys, storage paths, file UUIDs, chunk/embedding counts, backend parse logs.
- **Reference Transport**: Messages pass `attachment_ids` (`file_id`), never inline Base64 blobs.
- **Immediate Usability**: Uploaded files are materialized into `<sandbox_workspace>/files/` before the Agent run begins so Excel, Word, PDF, and image files are readable immediately even before asynchronous RAG indexing (Phase 4).

## 3. HITL Approval, Theme & Programmatic Modal API (`AGENTS.md` §4)

- **Tool approval is inline by default**: when a run enters `WAITING_APPROVAL`, the pending operations and per-item `允许` / `拒绝` actions expand directly inside the active-run surface. Every `允许` requires a second `AlertDialog` confirmation; after submission the card collapses to a one-line receipt.
- **Dialog-like UIs remain programmatic**: Human Input, Library File Picker, Theme Selector, About, and the global Command Palette use shadcn/Base UI Portal + focus management. Human Input uses the unified `InteractionHost` rather than a bespoke modal.
- **Theme switching**: the sidebar uses the official Rare UI `Toggle theme` button (half-circle brightness icon) for a one-click light/dark switch. About → 外观 opens the official `ThemeSelector` with preview cards. `ThemeProvider` applies `html.dark`, persists the choice in `localStorage`, and the Tailwind `dark:` variant is class-based so every component follows the same palette. Surface colors are fixed: light chat `#ebebeb` / sidebar `#ffffff`; dark chat `#121212` / sidebar `#000000`.
- **Chat surface geometry**: the chat area is a `rounded-[45px]` card with `corner-shape: squircle`, inset by an 8px frame gutter. The menu is a `rounded-[23px]` card, `360px` wide at the 1280px reference viewport; with the 8px frame and 8px gap this yields the same `360 : 896` menu/chat ratio as the Rare UI docs page. The sidebar and chat area are separated by color only — no `border-r` divider.
- **Elevation visibility**: interactive surfaces must keep a visible boundary in both themes. `PromptBox` uses a paired border + two-layer shadow (light and dark variants), attachment cards use a subtle shadow, and dialogs use `shadow-2xl` plus a hairline ring; do not rely on a near-invisible 4%-opacity shadow alone.
- **Native dark support**: all Rare UI components, Streamdown, attachment cards, approval panels, artifact inspector, and modal surfaces must use paired light/dark tokens; no component may rely on the OS media query alone.
