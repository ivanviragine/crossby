# Supported tools

Which coding tools Crossby works with, how to sign in to them and what each one
supports.

## Sign in and minimum versions

Install one CLI for each tool you want Crossby to call, in the same environment
as Crossby and on its `PATH`. Each tool uses its own credentials and quota. Check
the CLI separately from any desktop app. `crossby tools install-guide` prints the
official download links offline.

| Tool ID | Sign in or configure a provider | Default minimum for `crossby ask` | Project directory for `crossby setup` |
| --- | --- | --- | --- |
| `claude` | `claude auth login` | 2.1.317 | `.claude/skills` |
| `codex` | `codex login` | 0.166.0 | `.agents/skills` |
| `copilot` | `copilot login` | 1.0.105 | `.github/skills` |
| `antigravity-cli` | `agy login` | 1.5.4 | `.agents/skills` |
| `grok` | Start `grok` | 2.0.9 | `.grok/skills` |
| `cursor` (legacy) | `cursor-agent login` | 2026.11.05-86047df | `.cursor/skills` |
| `opencode` | `opencode auth login` | 1.19.5 | No dedicated setup target |

Read the row for the tool you plan to use. `crossby doctor` can exit successfully
with every CLI missing. Its version probes share a ten-second budget. Use
`crossby doctor --accounts --json` to query account information for compatible
installs where supported. OpenCode has no account reader. A version, usage
window or plan name alone cannot confirm model access.

**Check the alias before signing in.** If `cursor-agent --version` reports
Grok, `cursor-agent login` signs in to Grok. Crossby can still find a separate
versioned Cursor installation in `~/.local/share/cursor-agent/versions/`.
Use the Cursor executable there for `status` or `login`.

For an end-to-end check, run `crossby ask codex "Reply with OK"` in a trusted
test folder, substituting your tool ID. This sends a real request and can use
paid quota. [Read-only profiles](ask.md#read-only-profiles)
explain the default version checks and limits.

## What each tool supports

Crossby has seven terminal adapters and two GUI launchers. The GUI launchers
need their own commands (`code` or `antigravity`) and can open a workspace.
Only terminal adapters can answer questions or run in the browser terminal.

## Direct sync targets

The Agents checkmarks describe definition portability, independently of
[runtime subagent readiness](headless.md#runtime-subagent-readiness).

Crossby writes the following project settings directly.

| Surface | Claude | Cursor | Copilot | Codex | Antigravity CLI | Grok Build |
| --- | :---: | :---: | :---: | :---: | :---: | :---: |
| Rules (`AGENTS.md` ↔ `CLAUDE.md` ↔ `.cursorrules` ↔ Copilot) | ✓ | ✓ | ✓ | ✓ | ✓ | — |
| Agents (subagents) | ✓ | ✓ | ✓ | ✓ | ✓ | — |
| Skills | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| MCP servers | ✓ | ✓ | ✓ | ✓ | ✓ | — |
| Hooks | ✓ | ✓ | ✓ | ✓ | ✓ | PreToolUse only |
| Permissions | ✓ | ✓ | — | — | — | — |

Each checkmark applies to one feature.

- **Permissions sync only to Claude and Cursor** — the tools with a persistent per-project permission file that crossby writes. Copilot, Codex, and Antigravity CLI gate command permissions through launch-time flags or sandbox modes (`--allow-tool`, `--dangerously-skip-permissions`) rather than a synced policy file, so they have no permission writer. (Antigravity CLI's `--sandbox` is a terminal-restriction flag, not a permission grant, and crossby does not emit it.)
- **Plugins are detected, never written.** `.claude/plugins/`, `.claude/plugin-marketplaces.json`, and `.claude-plugin/marketplace.json` are reported as `Not Added`; their bundled commands/agents/MCP servers must be migrated by hand.

## Launch and handoff

Launching and handoff reach a wider set of tools than sync:

| Tool | Direct sync | Launch | Handoff source | Handoff target |
| --- | :---: | :---: | :---: | :---: |
| Claude | ✓ | ✓ | ✓ | ✓ auto |
| Grok Build (`grok`) | Skills and pre-tool hooks | ✓ | ✓ | ✓ auto |
| Legacy Cursor (`cursor`) | ✓ | ✓ | ✓ | ✓ auto |
| Copilot | ✓ | ✓ | ✓ | ✓ auto |
| Codex | ✓ | ✓ | ✓ | ✓ auto |
| Antigravity CLI | ✓ | ✓ | ✓ | ✓ auto |
| OpenCode | — | ✓ | — | ✓ auto |
| Antigravity IDE | via Antigravity CLI | ✓ (GUI) | — | manual |
| VS Code | — | ✓ (GUI) | — | manual |

Use `--tool grok` for Grok Build and `--tool cursor` for legacy Cursor.
If you configured the unified Grok Build CLI as `cursor` in Crossby 0.79.0,
switch that setting to `grok`. For workspace trust, launch flags, and session
handling, see [Launching Grok Build](launch.md#grok-build-and-legacy-cursor).

- **OpenCode and VS Code are launch adapters, not sync targets.** crossby can launch them (and hand off *to* them), but neither has its own sync writer, so a sync never targets them directly. (One shared-file caveat: Copilot's MCP config lives at `.vscode/mcp.json`, so a sync *to Copilot* does write into that workspace file — as the Copilot target, not a VS Code one.)
- **The Antigravity IDE consumes the CLI's configuration transitively.** It reads the same project-level `.agents/` layout as **Antigravity CLI** (`AGENTS.md`, `.agents/skills`, `.agents/agents`, `.agents/mcp_config.json`), so syncing to `antigravity-cli` provisions the IDE too. There is no separate IDE sync target.
- **"✓ auto" vs "manual" handoff.** For CLI targets, crossby launches the tool with the handoff summary pre-loaded as the initial prompt. GUI tools (VS Code, Antigravity IDE) can't take an initial message, so crossby **writes the handoff file and prints its path for you to open by hand** — it does not launch them with the context loaded.

Per-tool flag mappings and adapter internals live in [CONTRIBUTING.md](../CONTRIBUTING.md#tool-reference).
