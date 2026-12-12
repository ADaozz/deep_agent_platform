# Human Interaction & Command Palette (shadcn/ui Base UI)

## 1. Stack decision

- `apps/web/components.json` now uses the official **shadcn/ui `base-nova`** preset (Base UI, Lucide, Tailwind v4 CSS variables).
- No assistant-ui, CopilotKit, Tool UI, or other agent UI runtime is used.
- The existing Rare UI visual layer remains: Shadcn components inherit the same neutral palette, radius and font tokens.
- Installed and used: `questionnaire`, `field`, `input`, `input-group`, `textarea`, `input-otp`, `collapsible`, `alert-dialog`, `attachment`, `message-scroller`, `trace`, `item`, `button`, `badge`, `command`, `dialog`, `tooltip`, `kbd`, `toggle`, `checkbox`, `radio-group`, `switch`, `spinner`.

## 2. InteractionHost

`apps/web/src/components/interaction/InteractionHost.tsx` is the single dynamic renderer for `pending_interaction`:

| Backend event | Rendered interaction |
|---|---|
| `kind="approval"` | Per-item approval list with batch submit |
| `kind="human_input"` with choice/text fields | shadcn `Questionnaire` |
| `kind="human_input"` with textarea/secret/OTP/boolean | shadcn `Field` form composition |
| Submitted | Collapses to a one-line read-only `InteractionReceipt` |

Backend semantics are unchanged: approvals use `decide_tools`; human input uses `submit_human_input`. No new interaction protocol was invented.

### Approval behavior

- Every pending tool call is a separate `Item`, with a human-readable summary (`运行本地命令`, `修改工作区文件`, etc.) instead of the raw tool name.
- Batch calls support per-item `允许` / `拒绝`; the final `提交决定` sends one `decide_tools` command.
- Commands, high-risk actions and batch approval use `ModalHost.confirm` with the shared shadcn AlertDialog. Other individual decisions stay inline. Changing the requested operations discards stale confirmations.
- More than two calls collapse additional rows behind a `Collapsible` disclosure.
- The interaction collapses to `已允许 N 项操作...` after submission and the receipt survives run completion.

### Structured human input

- `Questionnaire` handles single/multi-select, freeform “Other”, multi-step progress and keyboard navigation.
- `Field` + `Input` / `Textarea` / `RadioGroup` / `Checkbox` / `Switch` / `InputOTP` handle non-questionnaire fields.
- Secret fields use the password Input Group and are **not** included in `values`. They are sent only to `POST /api/v1/runs/{run_id}/human-input` as a separate `secrets` object.
- The backend passes secrets only to `deep_agent_cli.submit_human_input(..., secrets=...)`, which writes them through `SecretStore`. Secrets never enter `run_commands`, chat messages, run events, audit metadata, or model context.
- `tests/integration/test_phase2_human_input.py` verifies the complete WAITING_INPUT → secure submission → COMPLETED path and scans PostgreSQL/audit for plaintext leakage.

## 3. Chat surface

- `MessageScroller` owns transcript anchoring, streamed-follow and scroll-to-end behavior.
- `Attachment` replaces the custom composer/message file chips.
- `Trace` exposes only persisted `ActivitySummaryUpdated` lines on demand; raw tool logs remain excluded.
- Rare UI `PromptBox`, `ModelPicker`, `StreamingResponse`, `AiStatus`, `WebSearch`, `GridReveal`, `VoiceNote`, `MatrixOrb` remain in the conversation surface.
- **Reasoning effort is wired end-to-end**: the PromptBox long-press level (`quick` / `think` / `deep`) is sent as `reasoning_effort`, persisted on `runtime.runs` (migration `0004_run_reasoning_effort`), mapped by `DeepAgentModelFactory` to the selected profile's `reasoning_efforts` (e.g. `minimal` / `medium` / `high`), and passed to `build_chat_model`. Models without reasoning levels ignore it; resumed turns reuse the stored level.

## 4. Command Palette

- Header order: `Deep Agent [Search] [Theme] [About]`; the old full-width search nav item is removed.
- Search icon: Lucide `Search`, 32×32px, 8px radius, 16px icon, transparent/secondary by default.
- Tooltip on hover/focus shows platform-specific `Ctrl K` / `⌘ K` using shadcn `Kbd`.
- Dialog is rendered through Base UI `Dialog` Portal, 640px desktop width, `calc(100vw - 32px)` responsive width, `min(520px, 70dvh)` max height, fixed 22vh top (8vh on small screens).
- Three-part layout: 56px search header with Esc hint; scrollable grouped results (快捷操作 / 最近对话 / 文件); fixed 36px keyboard footer.
- Overlay: 40% black + 2px blur; 150ms open / 100ms close; reduced-motion disables animation.
- `Ctrl/Cmd+K`, arrows, Enter and Escape are handled by the same palette instance. IME composition is ignored by the global shortcut listener; focus is restored to the opener on close.
