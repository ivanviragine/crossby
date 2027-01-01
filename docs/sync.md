# Syncing configuration

## Cursor format and Grok Build

`crossby sync --from cursor` and `--to cursor` use Cursor's file formats. Grok
Build can load compatible rules, skills, agents, and MCP settings through
`[compat.cursor]` in `~/.grok/config.toml` and applies its own workspace-trust
settings. `crossby sync --to grok` syncs skills and pre-tool hooks to
`.grok/`. Configure native permissions in Grok Build's own settings. [Grok Build settings](https://docs.grok.com/build/settings/reference)
· [Grok Build hook compatibility](hooks.md#grok-build-compatibility)

Sync reads project files and needs no provider login. Preview and apply both
need at least one installed tool, even when you name the source and target.
Use `--strategy copy` for rules, agents and skills on filesystems without
symlinks.

## Choosing the target

`--to` picks one target. Without it, Crossby uses `sync_defaults.to` from your
[configuration](configuration.md). Only when no default target is set does it
sync to every other tool it finds that [supports sync](tools.md#direct-sync-targets).
The preview shows what each choice would change.

## What gets synced

| Config      | Strategy             | Notes                                                                                        |
| ----------- | -------------------- | -------------------------------------------------------------------------------------------- |
| Rules       | Symlink (auto-copy)  | `AGENTS.md` ↔ `CLAUDE.md` ↔ `.cursorrules` ↔ `.github/copilot-instructions.md` (`AGENTS.md` is shared by Codex and Antigravity CLI). Falls back to copy with a `<!-- crossby:manual-fix -->` block when the source mentions surfaces specific to a different tool (`/hooks`, `ExitPlanMode`, `permissionMode`, …). |
| Agents      | Symlink / translate  | Markdown-shape tools (Claude / Cursor / Copilot / Antigravity CLI) symlink directories. Codex translates per file into `.codex/agents/<name>.toml` with `permissionMode → sandbox_mode`, `model + effort` family-mapped to GPT, lossy fields preserved as a manual-fix block. |
| Skills      | Symlink / translate  | All five tools accept the same `SKILL.md` shape, so symlink is the default. `--strategy translate` rewrites per tool with manual-fix notes for Claude `allowed-tools` on non-Claude targets, and converts selected Claude/Cursor slash commands (`.<source>/commands/**/*.md`) into `<source>-command-<slug>` skills for other tools. |
| Permissions | Convert              | Canonical `cmd:args` ↔ `Bash()` / `Shell()` per tool — **Claude and Cursor only** (see [above](tools.md#direct-sync-targets)). Revocable: a pattern crossby wrote is removed when the source drops it (see [Revocable sync](#revocable-sync)). |
| Hooks       | Write                | Per-tool native hook schema; a crossby-written hook's matcher narrows as well as widens on re-runs, and the hook is revoked when the source drops it. |
| MCP servers | Merge                | Source tool's MCP config → each target's; `Authorization: Bearer ${VAR}`, `${VAR}` headers, and env-var self-references are rewritten into Codex `bearer_token_env_var` / `env_http_headers` / `env_vars` and restored on reverse sync. Native Codex `url` entries imply HTTP. |
| Plugins     | Detect (manual)      | `.claude/plugins/`, `.claude/plugin-marketplaces.json`, and `.claude-plugin/marketplace.json` are reported as `Not Added`; bundled commands/agents/MCP servers must be migrated by hand. |

Codex MCP sync preserves environment **references** without reading their values. Native `env_vars` names (including structured `source = "local"` entries) become `${NAME}` references; explicit literal `env` values take precedence. Native literal `http_headers` and `env` values containing `${...}`, overlapping authentication/header sources with conditional fallbacks, remote environment sources, and other fields Crossby cannot represent are reported as `Not Added` with a manual-fix note. The affected connection configuration is skipped; configure it directly in each target's native file. A valid explicit source disable still revokes Crossby-owned target copies even when the connection is not portable.

MCP discovery preserves native disables: Antigravity CLI's `disabled: true`, Codex's `enabled = false`, Claude's project rejection lists and per-project toggle list, and Cursor CLI's per-project `mcp-disabled.json`. A disabled source is never provisioned as enabled on a fresh target. Refreshing an existing target also retains its native user- or scene-authored disable. Malformed activation files, booleans, or name lists refuse MCP sync and MCP-scoped scene launch, preserving target files and ownership; a losing source name conflict does not bypass validation. VS Code keeps its toggle in private profile state outside `.vscode/mcp.json`; that state is not imported. See the [activation audit and limitations](mcp-activation-discovery.md).

Cursor MCP sync translates Claude `${NAME}` and restored Codex references into native `${env:NAME}` syntax without reading environment values. Native Cursor references normalize back to Claude syntax, retaining prefixes, suffixes and multiple references in `command`, `args`, `env`, `url`, and `headers`; the narrower Codex reverse path supports self env references, whole header references and exact Bearer headers. Defaults, other Cursor interpolation, interpolation-shaped literals, and unsupported native fields produce manual-fix reports and preserve affected target entries. Copilot and Antigravity CLI remain conservative for restored Codex/Cursor references. See the [supported subset and native-format audit](mcp-environment-references.md).

## Preview before you write

crossby is built to be inspected before it touches a file:

- `crossby sync --plan` shows a stage-by-concern dry-run summary and writes nothing.
- `--doctor` adds a readiness rating (`high` / `medium` / `low`) plus the target-validation checks that would run afterward.
- `--validate-target` re-parses already-synced files (TOML / JSON parseability, agent required fields, skill frontmatter, `AGENTS.md` size threshold, MCP `command` on `PATH`). Cursor command checks temporarily look up supported `${env:NAME}` references once; unset references warn, and `$NAME` / `${NAME}` stay literal. Validation never executes commands or persists expanded values, and diagnostics retain the original references. See the [validation distinction](mcp-environment-references.md#explicit-command-validation).
- `--dry-run` runs a real sync in shadow mode.

After every real sync, the result table is also written to `.crossby/sync-report.md` — a portable `| Status | Item | Notes |` markdown table you can paste into a PR. A row can be `Added`, `Removed` (a revocation), `Check before using` (a lossy translation), or `Not Added`. Pass `--no-persist-report` to skip it, or `--report-format markdown-table` to render the same shape on stdout.

## Translate strategy and manual-fix blocks

Default strategy is `symlink` (with content-aware copy fallback for rules). Pass `--strategy translate` to do per-file rewriting that preserves intent across tools whose semantics diverge:

```bash
crossby sync --from claude --strategy translate
```

For skills, `--from` also scopes slash-command conversion: `--from claude` imports only Claude commands, and `--from cursor` imports only Cursor commands. A configured or wizard-selected source has the same boundary; sources without native slash commands import none. `--plan` and `--dry-run` use that same inventory, including the prospective replacement tree when `--force` is requested. For an empty selected source, forcing an existing target reports its removal in previews and the sync report; repeating with no target left reports no change.

Scoped translation records each output's source in `.crossby-translated-skills.json` inside the target skills directory. Switching sources preserves outputs from unselected sources. Cleanup removes only unchanged outputs recorded for the current source; human skills, edits, and added support files survive. A name collision with another source or human content reports an error before changing the target. Source skill files are read and rendered before cleanup; if a support-file write fails later, changed outputs remain tracked so a repaired retry can proceed. Updates never grant cleanup ownership over pre-existing human additions. Older translated trees without per-skill provenance are preserved; resolve collisions by moving the affected skill aside, or use `--force` to back up and replace the target tree deliberately.

When a field has no faithful equivalent on the target — e.g. Claude `permissionMode: plan` going to Codex, or `allowed-tools` going to a tool that doesn't enforce them — the rendered file gets a clearly-marked block:

```markdown
<!-- crossby:manual-fix:start -->
## Manual migration required

- Claude-specific agent semantics carried over verbatim. The target tool does not enforce them — review and rewrite or remove as needed. Fields preserved: `permissionMode: plan`, `skills` preload list (`release-notes`).
<!-- crossby:manual-fix:end -->
```

Re-running `crossby sync` replaces the block in lockstep with the source — no stacking. Removing the block once you've addressed the note is supported; the next sync only re-emits it if the source still triggers it. Scoped skill translation preserves such target edits and reports a collision until you resolve them.

> Need to translate a single allowlist pattern by hand? `crossby convert "Bash(myapp:*)" --from claude --to cursor` prints the equivalent pattern for the target tool. To translate a single subagent file (Claude / Cursor / Copilot / Codex), use `crossby agents convert --from claude --to codex .claude/agents/researcher.md`.

## Revocable sync

crossby never *removes* configuration you own — it only ever *revokes an entry it recorded writing*, tracked in a per-machine, gitignored `.crossby/owned.json` ledger. A hand-authored entry that merely shares a name with a source entry is never revoked, though a normal same-named merge can still overwrite its contents — this guarantee bounds *removal*, not additive or update writes.

Within that boundary, hooks and permissions are *additive by default but revocable*: syncing `--from A` then `--from B` leaves each target reflecting B, not the union of both — a hook or permission pattern crossby wrote for A is taken back once it's gone from the source. MCP servers are narrower: crossby removes a target copy only when it wrote that server *and* the source explicitly disables it in its native configuration; a server merely dropped from the source is left in place, so for MCP the two syncs leave the union. The disabled native source declaration remains configured, including during wizard sync. A same-named MCP server you wrote by hand is never deleted, though a normal MCP merge can still overwrite its connection config — the ledger bounds *removal*, not additive or update writes. A fresh clone starts with an empty ledger, so it never revokes until it has recorded writes of its own.

If a hook or permission source cannot be read or parsed as a JSON object, crossby reports an error and exits 1 for that concern, preserving its targets and ownership. The diagnostic also appears when the selected target has no writer for the concern or no target tools are installed. Invalid `hooks`, `permissions`, or `permissions.allow` sections also refuse the affected concern. For supported hook events, malformed event lists, entries, nested handlers, commands, or scope/protection fields likewise refuse sync; they cannot stand in for an explicit removal. Unknown events and explicit non-command native handler types remain outside command sync and do not fail validation. Multi-source discovery refuses that concern if any scanned source fails; other concerns can still sync. Valid empty or absent source configurations still revoke crossby-owned hooks and permissions. `--dry-run`, `--plan`, and `--doctor` report the same source errors without writing.
