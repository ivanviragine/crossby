# crossby

**Write your AI-tool setup once. Reuse it, focus it, and carry it between coding agents.**

`crossby` is a local interoperability layer for AI coding agents. You keep writing your rules, subagents, skills, permissions, hooks, and MCP servers in whatever format your main tool already uses — and crossby handles three jobs on top of that:

- **Reuse one configuration across compatible agents.** One `crossby sync` translates your setup into each tool's native format, so a new CLI inherits it instead of starting blank. Direct sync targets are **Claude, Cursor, Copilot, Codex, and Antigravity CLI**.
- **Focus an agent on a task-shaped set of capabilities.** A **scene** narrows the installed tools down to just the skills, agents, MCP servers, hooks, and permissions a task needs — persistently, or for a single launch.
- **Carry a live session to another agent.** `crossby handoff` summarizes your current transcript and continues it in another tool, so you never re-explain what you were doing.

```console
$ crossby sync --from claude

✓  rules         CLAUDE.md          →  AGENTS.md, .cursorrules, +1 more
✓  agents        .claude/agents/    →  .cursor/agents/, .codex/agents/, +2 more
✓  skills        .claude/skills/    →  .cursor/skills/, .agents/skills/, +2 more
✓  permissions                      →  translated for Cursor
✓  hooks                            →  written for Cursor, Codex, Copilot, Antigravity CLI
✓  mcp servers                      →  merged into Cursor, Codex, Copilot, Antigravity CLI
```

Any of the five direct-sync tools can be the source — `crossby sync --from cursor` works the same way. (No tool holds every surface, though: permissions live only in Claude's and Cursor's config, so a sync *from* Codex, Copilot, or Antigravity CLI has no permissions to read, and a sync *to* them writes none.) crossby is **stateless by default** — it reads directly from each tool's standard paths, so no config file is required.

## Which workflow do you want?

| I want to… | Use | Start with |
| --- | --- | --- |
| Give my other tools the same rules/agents/skills/MCP/hooks I already wrote | **Sync** | `crossby sync --plan --from claude` |
| Run a tool with only the capabilities one task needs | **Scenes** | `crossby scene list` / `crossby launch --scene <name>` |
| Continue my current session in a different tool | **Handoff** | `crossby handoff --from claude --to codex` |
| Have one agent consult another until it has its answer, headless | **Converse** | `crossby converse claude codex --goal "…"` |
| Launch a tool and drive it from a browser instead of a shell | **Browser terminal** | `crossby ui` |

Everything else in this README expands one of these. Jump to [What crossby supports](#what-crossby-supports) for the exact per-tool coverage.

## Install

```bash
pip install crossby
# or
uv tool install crossby
# or
pipx install crossby
```

Requires Python 3.11+.

## Quick start

Lead with the read-only inspection commands to see what crossby would do before it writes: `sync --plan` / `--doctor`, `scene show`, `scene use --plan`. Commands that write or launch (handoff, `scene add` / `use`) note their side effects in the sections below.

```bash
# Don't know where to start? Run crossby with no args for an interactive menu (TTY only).
crossby
```

### 1. Reuse your setup — sync

```bash
# See exactly what a sync would write, without touching any file.
crossby sync --plan --from claude

# Add a readiness rating and the post-sync validation checks it would run.
crossby sync --doctor --from claude

# Happy with the plan? Run it for real. Any direct-sync tool can be the source
# (claude, cursor, copilot, codex, antigravity-cli).
crossby sync --from claude

# Prefer to be walked through it? Omit --from for the interactive wizard.
crossby sync
```

`--plan` and `--doctor` never write; `--dry-run` runs a real sync in shadow mode. See [Syncing configuration](#syncing-configuration) for what gets written and what stays additive.

### 2. Focus a session — scenes

```bash
# List the scenes defined in .crossby.yml, with per-concern counts.
crossby scene list

# No scenes yet? Drop in opinionated starters and tweak them.
crossby scene install-starters   # pr-review, deploy-watch, write-docs, presentation

# Preview what a scene resolves to per tool before applying it.
crossby scene show pr-review

# Apply it for one launch only — nothing tracked is touched, no cleanup needed.
crossby launch --scene pr-review --tool claude
```

Use `crossby scene use <name>` to persist a scene across tools, or `crossby launch --scene <name>` for a session-scoped one. See [Scenes](#scenes).

### 3. Continue elsewhere — handoff

```bash
# Write the handoff summary to .crossby/handoffs/ and stop — review it first.
crossby handoff --from cursor --to copilot --no-launch

# Or summarize the latest Claude session and continue it straight in Codex
# (this writes the handoff file and launches Codex with it pre-loaded).
crossby handoff --from claude --to codex
```

Handoff sources are the tools with readable transcripts (**Claude, Cursor, Codex, Copilot**). See [Session handoff](#session-handoff).

```bash
# A few more one-offs:
crossby launch ccyolo                       # launch a saved profile (see .crossby.yml)
crossby stats /path/to/transcript.txt       # parse a transcript for token usage
crossby convert "Bash(myapp:*)" --from claude --to cursor   # translate one allowlist pattern
crossby tools update                        # update your installed AI CLIs
```

Every command with missing arguments drops into a "Proceed / Change X" review, so you can accept the resolved defaults with one keystroke or tweak any single value before it runs.

## What crossby supports

crossby drives eight tools, but **not every tool does every job.** The tables below are the source of truth for every support claim in this README.

### Direct sync targets

The Agents checkmarks describe definition portability, independently of
[runtime subagent readiness](#runtime-subagent-readiness).

A sync **writer** exists for five tools. These are the only tools crossby writes configuration *into*:

| Surface | Claude | Cursor | Copilot | Codex | Antigravity CLI |
| --- | :---: | :---: | :---: | :---: | :---: |
| Rules (`AGENTS.md` ↔ `CLAUDE.md` ↔ `.cursorrules` ↔ Copilot) | ✓ | ✓ | ✓ | ✓ | ✓ |
| Agents (subagents) | ✓ | ✓ | ✓ | ✓ | ✓ |
| Skills | ✓ | ✓ | ✓ | ✓ | ✓ |
| MCP servers | ✓ | ✓ | ✓ | ✓ | ✓ |
| Hooks | ✓ | ✓ | ✓ | ✓ | ✓ |
| Permissions | ✓ | ✓ | — | — | — |

A checkmark is **per surface, not per tool** — the exceptions are real:

- **Permissions sync only to Claude and Cursor** — the tools with a persistent per-project permission file that crossby writes. Copilot, Codex, and Antigravity CLI gate command permissions through launch-time flags or sandbox modes (`--allow-tool`, `--dangerously-skip-permissions`) rather than a synced policy file, so they have no permission writer. (Antigravity CLI's `--sandbox` is a terminal-restriction flag, not a permission grant, and crossby does not emit it.)
- **Plugins are detected, never written.** `.claude/plugins/`, `.claude/plugin-marketplaces.json`, and `.claude-plugin/marketplace.json` are reported as `Not Added`; their bundled commands/agents/MCP servers must be migrated by hand.

### Launch and handoff

Launching and handoff reach a wider set of tools than sync:

| Tool | Direct sync | Launch | Handoff source | Handoff target |
| --- | :---: | :---: | :---: | :---: |
| Claude | ✓ | ✓ | ✓ | ✓ auto |
| Cursor | ✓ | ✓ | ✓ | ✓ auto |
| Copilot | ✓ | ✓ | ✓ | ✓ auto |
| Codex | ✓ | ✓ | ✓ | ✓ auto |
| Antigravity CLI | ✓ | ✓ | — | ✓ auto |
| OpenCode | — | ✓ | — | ✓ auto |
| Antigravity IDE | via Antigravity CLI | ✓ (GUI) | — | manual |
| VS Code | — | ✓ (GUI) | — | manual |

- **OpenCode and VS Code are launch adapters, not sync targets.** crossby can launch them (and hand off *to* them), but neither has its own sync writer, so a sync never targets them directly. (One shared-file caveat: Copilot's MCP config lives at `.vscode/mcp.json`, so a sync *to Copilot* does write into that workspace file — as the Copilot target, not a VS Code one.)
- **The Antigravity IDE consumes the CLI's configuration transitively.** It reads the same project-level `.agents/` layout as **Antigravity CLI** (`AGENTS.md`, `.agents/skills`, `.agents/agents`, `.agents/mcp_config.json`), so syncing to `antigravity-cli` provisions the IDE too. There is no separate IDE sync target.
- **"✓ auto" vs "manual" handoff.** For CLI targets, crossby launches the tool with the handoff summary pre-loaded as the initial prompt. GUI tools (VS Code, Antigravity IDE) can't take an initial message, so crossby **writes the handoff file and prints its path for you to open by hand** — it does not launch them with the context loaded.

Per-tool flag mappings and adapter internals live in [CONTRIBUTING.md](CONTRIBUTING.md#tool-reference).

## Syncing configuration

### What gets synced

| Config      | Strategy             | Notes                                                                                        |
| ----------- | -------------------- | -------------------------------------------------------------------------------------------- |
| Rules       | Symlink (auto-copy)  | `AGENTS.md` ↔ `CLAUDE.md` ↔ `.cursorrules` ↔ `.github/copilot-instructions.md` (`AGENTS.md` is shared by Codex and Antigravity CLI). Falls back to copy with a `<!-- crossby:manual-fix -->` block when the source mentions surfaces specific to a different tool (`/hooks`, `ExitPlanMode`, `permissionMode`, …). |
| Agents      | Symlink / translate  | Markdown-shape tools (Claude / Cursor / Copilot / Antigravity CLI) symlink directories. Codex translates per file into `.codex/agents/<name>.toml` with `permissionMode → sandbox_mode`, `model + effort` family-mapped to GPT, lossy fields preserved as a manual-fix block. |
| Skills      | Symlink / translate  | All five tools accept the same `SKILL.md` shape, so symlink is the default. `--strategy translate` rewrites per tool with manual-fix notes for Claude `allowed-tools` on non-Claude targets, and converts selected Claude/Cursor slash commands (`.<source>/commands/**/*.md`) into `<source>-command-<slug>` skills for other tools. |
| Permissions | Convert              | Canonical `cmd:args` ↔ `Bash()` / `Shell()` per tool — **Claude and Cursor only** (see [above](#direct-sync-targets)). Revocable: a pattern crossby wrote is removed when the source drops it (see [Revocable sync](#revocable-sync)). |
| Hooks       | Write                | Per-tool native hook schema; a crossby-written hook's matcher narrows as well as widens on re-runs, and the hook is revoked when the source drops it. |
| MCP servers | Merge                | Source tool's MCP config → each target's; `Authorization: Bearer ${VAR}`, `${VAR}` headers, and env-var self-references are rewritten into Codex `bearer_token_env_var` / `env_http_headers` / `env_vars` and restored on reverse sync. Native Codex `url` entries imply HTTP. |
| Plugins     | Detect (manual)      | `.claude/plugins/`, `.claude/plugin-marketplaces.json`, and `.claude-plugin/marketplace.json` are reported as `Not Added`; bundled commands/agents/MCP servers must be migrated by hand. |

Codex MCP sync preserves environment **references** without reading their values. Native `env_vars` names (including structured `source = "local"` entries) become `${NAME}` references; explicit literal `env` values take precedence. Native literal `http_headers` and `env` values containing `${...}`, overlapping authentication/header sources with conditional fallbacks, remote environment sources, and other fields Crossby cannot represent are reported as `Not Added` with a manual-fix note. The affected connection configuration is skipped; configure it directly in each target's native file. A valid explicit source disable still revokes Crossby-owned target copies even when the connection is not portable.

MCP discovery preserves native disables: Antigravity CLI's `disabled: true`, Codex's `enabled = false`, Claude's project rejection lists and per-project toggle list, and Cursor CLI's per-project `mcp-disabled.json`. A disabled source is never provisioned as enabled on a fresh target. Refreshing an existing target also retains its native user- or scene-authored disable. Malformed activation files, booleans, or name lists refuse MCP sync and MCP-scoped scene launch, preserving target files and ownership; a losing source name conflict does not bypass validation. VS Code keeps its toggle in private profile state outside `.vscode/mcp.json`; that state is not imported. See the [activation audit and limitations](docs/mcp-activation-discovery.md).

Cursor MCP sync translates Claude `${NAME}` and restored Codex references into native `${env:NAME}` syntax without reading environment values. Native Cursor references normalize back to Claude syntax, retaining prefixes, suffixes and multiple references in `command`, `args`, `env`, `url`, and `headers`; the narrower Codex reverse path supports self env references, whole header references and exact Bearer headers. Defaults, other Cursor interpolation, interpolation-shaped literals, and unsupported native fields produce manual-fix reports and preserve affected target entries. Copilot and Antigravity CLI remain conservative for restored Codex/Cursor references. See the [supported subset and native-format audit](docs/mcp-environment-references.md).

### Preview before you write

crossby is built to be inspected before it touches a file:

- `crossby sync --plan` shows a stage-by-concern dry-run summary and writes nothing.
- `--doctor` adds a readiness rating (`high` / `medium` / `low`) plus the target-validation checks that would run afterward.
- `--validate-target` re-parses already-synced files (TOML / JSON parseability, agent required fields, skill frontmatter, `AGENTS.md` size threshold, MCP `command` on `PATH`). Cursor command checks temporarily look up supported `${env:NAME}` references once; unset references warn, and `$NAME` / `${NAME}` stay literal. Validation never executes commands or persists expanded values, and diagnostics retain the original references. See the [validation distinction](docs/mcp-environment-references.md#explicit-command-validation).
- `--dry-run` runs a real sync in shadow mode.

After every real sync, the result table is also written to `.crossby/sync-report.md` — a portable `| Status | Item | Notes |` markdown table you can paste into a PR. A row can be `Added`, `Removed` (a revocation), `Check before using` (a lossy translation), or `Not Added`. Pass `--no-persist-report` to skip it, or `--report-format markdown-table` to render the same shape on stdout.

### Translate strategy and manual-fix blocks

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

### Revocable sync

crossby never *removes* configuration you own — it only ever *revokes an entry it recorded writing*, tracked in a per-machine, gitignored `.crossby/owned.json` ledger. A hand-authored entry that merely shares a name with a source entry is never revoked, though a normal same-named merge can still overwrite its contents — this guarantee bounds *removal*, not additive or update writes.

Within that boundary, hooks and permissions are *additive by default but revocable*: syncing `--from A` then `--from B` leaves each target reflecting B, not the union of both — a hook or permission pattern crossby wrote for A is taken back once it's gone from the source. MCP servers are narrower: crossby removes a target copy only when it wrote that server *and* the source explicitly disables it in its native configuration; a server merely dropped from the source is left in place, so for MCP the two syncs leave the union. The disabled native source declaration remains configured, including during wizard sync. A same-named MCP server you wrote by hand is never deleted, though a normal MCP merge can still overwrite its connection config — the ledger bounds *removal*, not additive or update writes. A fresh clone starts with an empty ledger, so it never revokes until it has recorded writes of its own.

If a hook or permission source cannot be read or parsed as a JSON object, crossby reports an error and exits 1 for that concern, preserving its targets and ownership. The diagnostic also appears when the selected target has no writer for the concern or no target tools are installed. Invalid `hooks`, `permissions`, or `permissions.allow` sections also refuse the affected concern. For supported hook events, malformed event lists, entries, nested handlers, commands, or scope/protection fields likewise refuse sync; they cannot stand in for an explicit removal. Unknown events and explicit non-command native handler types remain outside command sync and do not fail validation. Multi-source discovery refuses that concern if any scanned source fails; other concerns can still sync. Valid empty or absent source configurations still revoke crossby-owned hooks and permissions. `--dry-run`, `--plan`, and `--doctor` report the same source errors without writing.

## Scenes

A **scene** is a task-shaped slice of the project's skills, agents, MCP servers, hooks, and permissions. Activating one filters each installed tool down to just the selected capabilities, using the least-invasive mechanism per tool — a native disable key where one exists (Claude `skillOverrides`, MCP toggles), otherwise a re-pointed, filtered projection of the source directory.

```bash
# List the scenes defined in .crossby.yml, with per-concern counts
crossby scene list

# Show what a scene resolves to per tool, the mechanism each would use,
# and any selectors that matched nothing
crossby scene show pr-review

# Apply a scene to every installed tool
crossby scene use pr-review

# Preview without writing, or scope to one tool
crossby scene use pr-review --plan
crossby scene use pr-review --tool cursor

# Revert to the pre-scene baseline
crossby scene clear

# What's active, per-tool mechanism, and whether any managed file drifted
crossby scene status
```

Key behaviours:

- **Switching restores the true baseline.** `use B` while `A` is active reverts `A` first, then applies `B` from the original pre-`A` state — so a later `clear` restores your settings, not `A`'s (or `B`'s) output. For each physical skills/agents target, `.crossby/owned.json` records whether it was absent, its exact literal symlink target, the exact Crossby-allocated backup holding a displaced real directory, or a canonical source that a scene deliberately left untouched. Shared targets such as `.agents/skills` have one baseline record. Clear and switch use that record directly; they never rediscover an original source or choose a backup by scanning `.bak*` names, so unrelated user backups stay untouched.
- **Reverting is ledger-driven.** `clear` only undoes what crossby wrote (tracked in `.crossby/owned.json`); a `skillOverrides`, `deny`, or MCP-`disabled` entry you authored by hand is left untouched. Path-baseline records survive partial apply/clear failures and are removed only after the exact path is restored. `clear` works even after the active scene is renamed or deleted from `.crossby.yml`. One exception: a scene that *narrows* hooks or permissions removes those crossby-synced entries through the revocable-sync channel, and `clear` does **not** put them back — `use` warns when this happens, and `clear` repeats the warning before discarding its recovery state; re-run `crossby sync` to restore them.
- **Missing or corrupt recovery authority fails closed.** If `.crossby/owned.json` can't be parsed as the expected structure — invalid JSON, a non-object root, a symlink, malformed scene tracking, an unsafe target/backup path, or an unknown descriptor — both `use` and `clear`, including `--plan`, refuse (exit 1) rather than revert from an empty view. Ordinary `sync` leaves the ledger bytes untouched and refuses hooks, permissions, and MCP writes before they can create ownership that cannot be persisted. An active PROJECT scene created by an older Crossby without a path-baseline record also refuses clear/switch with manual-recovery guidance; Crossby will not infer a source or claim a neighboring backup. (A valid ledger that simply owns nothing is fine, as is a genuinely absent one on a fresh per-machine clone.) Restore the ledger from backup or restore the applied paths/settings by hand; **never delete it** — a *missing* ledger reads as "crossby owns nothing," which re-opens the exact gap.
- **Drift is detected, not clobbered.** `status` compares a per-tool content hash captured at apply time against the current file (normalised, so a semantically-neutral reformat is not flagged). `use` and `clear` refuse to revert a scene whose managed files have drifted — pass `--force` to proceed anyway.
- **`--tool`** scopes `list` / `show` / `use` / `clear` / `status` (output for the read commands, effect for the write ones); `--plan` previews `use` / `clear` without writing.

Activation state is recorded in `.crossby/scene-state.json` (gitignored) — the active scene, when it was applied, the per-tool mechanism, and the drift hashes. It is bookkeeping for `status`; the authority for reverting is the ownership ledger.

### Isolated scene launches

Use an owned temporary Git worktree to add a task-specific skill for one run:

```bash
crossby launch --scene pr-review --isolate worktree
crossby launch --scene pr-review --isolate worktree --keep-worktree
# Inspect the printed checkout path before explicitly discarding it:
crossby scene cleanup-worktree /path/to/crossby-scene-.../checkout --discard-changes
```

A scene can request the same mode and declare explicit skill bundles:

```yaml
scenes:
  pr-review:
    isolation: worktree
    inject:
      skills:
        review: /path/to/review-bundle
        crossby-sync: catalog:crossby-sync
    skills:
      include: [review, crossby-sync]
```

Each source directory must contain `SKILL.md`; its regular files and resource
subdirectories are copied with file permissions only into the isolated workspace.
Relative sources
resolve from the scene configuration directory. The bundled catalog currently
contains only `crossby-sync`; Crossby does not search your other installed skills
or download bundles. Destination names use letters, digits, underscores and
hyphens, starting with a letter or digit. Symlinks, special files, Git metadata,
collisions with committed skill destinations, and scene selectors excluding an
injected skill are refused. `isolation` and `inject` inherit through `extends`
with replacement semantics, like other scene fields.

V1 creates a detached checkout of the original repository's **committed HEAD**.
It does not copy modified files, untracked files, `.env`, dependencies, or local
secrets automatically. The current launch configuration selects the request;
project inventory and scene artifacts are then compiled inside the isolated
checkout. The launch's relative subdirectory must exist in HEAD. Injection goes
to the selected tool's native skills directory and, when needed for existing
scene projections, the checkout's canonical skills source, resolving safe
committed source symlinks. Original files,
skills, scene state, and ordinary launches remain unchanged. Only persistent
scene mechanisms write native files inside the temporary checkout; concerns
handled by launch flags remain per-launch. Codex uses
native per-launch MCP overrides instead of a global scene profile.

`--isolate` accepts `worktree` or `none`; a flag contradicting the scene setting
is an error. Injection requires effective worktree isolation. `--keep-worktree`
requires isolation, and isolation requires `--scene`, a Git repository and a
foreground CLI tool; it cannot resume an old session. V1 refuses submodules,
committed symlink chains escaping the checkout, case-ambiguous symlink paths,
and executable Git `post-checkout`
hooks. Active Git smudge/process filters for files in HEAD are also refused,
including attributes from `.git/info/attributes` or global configuration. Unused
filter drivers are allowed. Checking configured drivers requires Git 2.43 or
newer (`git check-attr --source`); older Git refuses that preflight. These checks
avoid running checkout setup commands before ownership is established. Crossby
first registers an unpopulated worktree, records ownership, then rechecks its
effective configuration before checkout, including conditional Git includes.
Hook paths are checked through committed symlink chains; relative hook paths
resolving outside the checkout are refused. Git attribute-source environment
and `attr.tree` configuration overrides cannot change the validated tree used
for materialization. A refused retained worktree may therefore contain only its
Git binding.
`crossby scene use` retains its existing persistent semantics and does not
allocate a worktree or inject bundles.

Normal completion, launch errors and cancellation remove the owned disposable
checkout, including changes made there by the tool. Use `--keep-worktree` to
preserve those changes; it prints the retained checkout path even after a
launch error or cancellation. Crossby never commits or pushes child changes.
Relative transcript and plan-output paths follow the isolated cwd and disappear
with a disposable checkout; choose an explicit absolute output path or retain
the worktree when you need the artifacts. Isolated transcript capture uses an
owned POSIX PTY; redirected stdin, its EOF and interactive terminal resizing
are preserved. Owned cleanup
refuses changed/missing ownership records,
replaced Git bindings, symlinked ownership paths and nested repositories.
Without `--discard-changes`, explicit cleanup also refuses dirty checkouts
(including injected files) or a HEAD changed by child commits. Extra files outside the checkout in its container
are preserved. If ownership cannot be established after an interrupted setup,
Crossby retains the path for inspection instead of guessing what can be deleted.
SIGKILL or a machine crash can leave an abandoned checkout; use the same owned
cleanup command after inspecting it.

This isolates **checkout state**, not access permissions. Git objects and
repository metadata are shared with the original clone. Tools inherit their
normal environment, credentials, global configuration, network policy and
sandbox settings, and can access other paths when those settings permit it.
Cleanup owns the launched process group/tree; deliberately detached processes
are outside this guarantee. Choose the tool's own sandbox/approval policy for
access restrictions. No native paid agent turns are needed to create a checkout.

### Authoring scenes

You don't have to hand-write `scenes:` YAML. `crossby scene create` walks a wizard over the skills, agents, MCP servers, hooks, and permissions it actually finds in the project, and `add` / `remove` edit a scene's selectors from the command line:

```bash
# Interactive wizard — multi-select each concern, then a review step
crossby scene create pr-review

# Or build the exact same scene non-interactively (required when stdin is not a
# TTY — the wizard refuses rather than silently selecting everything)
crossby scene create pr-review \
  --skill "review-*" --skill knowledge --agent code-reviewer \
  --mcp github --exclude-mcp linear \
  --description "Review a pull request" --extends base --profile ccyolo

# Append to / remove from an existing scene's selectors (idempotent)
crossby scene add pr-review --permission "gh pr *"
crossby scene remove pr-review --exclude-mcp linear

# Print the scene block to stdout instead of writing it
crossby scene create pr-review --skill "review-*" --print

# Delete a scene (refused while it is active — clear it first, or --force)
crossby scene delete pr-review

# Drop in opinionated presets and tweak them
crossby scene install-starters   # pr-review, deploy-watch, write-docs, presentation
```

Every selector flag has an `--exclude-*` counterpart (`--skill` / `--exclude-skill`, and the same for `--agent`, `--mcp`, `--hook`, `--permission`). Adding a pattern to one channel removes it from the other, so include and exclude can never contradict — the move is reported when it happens.

Writes are **surgical**: only the edited `scenes.<name>` entry is rewritten, located by parsing the YAML rather than line-scanning. Everything *outside* that entry's span — every comment and every other section, including sibling scenes — is preserved byte-for-byte. Each write is backed up, re-parsed, and rolled back if it would produce an invalid config. Starter scenes skip any same-named scene you already have and are idempotent on re-run; because they use glob selectors, unmatched selectors warn rather than error.

### Session-scoped scenes — `crossby launch --scene`

`crossby scene use` **persists** a scene into each tool's config files. When you instead want a scene to apply to **one launch only**, pass `--scene` to `crossby launch`. Tools with a launch-time lever (Claude, Codex ≥ 0.134.0, Copilot) use untracked launch artefacts and need no later `clear`. A terminal tool without one falls back to persistent activation; crossby warns, records successful or partial activation in `scene status`, and tells you to run `scene clear` afterward. A concern with no persistent mechanism remains a true no-op (and crossby warns that it was not narrowed), while a GUI tool launches without the scene. Narrowing can therefore be partial — see the per-tool table below.

Persistent launch fallback follows the same lifecycle as `scene use`: a shared skills directory expands only the recorded skills scope, active-scene switches cannot strand another tool, and corrupt ownership provenance fails closed before mutation. A scoped reapply checks every recorded path for the launch tool plus the shared skills path for a skills-only co-sharer; drift in an unrelated co-sharer concern is left untouched and does not block the launch. An applicable drift aborts before the child process starts unless you pass `--force`, as with `scene use --force`; other failed preconditions always abort. Error rows are recorded as `status: partial` and launch continues with a prominent recovery warning; an apply exception or inability to record recoverable state aborts launch instead. If writing the state record fails after mutation, crossby reverts reversible changes, removes stale state for the rolled-back scope, and retains recovery state for any untouched active tools rather than start a child with untracked restrictions. Hook or permission removals cannot be restored by `scene clear`; clear repeats the `crossby sync` guidance before discarding their recovery record. An apply exception records completed removals and directs you to clear the scene, then run `crossby sync`. A state-write failure after such a removal directs you to run `crossby sync`, then fix the state path.

```bash
# Launch Claude with the pr-review scene for this session only.
# Emits --mcp-config <file> --strict-mcp-config and a --settings file, and
# writes nothing into .claude/ or .mcp.json.
crossby launch --scene pr-review --tool claude

# A scene may name a default profile; --scene alone picks it up.
crossby launch --scene pr-review

# Precedence is explicit flags > scene > profile > ai: defaults, so an explicit
# --profile or --model still wins over the scene's profile.
crossby launch --scene pr-review --tool codex --model gpt-6-sol
```

`--scene` selects exactly **one** launch tool (resolved from `--tool`, the scene's `profile:`, or `ai.default_tool`). A persistent fallback may additionally record another installed tool that shares the same physical capability directory (currently Codex and Antigravity CLI share `.agents/skills`), because re-pointing that directory necessarily affects both. Rendered session artefacts live under `.crossby/scene/<name>/launch/`, written atomically and kept out of git via `.git/info/exclude`. **One exception:** Codex's `--profile` reads only from `$CODEX_HOME` (usually `~/.codex`, shared across projects), so its generated profile is written there as `crossby-<project-slug>-<scene>.config.toml` — namespaced by a project-root hash and carrying a generated-by header, so pruning stale profiles never touches a hand-written one. If that exact path contains a hand-written profile, crossby preserves it byte-for-byte and routes the launch through the recoverable persistent fallback instead.

**Not every tool has a session-scoped lever.** Where a tool can't scope a scene (or a specific concern) at launch, crossby warns rather than applying nothing silently — but the outcome varies: a CLI tool without a launch lever falls back to persistent activation, a concern with no lever at all can be left wide open, and a GUI tool just launches without the scene:

| Tool | Session-scoped lever |
| --- | --- |
| Claude | `--mcp-config <file> --strict-mcp-config`, a `--settings` file of `skillOverrides` (needs `claude ≥ 2.1.129`), and `--disallowedTools "Agent(<name>)"` per deselected agent |
| Codex | `--profile <name>` layering a generated `$CODEX_HOME/<name>.config.toml` (needs `codex ≥ 0.134.0`) |
| Copilot | `--disable-mcp-server <name>` per deselected server; profile `allow_tools` approvals are rendered independently and entries naming an excluded MCP server are dropped |
| Cursor | none — falls back to persistent activation (its only knob relocates the whole config base including auth) |
| OpenCode | none — persistent fallback records the lifecycle but has no tool-config mechanism, so deselected servers stay enabled; `scene clear` removes the fallback state |
| Antigravity CLI | none — falls back to persistent activation, warning that config was written |
| VS Code / Antigravity IDE | none (GUI) — warns that the scene cannot apply, and launches without it |

If a tool has a session lever but not for a concern the scene narrows (e.g. Codex scopes MCP but not agents), crossby warns and applies what it can.

## Session handoff

```bash
# Hand off the latest session from the source tool
crossby handoff --from claude --to codex

# Or pick a specific session by id
crossby handoff --from claude --to codex --session-id 019cb497-ec14-7453-9224

# Write the handoff file but don't launch — review before switching tools
crossby handoff --from cursor --to copilot --no-launch

# Use the bundled Claude Code "compact" prompt instead of the default summary
crossby handoff --from claude --to codex --prompt-preset cc-compact

# Or supply your own summarization prompt (mutually exclusive with --prompt-preset)
crossby handoff --from claude --to codex --prompt ./my-prompt.md
```

Handoffs use only user messages and visible assistant responses, including progress updates. Readers exclude reasoning, tool calls and results, source system/developer instructions, and non-text blocks before applying the transcript token budget. Empty turns are skipped, and older conversation turns can be dropped to fit the budget.

crossby reads the chosen session from the source tool, asks an LLM to summarize it into a structured handoff document, writes it to `.crossby/handoffs/HANDOFF-<timestamp>.md`, and — for a CLI target — launches the tool with the file **path** (not its contents) as the initial prompt, so it fits under OS argv limits regardless of transcript size.

Use `--output <path>` to choose the destination. Relative output paths are resolved from your current directory, even when `--path` selects a different project; the target receives the absolute path to the written file.

The default preset produces a structured six-section handoff (current task, key decisions, modified files, blockers, next steps, critical context). Pass `--prompt-preset cc-compact` to use Claude Code's partial-compaction prompt, or `--prompt <path>` to supply your own; both paths skip structured parsing and write the summarizer's output verbatim. The two flags are mutually exclusive.

**Sources** are the tools whose transcripts crossby can read: **Claude, Cursor, Codex, Copilot.** **Targets** are every supported tool — but the two GUI tools are a **manual continuation path, not an automatic launch**:

- **Claude, Cursor, Codex, Copilot, OpenCode, Antigravity CLI** are launched with the handoff pre-loaded.
- **VS Code and the Antigravity IDE** can't receive an initial message, so crossby writes the handoff file and prints its path for you to open by hand.

## Agent conversations

`crossby converse ASKER RESPONDER --goal "…"` lets one agent consult another. The **asker** holds the goal: it decides what to ask, judges each answer, asks follow-up questions, and ends with its final answer. The goal is never sent to the **responder**; it only answers. `crossby ask` is the single-question version.

```bash
# The asker (Claude) checks a diagnosis by questioning the responder (Codex)
crossby converse claude codex --goal "Check whether this diagnosis is sound: …"

# Script it: JSON on stdout, no live messages on stderr
crossby converse claude cursor --goal-file goal.md --max-rounds 3 --json --quiet

# Continue one that stopped on a limit, with up to 3 more answers
crossby converse --continue .crossby/conversations/20261110T201500123456 --max-rounds 3

# One question to another agent; '-' reads it from stdin
crossby ask codex "Is there a race in src/cache.py invalidate()?"
git diff | crossby ask claude -

# Instructions in the documented envelope, and a channel that must be blocked
crossby ask claude "Would you buy this?" --instructions-file persona.md --require-blocked hooks
```

How a consultation runs:

| Step | Who | Receives |
| --- | --- | --- |
| 1 | asker (new session) | the goal, plus the two markers and the message limit |
| 2 | responder (new session) | the asker's question, as written |
| 3 | asker (resumed) | the responder's answer, as written |
| 4 | responder (resumed) | the asker's next message, as written |
| … | | repeats until the asker ends with its final answer |

- Every asker reply ends with `NEXT: ASK` (send it to the responder) or `NEXT: DONE` (its final answer). A reply with no marker is sent on as a message, never taken as the answer.
- Nothing else is added to either side. The responder gets the asker's messages exactly as written (`ask` sends its question as written too), and the asker gets each answer as written. How the asker should behave, for example "challenge every point", belongs in the goal.
- `--responder-path DIR` runs the responder in its own folder, with that folder's files, instructions, skills, MCP servers and any active scene. It may have no access to the asker's files; if the asker needs to know that, say so in the goal (for example, "the responder can't see your files, so quote what it needs"). The transcript stays in the asker's project (`--path`).
- "Never sent" is routing, not secrecy: a responder sharing the asker's folder can still read the goal from the asker's `transcript.md` or any other shared file. Use `--responder-path` to keep them apart.
- `--max-rounds` (default 5) caps the asker's questions. After the last answer the asker is told to give its final answer now. If it still doesn't, the consultation stops without one (exit 2). `--timeout` (default 1800s) bounds the whole consultation, including startup.
- **Each side keeps its own session.** Every message after the first resumes that side's exact native session and carries only the newest message, so neither agent re-reads the conversation and each remembers what it already checked. Nothing is ever replayed. Resume was verified live per tool, and a build older than the one below is refused before any agent starts, with the build to upgrade to. A turn that reports no session to resume stops the consultation. `--json` gives each side's session ID.

  | Tool | Resumes with | Verified on |
  | --- | --- | --- |
  | Claude Code | `--session-id` for a new session, `--resume <id>` after | 2.1.316 |
  | Codex CLI | `codex exec resume <thread>` | 0.166.0 |
  | Cursor | `--resume <chat>` | 2026.11.05 |
  | GitHub Copilot | `--session-id <uuid>`, chosen by crossby, for a new session and to resume it | 1.0.105 |
  | OpenCode | `--session <id>` | 1.19.5 |
  | Antigravity CLI | `--conversation <id>` | 1.5.4 |

  crossby chooses the ID where the tool allows it (Claude Code, Copilot), so two agents never share a session, even when crossby itself runs inside one of those tools. A resumed turn must report the same session it was given, or it fails.
- **The responder is read-only.** Every responder turn, `crossby ask` and the `--summary` session run with the tool's own read-only profile, applied natively on every turn, resumed or not. A tool or build without a verified profile is refused before any agent starts; crossby never falls back to telling the agent not to write.

  | Tool | Read-only profile | Verified on |
  | --- | --- | --- |
  | Claude Code | a closed tool set, `--tools Read,Grep,Glob,Skill`, with hooks disabled | 2.1.317 |
  | Codex CLI | the OS `read-only` sandbox, with `approval_policy="never"` pinned and hooks disabled; it also runs outside a git repository (`--skip-git-repo-check`) | 0.166.0 |
  | Cursor | a closed tool set of read, search and list tools (`--allowed-tools`) | 2026.11.05 |
  | GitHub Copilot | `--deny-tool write --deny-tool shell` | 1.0.105 |
  | OpenCode | a session-only agent with edit, bash, subagents and questions denied | 1.19.5 |
  | Antigravity CLI | session-only settings with an empty allow list, in plan mode | 1.5.4 |

  Each profile was checked by forcing the agent to write through its file tool and its shell, and by confirming that the folder's own instructions and skills still load. The profiles also hold against ambient settings that widen them: a Codex `approvals_reviewer` that auto-approves escalations, Antigravity allow rules for commands such as `uv`, and Claude allow rules in `settings.local.json`. Read-only covers files changed through the tool's own file, edit and shell tools. It does not cover MCP servers or account connectors, web access (Codex keeps its web search), or hooks on Cursor, Copilot, OpenCode and Antigravity CLI; see [what each profile blocks](#what-each-read-only-profile-blocks) for every channel. A read-only Claude Code or Cursor responder has no shell, so it reads with its file and search tools. The asker is the user's own agent and keeps its folder's normal unattended policy.
- **A responder in a folder with its own hooks runs them, and says so.** Only Claude Code and Codex CLI disable hooks in their read-only profile, and a hook can change any file, so a responder, `ask` or summary on Cursor, Copilot, OpenCode or Antigravity CLI that starts in a folder with its own hooks (`.cursor/hooks.json`, `.github/hooks/*.json`, `.agents/hooks.json`, OpenCode plugins) reports them in its `warnings`: `ask` prints them on stderr (stdout stays the answer, and `--json` carries them in the payload), and `converse` and `panel` print them once, next to the tools line, and journal them in `participant.ready`. To refuse instead, require the `hooks` channel blocked (`--require-blocked hooks` on `ask`); to stop the warning, use a persona folder, ask another tool, or pass `--allow-project-hooks`. User-level hooks are not inspected ([evidence](docs/unattended-headless-verification.md#project-hooks)).
- **Nothing is cut or budgeted.** Each question and answer reaches the other side whole, and every tool reads its prompt from stdin, never from the command line, so no OS argument limit applies. The only limit is each model's own context, which its tool manages.
- The asker's final answer is its own judgment, not independent verification: check what it says it verified. Permissions a tool denied during a turn are shown under that turn in the transcript and listed in `--json`.

**Every consultation is an event journal.** crossby appends each event to `events.jsonl` in the conversation's folder as it happens, and the transcript, `--json` and `--continue` are built from it, so a UI can follow a consultation live by reading that file. Every line is one JSON object with `schema_version`, `run_id`, `seq` (1, 2, 3, …, never skipping), `ts`, `type` and `data`:

| `type` | `data` |
| --- | --- |
| `conversation.started` | `goal`, `participants` (each side's `role`, `tool`, `model`, `effort`, `folder`, `read_only`), `max_rounds`, `timeout_seconds`, `turn_timeout_seconds`, `started_at` |
| `participant.ready` | the side's facts plus the detected `version`, each channel's `restrictions` state, and any `warnings` (such as hooks in the folder) |
| `turn.started` | `turn`, `role`, `tool`, `resumed`, `session_id` |
| `turn.progress` | `turn`, `kind` (`tool_started`, `tool_completed`, `assistant_message`, or `progress` at most once a second), `elapsed_seconds`; never content |
| `turn.finished` | `turn`, `role`, `tool`, `status`, `duration_seconds`, `session_id`, `usage`, `denials`, `failure_reason`, `error` (failed turns too, and in a panel a member's turn that could not start: `failed` past the time limit, `cancelled` when stopped) |
| `message.committed` | `turn`, `role`, `tool`, `text` as relayed, `next` (`ASK`, `DONE`, `MISSING` or none), `duration_seconds`, `denials`, `usage` |
| `input.requested` / `input.resolved` | panels only: a human seat's `request_id`, `participant`, `kind` (`lead` or `member`), `turn` and `message`; then its `status`, with `error` saying why when there is no reply |
| `conversation.continued` | `previous_stop_reason`, `max_rounds` (the new total), `added_rounds`, timeouts |
| `conversation.finished` | `stop_reason`, `error`, `answered_at_limit`, `rounds`, `sessions`, `finished_at`; in a panel also `held_back` (the lead's last message was committed at the limit and not sent) |

A last line without its newline is an append the process did not finish and is ignored when reading. **`crossby converse --continue DIR`** picks up a consultation that stopped without an answer (round or time limit, a failed turn, Ctrl-C): it reads the tools, goal and folders from `DIR/events.jsonl`, both sides resume their own sessions, the side whose turn it was gets the message it was owed, and `--max-rounds` more answers are allowed; events are appended to the same journal and the transcript is rewritten. A message interrupted mid-turn is sent again to a resumed session, so that session may hold it twice. An answered consultation cannot be continued. A consultation that stops without an answer ends with the exact `crossby converse --continue DIR` command to run, on one line, and `--json` reports `continuable`. One process writes a journal at a time: it is locked from the moment a run opens it until the run ends (a crash releases it), so continuing a consultation that is still running is refused, while reading the file never waits. A fresh run never writes into a folder that already holds a journal, and a run refused before it starts leaves none behind.

crossby writes `.crossby/conversations/<timestamp>/transcript.md` (or `--output-dir`) after every message: each side's tool, model, effort and folder, both session IDs, the goal in a code fence, and every message as written under a numbered turn heading. It writes it atomically (a temp file replaced into place), so a crash, Ctrl-C or failed write never loses finished turns. Pass `--summary` to also write `summary.md`: a neutral summary covering the outcome, key findings, points of disagreement, open questions and next steps. It runs as one more managed read-only session, by default on the asker's tool with the asker's model and effort (`--summarizer-tool`, `--summarizer-model` and `--summarizer-effort` pick others), reads the whole transcript, uncut, and reuses the [handoff](#session-handoff) transcript formatting.

Output is split for scripting: live messages and progress go to stderr; stdout gets only the asker's final answer (followed by the summary with `--summary`), or a JSON object with `--json`. In a terminal, `converse` opens with who consults whom, the limits and the transcript path, shows the elapsed time while each message is being written (as does `ask`), and prints the final answer once, since both streams share the screen. Exit codes: `0` answered, `2` stopped by the round or time limit, `1` a session failed, `130` interrupted. Neither command ever prompts.

`ask` and `converse` set `CROSSBY_CONVERSE_DEPTH` for every agent they start, the summarizer included, and both refuse to run when it is already set, so a consulted agent can't start another consultation. The variable is added to each agent's own process environment only; crossby's environment never changes, so parallel calls can't see or undo each other's. The library entry points (`crossby.api.ask`, `run_conversation`) enforce the same check. This works only if the agent's shell passes the variable through, which is typical but not guaranteed.

`crossby converse` sets each side's model and reasoning effort with `--asker-model`, `--responder-model`, `--asker-effort` and `--responder-effort`; an effort a tool or model cannot honour is refused before anything starts, and `--continue` keeps both sides' settings from the journal. A panel recipe takes `model` and `effort` on the lead and on each member.

`crossby ask` options: `--model`, `--effort`, `--timeout`, `--path`, `--instructions-file FILE` (sent in the [instructions envelope](#python-api)), `--require-blocked CHANNEL` (repeatable: refuse to start unless that channel is verified blocked on the installed build), and `--allow-unverified-build` (run on a CLI older than the build crossby verified, with a warning; see below). `--json` adds which build ran, the usage it reported and every channel's restriction state to the `tool`, `status`, `answer`, `error` and `duration_seconds` keys.

Both commands accept the managed-headless tools: **Claude, Codex, Cursor, Copilot, OpenCode, Antigravity CLI**.

## Panels

`crossby panel NAME --goal "…"` lets a **lead** agent consult several **members** at once. The recipe lives in `.crossby.yml`:

```yaml
panels:
  pricing:
    lead: {tool: claude}
    members:
      - {id: cto, name: Rui, tool: codex, persona_folder: .crossby/personas/cto, instructions: personas/cto.md}
      - {id: founder, tool: cursor, persona_folder: .crossby/personas/founder, instructions: personas/founder.md,
         skills: [skills/voice], files: {notes/interviews.md: research/founder.md}}
      - {id: buyer, tool: claude, folder: ., instructions: personas/buyer.md}
    visibility: private   # or shared
    max_rounds: 5         # the lead's messages, plus one final turn
    concurrency: 3        # members answering at once
    require_blocked: [file_edits, shell_writes]
```

- **The lead addresses members on its last line:** `NEXT: ASK @cto @founder`, `NEXT: ASK @all`, or `NEXT: DONE` for its final answer. Only that line is read. A missing line, unknown ids, a repeated id, `@all` mixed with ids, or `DONE` with ids are a protocol error: nothing is sent. An agent lead is then asked once, in its session, for only that line, and its reply goes out as written, by the line it gives. A wrong line again, or any protocol error from a person leading, stops the panel. A one-member panel also accepts a bare `NEXT: ASK`, or no marker, like a consultation.
- **Addressed members answer in parallel**, read-only, each resuming its own session, and their replies reach the lead in roster order, each under its label (`@cto:` followed by the reply). A member that fails becomes a note (`@founder (no answer: …)`); if every addressed member fails, the panel stops.
- **`private`**: a member receives only what the lead addresses to it. **`shared`**: on its next turn a member also receives the other members' replies it has not seen, under their labels (`@founder:` …, then `@lead:` and the lead's message); no extra turns run.
- **Members' folders.** A member with `persona_folder` gets it [provisioned](#python-api) in its tool's own layout from `instructions`, `skills` and `files`. Otherwise it answers from `folder`, with `instructions` sent in the instructions envelope on its first message.
- **A member's first message** starts with a short notice, member notice version 1, naming its own @id and the roster, so it answers only what is asked of it when one message addresses several members; its resumed session is not told again. Human seats are named in their prompt instead.
- **The lead's opening** is protocol text only, notice version 1: `Goal: {goal}`, the roster (`@cto (Rui), @founder, …`), the markers and the limit. A recipe's `notice: FILE` replaces its wording, formatted with `{goal}`, `{roster}`, `{count}` and `{max_rounds}`; the grammar never changes. After the last allowed message the lead is told to answer now.
- Everything is journaled in `.crossby/panels/<time>/events.jsonl` (`--output-dir` to choose), with each event's `participant` (`lead` or a member id) and each lead message's `recipients`, and `transcript.md` is written at the end. Exit codes are those of `converse`.
- **What the terminal shows.** The opening lists the roster, one member per line, then how members answer, the limits and both file paths, and after the tools are checked, each tool's version. Every message is printed as it is committed, headed `[turn] sender → recipients` with its time and denials under it. On a terminal a live line shows what is running: the lead writing, or each addressed member writing, waiting for a person, answered (`✓ 14s`), failed (`✗`) or queued. Off a terminal the same moments are printed as lines. The panel ends with one sentence on how it ended and a note for each member that did not answer; stdout carries only the lead's final answer (printed once in a terminal), and `--json` adds that sentence as `outcome`.

- **A person can take a seat.** A member or the lead with `human: true` (`HumanBackend()` in Python) gets each turn as an `input.requested` event, with `request_id` and the `message` they received, and the run waits up to `human_timeout` (default 1800 s) for their reply; `input.resolved` records `answered`, `timed_out`, `cancelled` or `empty`. A member who does not reply becomes a failure note. A human lead names members with a typed action (`recipients` or `done`), never a `NEXT:` line. `crossby panel` reads a human seat's reply from the terminal, one seat at a time, while the live line and other output wait (end it with a line holding only `.`, or Ctrl-D; a lead is then offered the members' `@ids`, `@all` or `done`). The prompt points at the message above it rather than repeating it, and a reply typed at the terminal is not printed again. Lines typed before a prompt appears are dropped; piped input is read in order, one reply per seat.

From Python, `crossby.api.panel(PanelSpec(goal=…, lead=Lead(…), members=(Member(id=…, backend=CliBackend(…), workspace=…), …)), on_event=…, events_path=…, inputs=HumanInput())` runs the same engine; `on_event` gets every event on a dispatcher thread, and a UI answers a human seat with `inputs.submit(request_id, text, recipients=…, done=…)` (or `HumanInput(responder)` answers synchronously). A journal problem never stops a panel: the result's `journal_error` says why the events file is missing or incomplete, and `sink_errors` lists each `on_event` failure that dropped the sink.

- **A member that reads beyond its folder.** `Member(..., readable_dirs=(project,))` lets an agent member in a persona folder also read other folders, as `AskRequest.readable_dirs` does for an ask: a tool verified to read any path needs nothing, one that takes folders on its command line is given them, and any other tool is refused at preflight. The journal lists each member's `readable_dirs`.
- **A read-only lead.** `Lead(backend=…, folder=…, read_only=True)` runs the lead under its tool's verified read-only profile with the panel's `require_blocked` channels, like a member, so a panel where nobody may change files is possible; a tool without such a profile is refused at preflight, and the journal records the lead's `read_only`.
- **Stopping a panel from Python.** `api.panel(…, cancel=event)`: setting the event stops the running sessions and starts no new one. The panel ends `interrupted` with `error` "the panel was cancelled", keeping every reply already committed, and the members it stopped are not counted as failures.
- **Continuing a stopped panel.** `api.continue_panel(spec, events_path, on_event=…, inputs=…, cancel=…, added_rounds=…)` carries on a panel that ended without a final answer (stopped, timed out, failed or at its message limit) from its journal. `spec` must have the same seats, each with the same tool, model and effort, or it raises `PanelError`. Every seat resumes its own session, members that had not answered the lead's last message are asked it again, the lead gets every reply to that message, the ones from before included, and it may send up to `added_rounds` more messages (by default `max_rounds`; 0 lets it only give its final answer). In a shared panel each member is still sent the other replies it has not seen (the result's `unseen`), once. The events go on in the same file after a `conversation.continued`, turn numbers continue after the last one used, and the result holds the whole panel. `api.read_panel(spec, events_path)` returns that result without running anything.
- **Reading a consultation's journal.** `api.read_conversation(events_path)` returns a `crossby converse` consultation as its journal records it: the goal, both sides (`ConverseParticipant`: tool, role, model, effort) and every committed message (`ConverseTurn`), with its `stop_reason`. A panel's journal, or a file that is not a journal, raises `ConverseError`.

## Python API

`crossby.api` is the supported interface for programs that use crossby as a library. Everything it exports is the contract; every other module is internal. Before 1.0, patch releases keep it compatible and a minor release may change it only with a migration note, so pin a minor series (for example `crossby>=0.46,<0.47`). Serialized results carry a `schema_version` of their own.

```python
from pathlib import Path

from crossby.api import AskRequest, CliBackend, ProjectWorkspace, RestrictionChannel, ask

result = ask(
    AskRequest(
        backend=CliBackend(tool="claude", model="opus"),
        prompt="What would make you reject this pricing page?",
        workspace=ProjectWorkspace(path=Path("personas/cto"), instructions=persona_text),
        require_blocked=frozenset({RestrictionChannel.FILE_EDITS, RestrictionChannel.HOOKS}),
    )
)
if result.succeeded:
    print(result.text)
```

- **An ask is one fresh session**, unattended and under the tool's read-only profile, in `workspace.path`. Nothing is resumed or replayed. `timeout_seconds` (default 600) bounds the whole call, from validation and the version probe to the answer.
- **The question is sent as written.** With `instructions`, which is always literal text and never a path, the first message is envelope version 1, exactly:

  ```text
  <instructions>
  {instructions}
  </instructions>

  {prompt}
  ```

  The result records it: `delivery` is `"prompt"` or `"prompt_envelope"`, with `envelope_version`.
- **Failures say why when the tool did.** `failure_reason` is `not_signed_in`, `model_unavailable`, `rate_limited`, `action_denied` (the tool ended the turn without an answer after denying an action) or `untrusted_folder`, recognized from the tool's own error wording or status codes, which crossby never exposes; `None` means unrecognized. `error` names it too, for example `codex session ended with status failed: not signed in (native: turn.failed)`, and `crossby ask` adds what to do (`Sign in with codex login.`). [What each tool reports](docs/unattended-headless-verification.md#failure-reasons).
- **Refusals raise before any agent starts:** `AskRequestError` (an invalid request or missing folder), `AskUnsupportedError` (a tool, build or option that can't run it), `RequirementNotMetError` (a `require_blocked` channel that isn't enforced on the installed build; its `unmet` lists them), `AskPreflightError` (the check could not finish for a reason that may pass: `retryable` is true when the CLI's version probe timed out twice on a busy machine), and `NestedAskError`. Once the agent starts, every outcome is an `AskResult`, including `failed`, `cancelled`, `timed_out` and `invalid_output`, with whatever the run reported.
- **An `AskResult` carries its evidence:** `output` (`TextOutput` or `JsonOutput`, where JSON `null` still counts as present), `usage` (tokens, Copilot's premium requests, Claude Code's own `reported_cost_usd`, and `tool_steps`, how many times the agent used its tools, as the tools reported them, or `None`; an unreported field is never zero, and crossby keeps no prices), `provenance` (the tool, installed and verified builds, transport, requested and observed model, native session IDs), `restrictions` (every channel's state, below), `denials` and `warnings`. It round-trips through JSON (`model_dump_json()` / `AskResult.model_validate_json()`).
- **Persona folders.** `provision(OwnedWorkspaceSpec(path, tool, instructions=..., skills=(...), files={...}))` writes the instructions, skills and material files verbatim into one tool's own layout (for example `CLAUDE.md` and `.claude/skills/` for Claude Code, `AGENTS.md` and `.agents/skills/` for Codex), in a new or empty plain folder, and returns an `OwnedWorkspace` with a manifest of every file's hash; nothing of crossby's is written into the folder. Asking with that workspace sends the question as written (`delivery="native_files"`), refuses a folder that changed since (`WorkspaceChangedError`), and reports `workspace_unchanged` afterwards. `cleanup(workspace)` removes only the files it wrote. A folder serves one tool, because tools read each other's instruction files ([layouts and evidence](docs/unattended-headless-verification.md#persona-folders)). Material and skill files may not be hidden or named like an instruction or configuration file at any depth (`AGENTS.md`, `AGENTS.override.md`, `CLAUDE.md`, …).
- **MCP servers for a persona.** `OwnedWorkspaceSpec(..., mcp_servers={"docs": MCPServerConfig(command="npx", args=[...])})` gives that persona's agent extra MCP servers on every ask in the folder, on top of the ones the tool already has. Their tools are pre-approved, because nobody is there to approve a call, so the result reports `mcp_tools` as `not_enforced`: an MCP server can do whatever it does, read-only session or not. Claude Code takes them from a private file made for the session, Codex CLI on the command line and Antigravity CLI from a file in the folder (readable by its owner only); Cursor, Copilot and OpenCode are refused at `provision`. A `panel` member in a persona folder gets them on every turn, as an ask does. An environment entry under its own name (`KEY: "${KEY}"`) is forwarded from the caller's environment on all three; Codex CLI also forwards a header that is one reference, and `Authorization: Bearer ${VAR}`; any other `${VAR}` reference works on Claude Code only and is refused elsewhere. A referenced variable that is not set stops the ask before it starts. A value written out in a server's headers or environment is never put on a command line, where other local accounts could read it; a stdio server's `args` are, on Codex CLI. Each tool must be at least the build this was verified on (Claude Code 2.1.322, Codex CLI 0.167.2, Antigravity CLI 1.5.7) ([evidence](docs/unattended-headless-verification.md#mcp-servers-for-one-session)).
- **Reading another folder.** `readable_dirs=(project,)` names existing folders outside `workspace.path` the agent may also read, such as the project a persona folder's agent reviews. The session is still read-only, so they are never writable. Claude Code and Copilot get the grant on their command line (`--add-dir`); Codex, Cursor and Antigravity read any path under their read-only profile, so nothing is passed; OpenCode is refused (`AskUnsupportedError`). It cannot be combined with `require_blocked={reads_outside_workspace}` ([evidence](docs/unattended-headless-verification.md#readable-folders)).
- **Search commands, opt-in.** Antigravity CLI has no search or list tool in a headless session, so a read-only ask there can only read files whose paths it already knows. `allow_search_commands=True` lets it run search and read commands (`rg`, `grep`, `ls`, `find`, `cat`, `git grep`, …). Its allow rules match only the start of a command line, so a redirect or chained command can write: the result then reports `shell_commands` and `shell_writes` as `not_enforced`, and an ask that requires either blocked is refused. Other tools ignore the option ([evidence](docs/unattended-headless-verification.md#search-commands)).
- `preflight(request)` reports the same provenance and restrictions, plus the required channels that would be refused, without starting the agent. With `resumed=True` the seat is checked as a panel's later turns run, resuming a session, so a build whose unattended resume was not verified raises `AskUnsupportedError` before anything starts.
- **Calls are independent and safe to run in parallel threads.** Each session gets its own process group, environment and cancellation: pass `cancel=threading.Event()` and set it to stop that session alone. The tools' own global state (logins, settings, session stores) is still shared between parallel sessions.
- `response_schema=` asks for structured output, validated by the runtime, on tools whose read-only profile supports it.
- **An older CLI build is refused, with the way out.** A build older than the one crossby verified (for unattended sessions, resuming, the read-only profile, MCP servers or a persona folder) raises `AskUnsupportedError` saying `crossby tools update --tool <tool>` or `allow_unverified_build`. With `allow_unverified_build=True` (`--allow-unverified-build`) the session runs and the result's `warnings` name each floor the build missed. Channels are reported only for builds at or above the read-only floor, so a `require_blocked` channel still refuses on an older build. Brokered sessions keep their exact pins and reject the option, and a version that could not be read is still refused.
- **Helpers for programs that run their own multi-turn protocols** on `crossby.ai_tools` sessions (`HeadlessSessionRequest(resume_id=…, read_only=True)`): `read_grants(tool, readable_dirs)` (the folders to grant a read-only session so it can read them), `failure_hint(tool, reason)` (what a person can do about a recognized failure), `describe_session_status(result)` (`failed: not signed in (native: api_error)`), `run_cancellable(tool, request, cancel)` (run one session that a `threading.Event`, or Ctrl-C, stops cleanly), and the `Workspace` type.

### What each read-only profile blocks

Every result reports each channel as `enforced`, `not_enforced` or `unknown`, resolved for the build and profile that actually ran. `enforced` means crossby's own profile blocks it whatever the user's settings say; a tool default the user's configuration can loosen is `unknown`, and `unknown` never counts as blocked. Verified on each tool's read-only floor ([evidence](docs/unattended-headless-verification.md#what-read-only-blocks)):

| Channel | Claude Code | Codex CLI | Cursor | Copilot | OpenCode | Antigravity CLI |
| --- | --- | --- | --- | --- | --- | --- |
| `file_edits` | enforced | enforced | enforced | enforced | enforced | enforced |
| `shell_writes` | enforced | enforced | enforced | enforced | enforced | enforced |
| `shell_commands` | enforced | not enforced (sandboxed) | enforced | enforced | enforced | enforced |
| `hooks` | enforced | enforced | not enforced | not enforced | not enforced | not enforced |
| `web` | enforced | not enforced | enforced | unknown | not enforced | not enforced |
| `reads_outside_workspace` | unknown (enforced when isolated) | not enforced | not enforced | unknown | unknown | not enforced |
| `plugins` | unknown | unknown | unknown | unknown | not enforced | unknown |
| `mcp_tools` | unknown (enforced when isolated) | unknown | unknown | not enforced | unknown | unknown |
| `connectors` | unknown | unknown | unknown | unknown | unknown | unknown |

So a persona that must not change anything or run hooks (`require_blocked={file_edits, shell_writes, hooks}`) can run on Claude Code and Codex today. An empty persona folder isolates nothing by itself: on most tools the agent can still read elsewhere, reach the web, and use the user's MCP servers and connectors.

**Isolation.** An ask or panel that requires `reads_outside_workspace` blocked runs isolated. On Claude Code 2.1.328 or later that session also gets `permissions.blockReadsOutsideWorkingDirectories`, so Read, Grep and Glob refuse any path outside its folder (and `--add-dir` folders) whatever allow rules say, and `--strict-mcp-config`, so none of the user's MCP servers load (claude.ai's Drive or Gmail, say). It reports `reads_outside_workspace` and `mcp_tools` as enforced. A session given MCP servers of its own reports both not enforced, since a server reads whatever it can reach. Claude Code still loads its own files outside the folder, such as the user's `~/.claude/CLAUDE.md` and skills. Other tools ignore isolation and are refused when it is required ([evidence](docs/unattended-headless-verification.md#isolation)).

## Launch options

`crossby launch` runs any supported tool with one unified set of flags. Ordinary
autonomy options may degrade when a tool lacks an exact equivalent; native plan
mode is stricter and fails before launch when Crossby cannot guarantee it.

### Programmatic sandbox selection

Library consumers can choose sandbox confinement independently from autonomy by passing the keyword-only `sandbox=` argument to an adapter's `launch()`, `build_launch_command()`, or `build_resume_command()` method. This is an adapter API only; there is no `crossby launch` CLI flag or persisted config field for it.

| Adapter | `sandbox=True` (default) | `sandbox=False` |
| --- | --- | --- |
| Codex | Preserves the existing conditional `workspace-write` composition described below | `--sandbox danger-full-access` |
| Cursor | `--sandbox enabled` | `--sandbox disabled` |
| All others | No sandbox-selection flag | No sandbox-selection flag |

The setting never changes approval behavior: Codex `danger-full-access` does not imply `-a never`, and yolo does not imply an unrestricted sandbox. Cursor now explicitly enables its sandbox on the default adapter path instead of inheriting a potentially disabled user setting. The static `sandboxes_writes` capability still describes an adapter's normal confinement; it is not a guarantee for a particular invocation made with `sandbox=False`.

### Managed headless sessions

Library consumers have a typed boundary for an ordinary, non-Plan agent
session, implemented by every terminal adapter:

```python
from pathlib import Path

from crossby.ai_tools import (
    AbstractAITool,
    HeadlessInteractionMode,
    HeadlessNativeOutput,
    HeadlessSessionRequest,
    preflight_headless_session,
)

request = HeadlessSessionRequest(
    prompt="Implement the approved change",
    working_dir=Path.cwd(),
    native_output=HeadlessNativeOutput.TEXT,
    interaction_mode=HeadlessInteractionMode.UNATTENDED,
    timeout_seconds=600,
    idle_timeout_seconds=120,
)
adapter = AbstractAITool.get("codex")
if adapter.capabilities().supports_managed_headless_session:
    preflight = preflight_headless_session("codex", request)
    result = adapter.run_headless_session(request)
```

`HeadlessSessionRequest`, `HeadlessSessionPreflight`, `HeadlessEvent`, and
`HeadlessSessionResult` are frozen models that reject unknown fields. Native
text/JSON/JSONL selection is independent from an optional caller-provided JSON
Schema. One absolute monotonic deadline covers validation, version probing,
startup, callbacks, output parsing, and collection; idle and interaction
timeouts can only shorten it. `UNATTENDED` fails an unexpected question and
denies unresolved permissions. `BROKERED` requires an explicit interaction
handler. Expected cancellation, timeout, native failure, and invalid output are
terminal result statuses; unrecoverable spawn, protocol, or handler failures
raise `HeadlessTransportError` with a bounded, prompt-free partial result.
`final_json_present` distinguishes an explicit JSON `null` result from missing
structured output.

Existing `supports_headless` / `headless_flag` command construction, interactive
`launch()`, collected Plan sessions, and handoff summarization are unchanged.

#### Verified unattended support matrix

Every row was verified against the exact CLI build named in `verified_version`,
which is also the runtime floor: an older install fails preflight with the
adapter's remediation rather than running with a guessed contract.

| Tool | Verified build | Native command | Prompt | Native outputs | Response schema | Unattended policy |
| --- | --- | --- | --- | --- | --- | --- |
| Claude Code | 2.1.263 | `claude --print` | stdin | text (from the json result), json, stream-json | `--json-schema` | `--permission-prompts none` denies anything that would prompt; `permission_denials` are reported |
| Codex CLI | 0.154.0 | `codex exec --json` | stdin (`-`) | text, jsonl | `--output-schema` | no approval channel exists in `exec`; the requested `--sandbox` and pinned `network_access` are the whole policy |
| Cursor | 2026.11.05-86047df | `agent --print` | stdin | text (from the stream-json result), json, stream-json | not supported | `--trust` clears the workspace-trust gate; `--force`/`--yolo` is never granted, so shell commands are refused, but print mode still applies file edits (use `read_only`) |
| GitHub Copilot CLI | 1.0.105 | `copilot -s --output-format json` (prompt mode) | stdin | text (from the JSONL final answer) | not supported | `--no-ask-user` removes `ask_user`; `--allow-all-tools` is never emitted, so tools outside the session command policy are denied and counted as denials |
| OpenCode | 1.18.31 | `opencode run --format json` | stdin | text, jsonl | not supported | `--auto` is never emitted, so OpenCode's own noninteractive permission behavior stands |
| Antigravity CLI | 1.5.4 | `agy --print= --input-format stream-json` | stdin (one stream-json message) | text, json and stream-json, all from the stream-json result | `--json-schema` | `--print-timeout` carries the session's overall Crossby deadline (it bounds the whole run, not one idle stretch); a native waiting state fails the session instead of stalling |

No tool takes its prompt on the command line: argv is bounded by the OS
(32,767 UTF-16 units for a whole Windows command line) and visible to other
users in the process list. Every prompt is written to the child's stdin, so a
managed session's prompt has no size limit of its own. The command-line checks
that remain cover only adapter flags, such as a response schema.

Two request fields need a newer build than the row above on Claude Code, Codex
CLI and OpenCode (on Cursor, Copilot and Antigravity CLI the row's build is
where they were verified); each adapter checks it before spawning anything and
names the build where it was verified.
`resume_id` continues that exact native session; the result must report the
same session, or it is invalid output. `read_only=True` applies the adapter's
verified read-only profile, or refuses the request; it is never approximated
with prompt text. Both are listed per tool, with their verified builds, under
[Agent conversations](#agent-conversations), and the live evidence is in
[unattended verification](docs/unattended-headless-verification.md). Every
unattended child also gets `PWD` set to its working directory: OpenCode takes
its working directory from an inherited `PWD` rather than from the process
cwd, so it would otherwise act on the caller's folder.

Unattended behavior is uniform above the adapters. An unattended run never
inherits parent stdin — its prompt is written to a pipe that is then closed.
A failed or short prompt write is a
transport failure, never an eligible native success. An unexpected native
question fails the session; an unresolved permission is denied. A native
terminal error, waiting state, or missing, repeated, or conflicting terminal
evidence is never reported as success just because the exit status was `0`.
For framed output, Claude Code, Cursor, Antigravity CLI, and OpenCode reject
every later frame after their terminal result or stop; Codex rejects every later
typed frame. A timeout or cancellation kills the whole owned process group and returns
a bounded, prompt-free result that keeps the session, thread, or conversation
ID observed before the deadline. Native stderr is reported only as a fixed
diagnostic, so caller-visible warnings cannot echo session content. Codex native
error and failed-turn messages are likewise summarized without copying native
text.

Only Claude Code, Codex CLI, and Antigravity CLI accept `response_schema`; the
other three reject it before spawning anything. Claude and Antigravity also
require JSON or streaming-JSON output for a schema, because that is the only
wire on which each exposes structured output. With a schema, `final_json` is
the validated structured output; otherwise `TEXT` returns the final response
text and `JSON`/`JSONL` return the native object that carried it, exactly as
the CLI emitted it. Brokered sessions use separate native transports, selected
only when `interaction_mode=BROKERED` and an interaction handler is supplied:

| Tool | Brokered transport | Verified build | Output | Native interactions | Resume | Native abort |
| --- | --- | --- | --- | --- | --- | --- |
| Claude Code | optional Agent SDK | CLI 2.1.263; SDK 0.2.165 (deterministic fixtures) | text, JSON, JSONL; response schemas | `AskUserQuestion` and tool permissions | exact session | SDK `interrupt()` |
| GitHub Copilot | optional Python SDK | runtime 1.0.97; SDK 1.0.21 | text | legacy questions, permissions and supported SDK UI forms | exact session | SDK `abort()` |
| Codex CLI | app-server | 0.162.1 | text | questions, command/file and built-in permissions, MCP form/URL elicitation | exact thread | exact `turn/interrupt` |
| Cursor | ACP | 2026.09.10-fd3934a | text | questions and permissions | exact session via `session/load` | exact `session/cancel` |
| OpenCode | authenticated loopback server | 1.19.0 | text | session questions and permissions | exact session | session abort for newly created sessions |
| Antigravity CLI | JSON/stream-JSON continuation | 1.2.6 | JSON, JSONL | questions only | exact conversation ID | no native abort |

Brokered requests reject unsupported output, schema, resume, approval, sandbox,
and command policy combinations during preflight. Codex and Cursor preserve
native request and option IDs; OpenCode binds assistant completion and pending
interactions to the submitted user message ID through each assistant's native
`parentID`, and replies through the pending request ID;
Antigravity permits at most nine invocations under one deadline.
Each Antigravity continuation is checked against native command-size limits;
an oversized answer or option label fails the session before another process starts.
Antigravity exposes no authoritative permission channel, so it never advertises
permission brokering. Codex, Cursor, and OpenCode accept only text in brokered
mode; Antigravity accepts JSON or JSONL, including schema-constrained output.
Cursor rejects model or effort overrides on a loaded session, and OpenCode
rejects new command rules on a resumed session. OpenCode does not send a
session-wide abort for resumed sessions because another client may be using
the same session; cancellation still cleans up this run's server process.
See [brokered verification](docs/brokered-headless-verification.md) for terminal
bindings and limitations.

Install `pip install "crossby[claude-sdk]"` to enable Claude's brokered profile.
The SDK is optional and pinned to `0.2.165`; a missing, broken, or incompatible
install fails brokered preflight with remediation while unattended and
interactive launches remain available. The installed `claude` CLI must also
meet the version floor. SDK dispatch is tested with deterministic child-process
fixtures; this is not a claim of live model verification.

Install `pip install "crossby[copilot-sdk]"` for Copilot's brokered profile.
It requires exactly `github-copilot-sdk==1.0.21`, Copilot CLI/runtime `1.0.97`
and protocol 3. Missing or incompatible support fails before the task starts;
the installed CLI is used with automatic updates disabled. This integration
accepts text output and the `ON_REQUEST` approval posture. Response schemas,
JSON/JSONL, effort, explicit network access and disabling the tool-managed
sandbox are unsupported. URL elicitation and unaudited MCP form dialects fail
closed with guidance to use a native UI host.

`HeadlessSessionRequest.launch_context` accepts a frozen `HeadlessLaunchContext`
with native `allow_tools`, `allow_urls` and resolved `excluded_mcp_servers`.
The helper `crossby.ai_tools.copilot_sdk.launch_context(scene=..., ...)` converts
existing scene/profile inputs. Rules are added only to native session scope;
existing denials and managed restrictions remain authoritative. Other transports
reject nonempty context instead of silently dropping it. Tool approval rules
control permission, independently from model tool visibility.

Copilot questions preserve exact choice strings and native freeform permission.
Permissions preserve the original native input and authoritative resolved cwd
or path when supplied. SDK UI form metadata is retained for the handler;
suggested enum values do not prohibit freeform answers. Form responses use
`SessionInteractionResponse.content`, while a legacy question uses a native
option ID or permitted answer. Cancellation invokes SDK abort before owned
process cleanup, and retains safely observed session IDs for resume.

Claude preserves the native wire request ID separately from the tool-use ID.
Question text is the native answer key, and option labels are the native option
identities. Multi-select responses use arrays of labels; free text is forwarded
verbatim. Permissions require explicit approval; `operation.native_input`
contains detached authoritative tool arguments, including edit contents.
Explicit command allowlists use native Bash rules and exclude ambient settings;
Claude may execute pre-authorized tools without a permission callback.
`AskUserQuestion` is always routed to the handler. Usage events retain native
cost as `payload.cost_usd`; cost payloads that reproduce the protected prompt
are omitted. Token counts and exact session ID are in the result.
Claude's sandbox remains tool-managed; `sandbox=False` and
`network_access=True` are unsupported. The shared headless request has no scene
or arbitrary tool-list field, so those launch concerns cannot be forwarded here.

```python
from pathlib import Path

from crossby.ai_tools import AbstractAITool
from crossby.models.ai import (
    AIToolID,
    HeadlessInteractionMode,
    HeadlessSessionRequest,
    PlanInteractionOutcome,
    SessionInteractionResponse,
)


def answer_native_request(interaction):
    # Replace this with your application's question and permission decisions.
    return SessionInteractionResponse(
        outcome=PlanInteractionOutcome.CANCELLED,
    )

tool = AbstractAITool.get(AIToolID.CODEX)
request = HeadlessSessionRequest(
    prompt="Review this module and summarize the changes",
    working_dir=Path.cwd(),
    interaction_mode=HeadlessInteractionMode.BROKERED,
)
result = tool.run_headless_session(request, interaction_handler=answer_native_request)
```

The handler receives a `SessionInteraction` with native IDs and returns a
`SessionInteractionResponse`. It should choose an offered option ID or provide
an allowed free-form answer. Permission decisions require an explicit native
option or approval of a structured built-in request. A denied or skipped Codex
built-in permission sends an empty turn-scoped grant; a missing, late, or invalid
answer never becomes a native approval. Cursor and Antigravity CLI encode
`effort` in the model argument, so a headless request that specifies `effort`
must also specify `model`. Cursor accepts the request only when the model encodes the requested
tier exactly: matching `[effort=…]` overrides and registered bare-medium
families are preserved, while `auto`, malformed or conflicting overrides,
unknown models, and unavailable tiers fail before spawning. For Antigravity,
the model must be a Gemini family with the requested native tier, and an
already-suffixed ID must encode the same effort. Otherwise the request fails
before spawning. With no separate `effort`, a suffixed Antigravity model must
still be a known valid native tier (apart from the fixed provider ID
`gpt-oss-120b-medium`); Crossby rejects a suffix it would otherwise normalize
or drop rather than launch a different model.

`docs/unattended-headless-verification.md` records exactly what was probed on
each build, including the two places where a live capture was unavailable and a
documented contract was used instead.

### Runtime subagent readiness

Agent-definition sync and conversion do not establish that a tool can spawn an
independent agent context. Library callers can check the exact ordinary launch:

```python
from crossby.ai_tools import AbstractAITool, HeadlessSessionRequest

adapter = AbstractAITool.get(selected_tool)
request = HeadlessSessionRequest(prompt="Review the change", working_dir=project_dir)
status = adapter.subagent_spawning_status(request=request)
manifest["subagent_spawning"] = status.model_dump(mode="json")
if status.is_available:
    # The caller may request delegation in this context.
    result = adapter.run_headless_session(request)
```

Only `available` is truthy. `disabled`, `unsupported`, and `unknown` all fail
closed; an audited family declaration alone never grants readiness. This is
capability/readiness evidence, not proof that a particular run actually delegated.

Codex checks native effective configuration, managed requirements, feature state,
and the selected model's delegation metadata through bounded read methods. It
creates no thread, starts no model turn, invokes no tool, and does not edit or
enable user configuration. Native startup can contact the installed tool's usual
service and refresh its catalog/cache. Claude reports `unknown` when its effective
managed policy cannot be established, or `disabled` for an explicit native tool-pool
exclusion. Other unaudited adapters report `unknown`. Brokered, resumed, planning,
and unmodeled launch contexts fail closed. See the [developer API contract](
CONTRIBUTING.md#runtime-subagent-readiness) for supported contexts and probe bounds.

### Native plan mode

Native planning has two deliberately separate surfaces:

- `launch(..., plan_mode=True)` enters native plan mode for a human and keeps the
  historical exit-code return value. `supports_plan_mode` is this
  **activation-only** compatibility view.
- `run_plan_session(PlanSessionRequest(...))` owns activation, interaction,
  exact-session collection, validation, and cleanup, then returns normalized
  Markdown plus provenance. `supports_plan_session` is true only when that full
  lifecycle is deterministic.

A positional prompt containing `/plan` is still ordinary text. Codex interactive
startup instead submits the native slash command separately through its terminal. Plan mode,
sandbox confinement, and approval policy are independent request dimensions; a
collector either preserves a supported choice or rejects it. Static unsupported
requests fail before spawning; native model-availability checks finish before
the first planning prompt.
Unknown and below-floor CLI versions also fail before a harness process starts.
`PlanSessionRequest` rejects unknown fields instead of silently applying a
default. An optional `command_policy=PlanCommandPolicy(...)` preauthorizes only
the named commands for that collected session. It accepts exact simple commands
and the existing canonical `command:arguments:*` form (a trailing ` *` is also
accepted); compound shell syntax, expansions, internal wildcards, blank entries,
and duplicates fail Pydantic validation. Preauthorization suppresses permission
prompts for matched operations. It is not a sandbox and does not claim that an
unmatched command can never run.

Command policy, sandbox, network access, trusted directories, and approval policy
compose independently. Sandbox/network select the execution environment;
`trusted_dirs` extends the directories explicitly available to a collector and,
for callback matching, the valid execution roots; command policy handles only
command preauthorization; `approval_policy` controls unmatched permission
requests. A match never grants file, network, MCP, or extra filesystem targets.
Explicit conflicts fail instead of selecting a broader mode. `tool-managed` in
the matrix describes native harness behavior, not guaranteed confinement.

Cursor and Antigravity CLI require an explicit `model` with explicit
`effort`. Cursor opts into ACP's parameterized model picker, selects the exact
advertised base model, applies the advertised reasoning-effort and optional
thinking/fast variant options, and verifies all returned values before prompting;
`auto`, unavailable models/tiers, and conflicting model-encoded tiers are rejected.
Antigravity
requires a compatible Gemini model whose native effort tier matches the request;
missing, non-Gemini, unavailable, or conflicting model tiers are rejected before
the collector launches. OpenCode collection accepts only `low`, `medium`, and
`high` and passes the exact provider/model and variant to its native session API:
interactive launches retain the legacy `xhigh`/`max` → `high` normalization, but
a collected session rejects tiers the adapter cannot preserve exactly.
OpenCode also requires that the selected model advertise the requested variant
through its native provider API. Disabled or missing variants fail before
prompting. With effort but no explicit model, Crossby uses the native plan
agent's configured model, then the configured default model, and pins the model
it validated. If neither is configured, supply `model="provider/model"`;
Crossby does not guess from private recent-model state. Omitting effort keeps
OpenCode's native default selection unchanged.

Support matrix (contracts verified against the listed builds through 2026-09-14):

| Tool | Native selector | Collector / exact binding | Interaction | Sandbox / approval | Command preauthorization | Verified floor | Remediation |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Claude Code | `--permission-mode plan` | Interactive CLI; one `.md` in a fresh UUID `plansDirectory` | Native terminal | Tool-managed / tool-managed | Native per-invocation `--allowedTools`; user/project/local settings sources excluded | 2.1.263 | Use a project-contained `plan_output_dir`; replaced directories/files are rejected, and partial artifacts are retained on failure |
| Codex CLI | `collaborationMode.mode = "plan"` | Headerless app-server JSONL; exact thread + turn + completed plan-item IDs, successful turn completion, and zero process exit | Callback | Preserved / preserved (`on-request`, `never`) | Callback matching of authoritative simple commands; approve once only | 0.153.4 | Collection returns only after the bound turn completes successfully, its background terminals are cleaned, and app-server exits cleanly; interactive launch uses the separate terminal startup adapter described below |
| Cursor CLI | ACP `session/set_mode` → `plan` | ACP; configured model + thought level + thinking/fast state, exact session + blocking `cursor/create_plan` request ID + successful `end_turn` + zero process exit | Callback, including separate final plan outcome | Preserved / preserved (`on-request`, `never`) | Unsupported; verified permission requests omit authoritative command input | 2026.09.02-c22c1a3 | Supply an ACP-advertised model and effort plus a handler for questions and the non-executing final outcome; remove explicit command policy or choose another collector |
| GitHub Copilot CLI | Interactive `--plan` | Collected sessions unsupported | Native terminal for interactive launch only | No collected-session policy | Unsupported | 1.0.83 (interactive activation) | Use interactive `launch(..., plan_mode=True)` or another collector; the verified headless transport omits `ask_user`, so native question callbacks and continuation are unavailable |
| OpenCode | Native session API `agent="plan"` | Authenticated loopback server; fresh session ID + completed plan-message ID + `export <exact-id>` | Live question/permission callbacks, including multi-select and separate plan approval | Tool-managed / tool-managed | Native session rules: catch-all ask, then scoped shell allows | 1.18.29 | Exported directories and terminal message must match the launched session; collection uses the native server because `run --format json` disables questions |
| Antigravity CLI | `--mode plan` | Headless JSON; case-insensitive terminal status + exact conversation ID + requested schema echo + `structured_output.plan` | Resumable callback | Tool-managed / tool-managed | Unsupported; no authoritative permission channel | 1.2.0 | Free text and private brain storage are not artifact fallbacks; remove explicit command policy or choose another collector |
| VS Code | Unsupported | None | None | Unsupported | Unsupported | 1.136.1 | Select plan mode manually or use a complete terminal collector |
| Antigravity IDE | Unsupported | None | None | Unsupported | Unsupported | — | Select plan mode manually or use a complete terminal collector |

`tool-managed` means the harness's native plan posture owns that dimension; only
its safe default is accepted.
`preserved` means Crossby enforces the listed caller choices explicitly; an
unlisted approval policy is rejected before collection. Codex explicitly replaces
configured extra writable roots with `trusted_dirs`, including an empty list,
so ambient configuration cannot add unrequested directories.
Copilot reports `supports_plan_session=False` and rejects collection before
spawning, while its interactive native plan selector remains available.
Protocol and resumable collectors never invent an answer or auto-approve
implementation. A missing handler produces
`PlanInteractionRequiredError`, including when the caller's stdin is a TTY. A
caller that intentionally wants terminal input must explicitly pass the
exported `terminal_interaction_handler`. Final plan approval is represented
separately and an `APPROVED` response is refused by collectors where it would
transition into execution. Native option lists are parsed without discarding
malformed entries, and callback option IDs must match those exact choices;
explicit denied, cancelled, or skipped outcomes take precedence over stale
selections. Option-only permission callbacks reject free text before sending an
approval. `PlanInteraction.allow_other` preserves a native free-form-answer
affordance (including Codex `isOther`); callers must not return `answer` text
when it is false.

Permission interactions may include `interaction.operation`. The typed operation
separates authoritative `argv` from an authoritative `shell_expression`, and can
also carry its execution directory, permission targets, operation kind, and
native binding IDs. Missing fields stay missing: display prompts and labels are
never parsed into executable evidence. Consequently, a missing or ambiguous
operation cannot automatically match a callback-backed command policy. Compound
shell expressions also fail closed rather than being split on whitespace or
matched by string prefix.

Consumers that must decide before creating a future worktree can use the public
preflight helper (or the equivalent adapter method):

```python
from pathlib import Path

from crossby.ai_tools import (
    AbstractAITool,
    PlanCommandPolicy,
    PlanSessionRequest,
    preflight_plan_session,
)

future_worktree = Path.cwd() / ".future-plan-worktree"
request = PlanSessionRequest(
    prompt="Plan the change",
    working_dir=future_worktree,
    command_policy=PlanCommandPolicy(
        allowed_commands=("git status", "python:-m pytest:*"),
    ),
)
preflight = preflight_plan_session("codex", request, timeout_seconds=5)
print(preflight.detected_version, preflight.checked, preflight.deferred)

# Only after preflight succeeds does the consumer create/configure its worktree.
future_worktree.mkdir()
result = AbstractAITool.get("codex").run_plan_session(request)
```

Preflight validates complete-session capability, statically knowable request and
command-policy compatibility, and a bounded exact CLI version against the
adapter's published floor. It does not start a planning session or create files,
directories, or configuration; `timeout_seconds` must be positive and finite. Its
result explicitly lists what was checked and what remains deferred: filesystem
state, authentication, model availability, protocol negotiation, and artifact
collection. Runtime repeats static validation and version detection; callers must
not treat a prior result as an authorization token or assume model/effort
availability from static success.

The collected API is the automation surface:

```python
from pathlib import Path

from crossby.ai_tools import (
    AbstractAITool,
    PlanCommandPolicy,
    PlanInteractionKind,
    PlanInteractionOutcome,
    PlanInteractionRequiredError,
    PlanInteractionResponse,
    PlanSessionError,
    PlanSessionRequest,
)


def answer(interaction):
    if interaction.kind is PlanInteractionKind.PLAN_APPROVAL:
        return PlanInteractionResponse(outcome=PlanInteractionOutcome.DENIED)
    # A real integration should obtain this from its user or workflow.
    if interaction.options:
        return PlanInteractionResponse(
            outcome=PlanInteractionOutcome.ANSWERED,
            option_id=interaction.options[0].option_id,
        )
    if interaction.allow_other:
        return PlanInteractionResponse(
            outcome=PlanInteractionOutcome.ANSWERED,
            answer="Use the existing public API",
        )
    return PlanInteractionResponse(outcome=PlanInteractionOutcome.SKIPPED)


adapter = AbstractAITool.get("codex")
try:
    result = adapter.run_plan_session(
        PlanSessionRequest(
            prompt="Plan issue #176",
            working_dir=Path.cwd(),
            command_policy=PlanCommandPolicy(allowed_commands=("git status",)),
        ),
        answer,
    )
except PlanInteractionRequiredError as exc:
    print(f"Waiting for {exc.interaction.question_id}: {exc.interaction.prompt}")
except PlanSessionError as exc:
    print(f"Plan collection failed: {exc}")
else:
    Path("PLAN.md").write_text(result.plan, encoding="utf-8")
    print(result.session_id, result.artifact_source, result.artifact_id)
```

Crossby returns Markdown and the available session, turn, item, conversation,
or path evidence. It does not impose WADE validation and does not require the
harness itself to create `PLAN.md`. `timeout_seconds` is one collector deadline
shared by the version probe, initial invocation, question continuations,
protocol waits, file-backed artifact collection, and subprocess-backed export.
Caller-visible timeout errors omit subprocess command arguments because those
arguments can contain prompts or continuation answers.
Callback-based collectors also bound the time spent waiting for the interaction
handler. Handlers run on daemon worker threads; timeout unwinds collection and
closes the native process, and a late callback result is never forwarded.
Python cannot forcibly stop caller code, so integrations must make external
input waits cancellable or independently bounded and must not assume callback
execution on the main thread. Claude's explicit native-terminal consent remains
unchanged.
Headless subprocess capture is also bounded to 8 MiB of stdout and 1 MiB of
stderr. Captured, interactive, and protocol POSIX children use isolated process
groups; cleanup kills remaining group members even if the server has already
exited. Worker joins are bounded, and cleanup never closes a pipe while a reader
or writer still holds its lock. Codex and Cursor also require a zero process exit
after their successful protocol event before reporting success. Protocol writes
share the session deadline.
Each JSON-RPC frame is capped before queueing and an oversized frame terminates
the owned protocol group. OpenCode interrupts status/header parsing at the
absolute deadline and reads response bodies incrementally against that same
deadline; like Claude file-backed plan artifacts, bodies are capped at
8 MiB. Claude anchors POSIX artifact reads to a directory handle
opened before launch, validates file identity, and removes only empty run
directories after failure.
OpenCode selects the unique exported record matching the completed native message
ID. Earlier progress and clarification messages are not competing plan artifacts;
duplicate records of the completed message are rejected even when identical.
Caller-supplied artifact-location failures remain `PlanArtifactLocationError`
and are also caught by the collected API's `PlanSessionError` integration
boundary.

For activation-only CLI use, continue calling `adapter.launch(...,
plan_mode=True)` or `adapter.build_launch_command(..., plan_mode=True)` and
handle `PlanModeLaunchError`. Interactive planning composes with native approval
options listed below. Unsupported combinations fail before launch instead of
replacing Plan mode or silently downgrading. `--plan-output-dir <dir>` remains a
launch option only for Claude. The collected Claude API also accepts a
project-contained `plan_output_dir`, but creates a unique run-owned child
directory within it so a concurrent or newer artifact cannot be selected.
Existing callers that omit `command_policy` keep the prior collected-session
behavior. Ordinary `launch(..., allowed_commands=...)` also remains unchanged;
new collected-session consumers should use `PlanCommandPolicy`, inspect
`capabilities().plan_mode.command_policy_support`, and handle the exported
`PlanCommandPolicyUnsupportedError` instead of translating private flags or
writing persistent tool permissions.

When a Claude scene also narrows skills, Crossby combines `plansDirectory` and
the scene's `skillOverrides` into one `--settings` JSON source. Claude treats
repeated `--settings` occurrences as replacement, so emitting two would discard
the requested plan destination.

### Interactive planning and approvals

`crossby launch --tool <tool> --plan --yolo` opens the real terminal UI in
native Plan mode on all six CLIs below. Planning and tool approvals are
separate dimensions; Crossby uses native flags/settings, with a temporary
terminal startup adapter for Codex.

| CLI | Native Plan selector | With Crossby `--yolo` | With Crossby `--auto` |
| --- | --- | --- | --- |
| Claude Code | `--permission-mode plan` | `--allow-dangerously-skip-permissions` | `--settings '{"useAutoModeDuringPlan":true}'` |
| Cursor | `--mode plan` | `--force` | `--auto-review` |
| GitHub Copilot | `--plan` | `--yolo` | Unsupported |
| OpenCode | `--agent plan` | `--auto` | Unsupported |
| Antigravity CLI | `--mode plan` | `--dangerously-skip-permissions` | Unsupported |
| Codex CLI (POSIX) | Terminal `/plan`, then the task | `-a never` | `-a on-request -c approvals_reviewer='"auto_review"'` |

Verified startup versions: Claude 2.1.263, Cursor 2026.09.02-c22c1a3,
Copilot 1.0.83, OpenCode 1.18.29, and Antigravity CLI 1.2.3.
Codex terminal startup is verified on 0.154.0 and 0.157.0 and requires 0.154.0
or newer; there is no upper bound. GUI activation remains unsupported.
`capabilities().plan_mode.supported_launch_approval_modes` declares the supported
combinations; collected-session approval policies are independent and unchanged.
These combinations are interactive-only (`initial_message`, not the builder's
headless `prompt`).

Claude's ordinary `--dangerously-skip-permissions` replaces Plan mode, so its
Plan launch uses `--allow-dangerously-skip-permissions`: the native interactive
CLI keeps Plan selected and makes bypass available during planning. Native
Plan instructions still guide the model; bypass is not filesystem confinement.
Claude's classifier requires an eligible account/model; native policy and any
`useAutoModeDuringPlan: false` setting can prevent classifier approval. Cursor's
classifier is likewise controlled by its native account and organization policy.
OpenCode calls its skip-approval flag `--auto`; Crossby maps it to `--yolo`,
not to Crossby's classifier-based `--auto`. Explicit native denials still apply.
Folder trust and plan/implementation decisions remain native user interactions.

Copilot additionally supports `--plan --accept-edits` through `--allow-tool write`,
subject to its Plan restrictions. Codex supports it through `-a on-request` with
its existing sandbox composition. Other CLIs reject that combination. In
particular, Claude and Antigravity use one selector for Plan and accept-edits;
Crossby never emits competing selectors. Multiple approval flags retain the
usual `yolo > auto > accept-edits` precedence while keeping Plan selected.

To exercise a real interactive session through the public API, using your
normal native authentication:

```bash
uv run python scripts/probe_native_plan.py --tool claude --approval yolo
uv run python scripts/probe_native_plan.py --tool cursor --model auto --approval yolo
```

The probe uses a temporary workspace and a read-only shell command, saves the
launch argv and terminal transcript, and reports whether the command's unique
output appeared. Inspect the native Plan/approval indicators and actual shell
call; token presence alone is not proof of execution. Exit normally without
approving implementation. See [verification notes](docs/native-plan-launch-verification.md)
for the tested scope and remaining limits.

### Autonomy modes

The remaining flags form the autonomy ladder (how much the agent may do without
asking). They are permission modes, not model selection:

- `--accept-edits` — auto-approve file edits, still prompt for shell/commands. Broadly portable (5 of the 6 CLIs support it at launch; OpenCode falls back to default prompting). *(Codex is the exception — its accept-edits is sandbox-confined rather than per-command-prompted; see the note below the table.)*
- `--auto` — Classifier-mediated guarded autonomy, supported by **Claude Code and Cursor CLI**; on other tools it **downgrades to that tool's accept-edits**, then to default prompting — never to `--yolo`.
- `--yolo` — skip all permission prompts.

**Precedence (most permissive wins):** `yolo > auto > accept-edits`. If you pass
several of these three, the highest applies. A requested tier a tool doesn't
support downgrades to the next lower autonomy tier it does support (emitting a
`UserWarning`), stopping at default prompting — it never escalates. With `--plan`, only the explicitly supported native combinations above are accepted.

Per-tool mapping (Cursor updated September 2026; other entries verified July 2026;
CLI flags can drift between versions, so treat the table as a point-in-time snapshot):

| Tool            | `--accept-edits`                      | `--auto` (classifier)                     |
| --------------- | ------------------------------------- | ----------------------------------------- |
| Claude          | `--permission-mode acceptEdits`       | `--permission-mode auto`                  |
| Codex           | `-a on-request --sandbox workspace-write` | ↓ downgrades to accept-edits              |
| Cursor CLI      | *(none — its default Agent mode already **is** accept-edits)* | `--auto-review` |
| Copilot         | `--allow-tool write`                  | ↓ downgrades to accept-edits              |
| Antigravity CLI | `--mode accept-edits`                 | ↓ downgrades to accept-edits              |
| OpenCode        | ↓ default prompting (config-only)     | ↓ default prompting                       |
| VS Code, Antigravity IDE | ↓ default prompting (GUI)    | ↓ default prompting                       |

> Codex's old `--approval-mode auto-edit` was **removed** in the Rust CLI — crossby never emits it. Codex CLI 0.152 also removed the per-command `untrusted` approval policy, so Codex accept-edits maps to `-a on-request` (Codex's native "Auto" posture): the agent runs edits **and** commands freely inside the `workspace-write` sandbox and prompts you only before an action that would **escape** it (network, writes outside the workspace). Unlike the other tools, Codex's safety boundary here is the OS sandbox, not a per-command prompt — see the "Codex sandbox: linked worktrees & `--network`" section below. `--approve-for-me` is deliberately avoided (it would route even those escapes through automatic review with no prompt at all). Note Cursor CLI's default *is* accept-edits (the inverse of the Cursor IDE default), so `--accept-edits` is honored with no extra flag and no warning.

### Cross-provider model translation

`crossby launch` translates model ids across families when the target tool wouldn't accept the source family natively:

```bash
# Pass a Claude model id to Codex — translated to gpt-6-luna under the hood
crossby launch --tool codex --model claude-sonnet-5 --effort high
# → codex --model gpt-6-luna -c model_reasoning_effort=xhigh
```

Sonnet shifts effort up one tier (low→medium, medium→high, high→xhigh) for coding-agent behavior. The reverse direction (`gpt-6-sol` → Claude) picks the lowest source tier so users don't accidentally over-bill. A `UserWarning` fires whenever a translation happens; pass a native id to silence it.

The GPT-6 targets need a current Codex CLI: with ChatGPT sign-in, Codex 0.154 rejects `gpt-6-sol` as unsupported, while 0.156.1 accepts it. Run `npm i -g @openai/codex@latest` if a translated launch fails that way.

`gpt-6.1-terra` is also available in the model catalog and requires Codex CLI 0.159.0 or later ([OpenAI Docs](https://learn.chatgpt.com/docs/models)). It is classified as balanced and translates to `claude-sonnet-5` when launching Claude. `gpt-6.2-astra` and `gpt-6.2-sol` are also included in the catalog and reverse-translate to `claude-fable-5.2` and `claude-opus-5.5` respectively.

### Codex interactive Plan startup and events

Codex has no native `--plan` launch flag. Crossby opens the real Codex UI
in an inline terminal, submits `/plan` by itself, waits for its rendered Plan
indicator, and then submits the initial message. Long prompts use bracketed
paste after activation. The user then interacts with Codex normally, including
native questions and approvals. No conversation text is turned into a plan file
by this adapter.

This temporary adapter requires a POSIX terminal (macOS/Linux), Codex 0.154.0 or newer,
and the main Python thread. It rejects headless/detached launches and older
versions; newer versions are not pinned, because an unrecognized UI already fails
closed. Startup has a 120-second deadline; unexpected input, an unrecognized
screen, or early exit fails without resubmitting the task. Trust/login screens
remain interactive. Startup messages must be ordinary nonblank text, at most
100,000 UTF-8 bytes, without terminal control characters (newline/tab allowed).
Paste confirmation must distinguish the task from the empty-composer label
`Ask Codex to do anything`. If a short task's visible first line is exactly that
label, the text-only handshake remains ambiguous unless Codex displays a native
pasted-content placeholder. Startup then fails within its deadline without
sending Enter, changing the message, or retrying it; continuation lines alone
do not resolve this adapter's first-line ambiguity.

Callers can pass `prompt=` as usual or own deferred delivery through the public
startup callback:

```python
from pathlib import Path
from crossby.ai_tools import (
    AbstractAITool, InteractiveLaunchEvent, InteractiveLaunchEventKind,
    InteractiveSession,
)

prompt = "Inspect this project and propose a plan."

def on_event(event: InteractiveLaunchEvent, session: InteractiveSession) -> None:
    if event.kind is InteractiveLaunchEventKind.PLAN_READY:
        session.send_message(prompt)

exit_code = AbstractAITool.get("codex").launch(
    Path.cwd(), plan_mode=True, on_event=on_event,
)
```

`capabilities().plan_mode.supports_ready_event` declares this optional API.
`PLAN_READY` allows exactly one synchronous `send_message()` call; omitting it
opens an empty Plan session. `MESSAGE_SUBMITTED` reports the observed start of
the first native Plan turn. These are Crossby startup events derived from the
terminal display, not Codex app-server events. Callbacks must return promptly
and must not read/write the terminal. They cannot be combined with `prompt=`;
subsequent conversation belongs to the native UI. `build_launch_command()`
returns a Python module wrapper for this mode, so executing the built command
performs the same startup handshake.

The app-server collected API remains available independently, with its existing
0.153.4 version floor and exact artifact binding. Terminal startup does not
promise a custom plan-file destination. Plan `--auto` uses Codex's native
`approvals_reviewer="auto_review"` setting; ordinary non-Plan auto behavior stays
as documented above. Plan effort is applied to Codex's separate
`plan_mode_reasoning_effort` setting as well as ordinary model effort.

### Codex sandbox: linked worktrees & `--network`

Codex can confine writes with an OS sandbox (`--sandbox workspace-write` — Seatbelt on macOS, Landlock on Linux). With the default programmatic `sandbox=True`, crossby preserves its existing conditional composition. An explicit `sandbox=False` emits only `--sandbox danger-full-access` from the sandbox composer: no trusted or Git-metadata `--add-dir` roots and no workspace-write network pin. This remains independent from approvals—crossby never emits `--dangerously-bypass-approvals-and-sandbox`; Codex yolo is approval-skipping only (`-a never`), and approval `never` appears only when yolo is requested.

- **Linked worktrees & submodules just work when sandboxed.** In a linked worktree the working tree's `.git` is a *file* pointing at metadata that lives **outside** the working directory, which the sandbox would otherwise block. crossby detects this and grants only the real git-metadata dirs outside the root to the sandbox with `--add-dir` — which *adds* to the writable roots, preserving any `sandbox_workspace_write.writable_roots` you configured — so sandboxed git operations succeed while the sandbox stays on. A normal checkout grants nothing. This applies to launch, `--resume` (approval-neutral: no `-a` injected), and the headless handoff summarizer.
- **`--network` (Codex only).** `crossby launch --network` allows network access inside the sandbox (package installs, remote fetch/push). It is **security-sensitive** and off by default. On tools without a sandbox network opt-in it is **warned and ignored** on every path (launch, resume, GUI).
- **Explicit network pin.** Whenever crossby forces `workspace-write` (a worktree, `--network`, `--accept-edits`, or `--trusted-dir`), it also emits an explicit `-c sandbox_workspace_write.network_access=<true|false>` (`true` only with `--network`) so an ambient `network_access = true` in your Codex config can never silently enable networking in a crossby-managed sandbox. A plain, unmanaged launch emits no sandbox flag and stays byte-identical.

## Browser terminal — `crossby ui`

Run an AI tool from a web page instead of a shell:

```sh
crossby ui                 # serve the current directory, open a browser
crossby ui --path ~/work/api --port 7420 --no-open
```

Pick a tool, model, effort, autonomy and initial message in the form, hit
**Launch**, and the tool appears in an embedded terminal. It is a **real terminal**, not a log
view: the tool runs on a server-side pseudo-terminal, so its full-screen
interface, colours, keybindings, `Ctrl-C` and resize behaviour all work exactly
as they do in your shell.

**Multiple sessions, in tabs.** Launch again for another session — each gets its
own tab, its own terminal and its own PTY, and they run side by side. Every
session streams over a single connection, so the tab count is not limited by the
browser's per-origin connection cap.

**Each session picks its own folder.** The **Folder** control browses the
directories the server allows and launches the tool there, so one UI can drive
several projects at once. When sessions span more than one folder, the tabs say
which is which. Your last choice is remembered between visits.

By default that is `--path` and everything beneath it. `--allow-dir` adds more
trees:

```sh
crossby ui --path ~/work --allow-dir ~/oss --allow-dir ~/scratch
```

Only the operator sets those roots. The page browses and launches **within** them
and cannot reach outside — a request for anything else is refused, symlinks
included, because containment is checked against the resolved path.

**Reloading the page does not lose your work.** Sessions live on the server, so
a refresh reattaches to everything still running and repaints each tab from its
scrollback.

**Stop vs close.** *Stop this session* ends the tool but keeps the tab so you can
read the final output; the tab's **×** closes it (stopping it first if it is
still running).

The form is generated from each adapter's declared capabilities, so a tool only
ever offers what it actually supports — no effort selector on Copilot, no YOLO
rung on OpenCode, no plan mode on Codex, and the sandbox and network controls
only where a tool honours them.

**Autonomy** is one choice rather than a row of checkboxes, matching
`crossby launch`: plan mode is exclusive, and the rest form a ladder.

| Rung | What the tool may do |
| --- | --- |
| Ask before acting | Prompts for edits and commands (default). |
| Plan only | Native plan mode — proposes, changes nothing. |
| Auto-accept edits | Edits apply without asking; commands still prompt. |
| Auto | The tool's own classifier decides what needs asking (Claude only). |
| YOLO | No permission prompts at all. |

**Closing a tab asks first** when the session is still running — the **×** sits
next to the label, and ending a live tool by a stray click is not a good trade.
Tabs of the same tool are numbered so two Claude sessions are distinguishable.

**Switching tabs:** `Cmd`/`Ctrl` + `1`–`9` (9 is the last tab). Each tab shows
its number.

`Cmd` is the right modifier for a terminal UI: macOS never delivers it to the
tool, so it cannot collide with the tool's own bindings the way `Ctrl-` and
`Option-` would. This is confirmed working in ordinary Chrome on macOS.

Some browsers do claim `Cmd`/`Ctrl` + a digit for their own tab strip, so a
second binding is registered for those: `Cmd`/`Ctrl` + `Alt` + `1`–`9`, which
nothing reserves. Use whichever your browser leaves free.

Installing the page as an app window (Chrome ▸ **Cast, save and share** ▸
**Install page as app**) drops the browser chrome and removes any doubt, which
is worth doing if you use the UI regularly.

**Scope in this release.** The UI launches sessions and lets you interact with
them. Scene selection, profiles, resume and transcript capture are not wired into
it yet; use the CLI for those.

### Security

The server spawns AI tools with access to your filesystem, so it is locked down
by default:

| Control | Behaviour |
| --- | --- |
| Binding | Loopback only. A non-loopback `--host` is refused outright. |
| Token | The printed URL carries a random access token; every request needs it. **Treat the URL as a secret.** |
| DNS rebinding | Requests whose `Host` header is not loopback are rejected. |
| Cross-origin | Any request carrying a foreign `Origin` is rejected. |
| Static assets | The page shell (HTML/CSS/JS) is served unauthenticated — it holds no secrets and does nothing without a token — but still only same-origin. |
| Working directory | Sessions run only at or below `--path` and any `--allow-dir`, checked against the resolved path so symlinks cannot escape. |
| Concurrency | Capped at 16 live sessions per server. |

There is no multi-user mode, no remote access, and no authentication beyond the
token. Do not expose it through a tunnel or reverse proxy.

**Platform.** Requires POSIX pseudo-terminal support (macOS, Linux, WSL).
Windows would need a ConPTY backend, which crossby does not ship yet — the
command fails with a clear message rather than degrading silently.

### What has been verified

Verified against the real CLIs — **Claude Code** and **Codex**, signed in as
usual — covering startup, trust prompts driven by arrow keys, streamed answers
with syntax highlighting, `Ctrl-C` interrupting a reply, resize with the tool
re-wrapping its output, and clean exit.

Also exercised against real full-screen TUIs (`vim`, `top`, `less`) for
alternate-screen rendering, self-driven repaint, mouse reporting, and resize
confirmed against the running program's own `columns`/`lines`.

**Not yet exercised: first-run sign-in.** Interactive login, OAuth browser
redirects and device-code prompts have not been tested through the browser
terminal. Authenticate the tool once in a normal shell first. If a tool opens a
browser during login, it opens on the machine running the server.

**Reattaching forces a redraw.** Replayed scrollback is a cushion, not a
transcript: a tool with an idle animation (Codex emits ~10.8 KB/s doing nothing)
pushes real output out of the buffer within seconds. On reattach the page nudges
the terminal size, which makes the tool repaint from its own state.

## Update installed tools

Keep your AI CLIs current without remembering each tool's own updater (`claude update`, `codex update`, `agent update`, `agy update`, `copilot update`, `opencode upgrade`, …):

```bash
# Pick which installed tools to update (default all), then run each updater
crossby tools update

# Update specific tools only
crossby tools update --tool claude --tool codex

# See the resolved command per tool without running anything
crossby tools update --dry-run

# Skip crossby's confirmation prompt (e.g. in a script)
crossby tools update --yes
```

crossby lists the installed, updatable tools, runs each tool's own updater sequentially — continuing past any failure — and prints a report of `Tool · Version (before → after) · Status (updated / version unchanged / ✓ / ✗)`.

**v1 limitations.** Each tool declares one **static** update command; there is no detection of the install method (npm / brew / standalone). A tool that updates a *different* installation than the one on `PATH` can report success without changing the active version (surfaced as a "version did not change" warning). GUI tools (the Antigravity IDE, VS Code) self-update through their IDE and are never offered. This updates the *managed AI tools*, not the crossby CLI itself.

## Optional: `.crossby.yml`

crossby is stateless by default — `crossby sync` reads directly from each tool's standard paths and needs no config file. Add a `.crossby.yml` only when you want saved profiles, per-tier model defaults, scenes, or command defaults. Run `crossby init` to scaffold it interactively, or hand-author it:

```yaml
version: 1
ai:
  default_tool: claude
  default_model: claude-sonnet-4.6
  effort: medium

models:                           # per-tool, per-complexity-tier overrides
  claude:
    easy: claude-haiku-4.5        # `crossby launch --complexity easy`
    complex: claude-sonnet-4.6    # `crossby launch --complexity complex`
    complex_effort: high          # …and raise effort to `high` for that tier
    very_complex_effort: xhigh
  codex:
    complex: gpt-6-sol
    complex_effort: xhigh

profiles:
  ccyolo:                         # → crossby launch ccyolo
    tool: claude
    model: claude-sonnet-4.6
    effort: high
    yolo: true
  quick:                          # → crossby launch quick
    tool: cursor
    model: haiku
    effort: low
  cop:                            # → crossby launch cop
    tool: copilot
    allow_tools:                  # Copilot-native approval entries
      - shell(git:*)
      - github
      - github(create_issue)

scenes:                           # task-shaped bundles of capabilities
  base:
    skills:
      exclude: [deploy-*]
  pr-review:
    description: Review a pull request
    extends: base                 # single-parent composition
    profile: ccyolo               # default launch profile for this scene
    skills:
      include: [review-*, knowledge]
    agents:
      include: [code-reviewer]
    mcp:
      include: [github]
    hooks:
      include: ["pre_tool_use:*"]
    permissions:
      include: ["git diff:*", "gh pr *"]

sync_defaults:                    # fed into `crossby sync`
  from: claude
  to: cursor

handoff_defaults:                 # fed into `crossby handoff`
  from: claude
  to: codex
  prompt_preset: default
  token_budget: 32000
```

Profiles are named bundles of `--tool` / `--model` / `--effort` / `--accept-edits` / `--auto` / `--yolo`, plus Copilot-only `allow_tools`. Run them by name (`crossby launch ccyolo`) or with `--profile ccyolo`. Explicit flags on the command line still override the profile.

Copilot profiles may also set `allow_tools`. Each value uses Copilot's native `--allow-tool` syntax and is passed through unchanged on every Copilot launch, with or without `--scene`; it is not Crossby's canonical `command:arguments` permission format. A scene only filters entries that name MCP servers it excludes, so `shell(git:*)` remains independent of scene visibility.

The `models:` section maps a tool + complexity tier to a model id. Each tier (`easy` / `medium` / `complex` / `very_complex`) also takes an optional `<tier>_effort` override. Effort resolution order is `--effort` flag → `CROSSBY_EFFORT` env → per-command `ai.<command>.effort` → per-tier `<tier>_effort` → global `ai.effort`. Values must be one of `low` / `medium` / `high` / `xhigh` / `max`.

`sync_defaults` and `handoff_defaults` feed the interactive prompts for those commands — CLI flags still win, and you always get the "Proceed / Change X" review before anything runs.

## Agent-readable runbook

`crossby init --install-skill` copies the bundled `crossby-sync` skill into every installed tool's skills directory. From inside Claude Code / Codex / Cursor / etc., the LLM can drive the full sync loop end-to-end — scan, plan, fix manual-fix blocks, validate — without leaving the session. The bundle is at `src/crossby/data/skill/`; its `references/differences.md` file has the per-surface mapping table.

The bundle follows the [Agent Skills](https://agentskills.io) standard layout (`SKILL.md`, `agents/openai.yaml`, `references/`), so Codex users can also install it via the upstream `$skill-installer` skill:

```shell
$skill-installer install https://github.com/ivanviragine/crossby/tree/main/src/crossby/data/skill
```

That installs it globally under `$CODEX_HOME/skills/` instead of per-project. Use whichever fits — `crossby init --install-skill` for a project-scoped install that travels with the repo, or `$skill-installer` for a one-time user-scoped install.

## Documentation

- [CONTRIBUTING.md](CONTRIBUTING.md) — architecture, how to add a new tool, per-tool flag reference, release process.

## Contributing

Issues and PRs welcome. See [CONTRIBUTING.md](CONTRIBUTING.md) for development setup and architecture.

## License

MIT
