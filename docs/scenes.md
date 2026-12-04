# Scenes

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

## Isolated scene launches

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

## Authoring scenes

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

## Session-scoped scenes — `crossby launch --scene`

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
| Grok Build / legacy Cursor | Persistent activation with Cursor-format files. Grok Build applies its [compatibility settings](sync.md#cursor-format-and-grok-build). |
| OpenCode | none — persistent fallback records the lifecycle but has no tool-config mechanism, so deselected servers stay enabled; `scene clear` removes the fallback state |
| Antigravity CLI | none — falls back to persistent activation, warning that config was written |
| VS Code / Antigravity IDE | none (GUI) — warns that the scene cannot apply, and launches without it |

If a tool has a session lever but not for a concern the scene narrows (e.g. Codex scopes MCP but not agents), crossby warns and applies what it can.
