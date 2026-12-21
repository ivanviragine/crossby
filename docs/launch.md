# Launch options

`crossby launch` runs any supported tool with one unified set of flags. Ordinary
autonomy options may degrade when a tool lacks an exact equivalent; native plan
mode is stricter and fails before launch when Crossby cannot guarantee it.

## Grok Build and legacy Cursor

Interactive usage is separate from launch/resume. See the [accounting coverage
matrix](interactive-usage.md) for exact-session readers, terminal-summary support,
and sources that remain unavailable.

If you used the unified CLI through `cursor` in Crossby 0.79.0, change that tool
selection to `grok` in commands, configuration, or recipes. Keep `cursor` for
legacy Cursor. Each tool keeps its own model IDs and native session history.

Use `crossby launch --tool grok` for Grok Build and `crossby launch --tool cursor`
for legacy Cursor. Crossby identifies the installed products even when they
share the `agent` or `cursor-agent` command name. The unified launch and managed-session
behavior was verified on Grok Build 2.0.9. [Grok Build migration guide](https://docs.grok.com/build/whats-new)

- `crossby launch --tool grok --plan` starts Grok Build in native Plan mode.
  For Grok Build, use `--plan` on its own. The approval combinations in the
  legacy Cursor row of the [Plan guide](plan-mode.md#interactive-planning-and-approvals)
  apply to the legacy binary.
- `crossby launch --tool grok --resume <session-id>` reopens a Grok Build session.
  See [session handoff](handoff.md) for using its transcript with another tool.
- Specify `--model` to apply `--effort` with Grok Build. Crossby passes the tier
  as `reasoning_effort` in the model selector, and Grok Build checks the setting
  against the model's available values. Model pickers use the installed CLI's list.
- If Grok Build 2.0.9 cannot save a new workspace's trust during a sandboxed
  launch, open the workspace once with `agent --trust`, then launch it through
  Crossby.

See [headless sessions](headless.md) for managed prompts and [syncing configuration](sync.md#cursor-format-and-grok-build)
for the files Crossby reads and writes under the `cursor` ID.

## Programmatic sandbox selection

Library consumers can choose sandbox confinement independently from autonomy by passing the keyword-only `sandbox=` argument to an adapter's `launch()`, `build_launch_command()`, or `build_resume_command()` method. This is an adapter API only; there is no `crossby launch` CLI flag or persisted config field for it.

| Adapter | `sandbox=True` (default) | `sandbox=False` |
| --- | --- | --- |
| Codex | Preserves the existing conditional `workspace-write` composition described below | `--sandbox danger-full-access` |
| Grok Build / legacy Cursor | `--sandbox enabled` | `--sandbox disabled` |
| All others | No sandbox-selection flag | No sandbox-selection flag |

Sandbox selection and tool approvals are independent. Grok Build and legacy
Cursor both receive an explicit sandbox setting. The `sandboxes_writes`
capability describes the adapter's usual confinement. Check the selected
setting for any individual invocation.

## Autonomy modes

The remaining flags form the autonomy ladder (how much the agent may do without
asking). They are permission modes, not model selection:

- `--accept-edits` — auto-approve file edits, still prompt for shell/commands. Broadly portable (5 of the 6 CLIs support it at launch; OpenCode falls back to default prompting). *(Codex is the exception — its accept-edits is sandbox-confined rather than per-command-prompted; see the note below the table.)*
- `--auto` requests classifier-mediated approvals on Claude Code, Grok Build, and legacy Cursor. Other tools can fall back to accept-edits or default prompting.
- `--yolo` — skip all permission prompts.

**Precedence (most permissive wins):** `yolo > auto > accept-edits`. If you pass
several of these three, the highest applies. A requested tier a tool doesn't
support downgrades to the next lower autonomy tier it does support (emitting a
`UserWarning`), stopping at default prompting — it never escalates. With `--plan`, only the explicitly supported native combinations above are accepted.

Per-tool mappings include Grok Build 2.0.9 and the legacy Cursor CLI.

| Tool            | `--accept-edits`                      | `--auto` (classifier)                     |
| --------------- | ------------------------------------- | ----------------------------------------- |
| Claude          | `--permission-mode acceptEdits`       | `--permission-mode auto`                  |
| Codex           | `-a on-request --sandbox workspace-write` | ↓ downgrades to accept-edits              |
| Legacy Cursor CLI | Default Agent mode | `--auto-review` |
| Grok Build | `--permission-mode acceptEdits` | `--permission-mode auto` |
| Copilot         | `--allow-tool write`                  | ↓ downgrades to accept-edits              |
| Antigravity CLI | `--mode accept-edits`                 | ↓ downgrades to accept-edits              |
| OpenCode        | ↓ default prompting (config-only)     | ↓ default prompting                       |
| VS Code, Antigravity IDE | ↓ default prompting (GUI)    | ↓ default prompting                       |

> Codex's old `--approval-mode auto-edit` was **removed** in the Rust CLI — crossby never emits it. Codex CLI 0.152 also removed the per-command `untrusted` approval policy, so Codex accept-edits maps to `-a on-request` (Codex's native "Auto" posture): the agent runs edits **and** commands freely inside the `workspace-write` sandbox and prompts you only before an action that would **escape** it (network, writes outside the workspace). Unlike the other tools, Codex's safety boundary here is the OS sandbox, not a per-command prompt — see the "Codex sandbox: linked worktrees & `--network`" section below. `--approve-for-me` is deliberately avoided (it would route even those escapes through automatic review with no prompt at all). Note Cursor CLI's default *is* accept-edits (the inverse of the Cursor IDE default), so `--accept-edits` is honored with no extra flag and no warning.

## Cross-provider model translation

`crossby launch` translates model ids across families when the target tool wouldn't accept the source family natively:

```bash
# Pass a Claude model id to Codex — translated to gpt-6-luna under the hood
crossby launch --tool codex --model claude-sonnet-5.6 --effort high
# → codex --model gpt-6-luna -c model_reasoning_effort=xhigh
```

Sonnet shifts effort up one tier (low→medium, medium→high, high→xhigh). When translating back to Sonnet, Crossby picks the lowest effort that maps to the given Codex tier. Crossby emits a `UserWarning` for translations. Pass a native model ID to avoid the warning.

Use [Claude Code 2.1.354 or later](https://code.claude.com/docs/en/model-config) for Sonnet 5.6 and Opus 5.6. Crossby stores `claude-sonnet-5.6` and `claude-opus-5.6` and passes `claude-sonnet-5-6` and `claude-opus-5-6` to Claude Code.

[OpenCode](https://opencode.ai/docs/models/) uses provider-qualified IDs. For example, use `anthropic/claude-sonnet-5-6` with Anthropic or `opencode/claude-opus-5-6` with [OpenCode Console](https://opencode.ai/docs/console/models/). Check `opencode models` for the providers connected to your project.

The GPT-6 targets need a current Codex CLI: with ChatGPT sign-in, Codex 0.154 rejects `gpt-6-sol` as unsupported, while 0.156.1 accepts it. Run `npm i -g @openai/codex@latest` if a translated launch fails that way.

When launching Claude Code with a Codex model, Crossby uses the following defaults.

| Codex model | Claude Code model |
| --- | --- |
| `gpt-6.1-terra`, `gpt-6-luna`, `gpt-5.6-luna` | `claude-sonnet-5.6` |
| `gpt-6.2-sol`, `gpt-6.1-sol`, `gpt-6-sol` | `claude-opus-5.6` |
| `gpt-6.3-astra`, `gpt-6.2-astra` | `claude-fable-5.2` |
| `gpt-6-astra` | `claude-fable-5.1` |

The balanced model `gpt-6.1-terra` requires Codex CLI 0.159.0 or later. Use `gpt-6.3-astra` only when it appears in your plan's `/model` list. After [Codex retired GPT-5.6 Sol and Terra](https://learn.chatgpt.com/docs/models) on December 2, 2026, Crossby switched its Codex fallbacks to `gpt-6.2-sol` and `gpt-6.1-terra`. Stored configurations that name the retired models still translate to Claude.

## Codex sandbox: linked worktrees & `--network`

Codex can confine writes with an OS sandbox (`--sandbox workspace-write` — Seatbelt on macOS, Landlock on Linux). With the default programmatic `sandbox=True`, crossby preserves its existing conditional composition. An explicit `sandbox=False` emits only `--sandbox danger-full-access` from the sandbox composer: no trusted or Git-metadata `--add-dir` roots and no workspace-write network pin. This remains independent from approvals—crossby never emits `--dangerously-bypass-approvals-and-sandbox`; Codex yolo is approval-skipping only (`-a never`), and approval `never` appears only when yolo is requested.

- **Linked worktrees & submodules just work when sandboxed.** In a linked worktree the working tree's `.git` is a *file* pointing at metadata that lives **outside** the working directory, which the sandbox would otherwise block. crossby detects this and grants only the real git-metadata dirs outside the root to the sandbox with `--add-dir` — which *adds* to the writable roots, preserving any `sandbox_workspace_write.writable_roots` you configured — so sandboxed git operations succeed while the sandbox stays on. A normal checkout grants nothing. This applies to launch, `--resume` (approval-neutral: no `-a` injected), and the headless handoff summarizer.
- **`--network` (Codex only).** `crossby launch --network` allows network access inside the sandbox (package installs, remote fetch/push). It is **security-sensitive** and off by default. On tools without a sandbox network opt-in it is **warned and ignored** on every path (launch, resume, GUI).
- **Explicit network pin.** Whenever crossby forces `workspace-write` (a worktree, `--network`, `--accept-edits`, or `--trusted-dir`), it also emits an explicit `-c sandbox_workspace_write.network_access=<true|false>` (`true` only with `--network`) so an ambient `network_access = true` in your Codex config can never silently enable networking in a crossby-managed sandbox. A plain, unmanaged launch emits no sandbox flag and stays byte-identical.
