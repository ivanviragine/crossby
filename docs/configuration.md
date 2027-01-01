# Configuration and tools

Use `grok` for Grok Build and `cursor` for legacy Cursor in commands, profiles,
and configuration files. See
[Grok Build and legacy Cursor](launch.md#grok-build-and-legacy-cursor).

## Update installed tools

Keep your AI CLIs current without remembering each tool's own updater (`claude update`, `codex update`, `agent update`, `agy update`, `copilot update`, `opencode upgrade`, …):

```bash
# Pick which installed tools to update (default all), then run each updater
crossby tools update

# Update specific tools only
crossby tools update --tool claude --tool codex

# Update Grok Build
crossby tools update --tool grok

# Update legacy Cursor
crossby tools update --tool cursor

# See the resolved command per tool without running anything
crossby tools update --dry-run

# Skip crossby's confirmation prompt (e.g. in a script)
crossby tools update --yes
```

crossby lists the installed, updatable tools, runs each tool's own updater sequentially — continuing past any failure — and prints a report of `Tool · Version (before → after) · Status (updated / version unchanged / ✓ / ✗)`.

Each installed adapter declares its own update command. For Grok Build that is
the detected executable followed by `update`. Crossby does not detect installer
types such as npm, Homebrew, or standalone. If the update command changes a
different installation, Crossby reports that the version on `PATH` stayed the
same. GUI tools update through their IDE. Crossby itself has a separate updater
through its installation method.

## Other commands

```bash
crossby stats /path/to/transcript.txt                        # parse a transcript for token usage
crossby convert "Bash(myapp:*)" --from claude --to cursor    # translate one allowlist pattern
```

Launch asks only about unresolved choices. A saved model paired with a tool applies only to that tool. Keep `ai.default_tool: claude` and use `crossby launch --tool codex --model my-alias` to override both for one launch. Omitting `ai.default_tool` shares `ai.default_model` across tools and leaves the tool choice open. Set per-tool defaults under `models` for complexity-based selection.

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

## Agent skills

After installing Crossby, run `crossby setup` from the project root. It installs
`crossby-ask`, `crossby-handoff`, and `crossby-sync`. The host needs `crossby`
on its command path. Open a fresh session or reload skills in your host after setup.
Use `$crossby-ask` in Codex, `/crossby-ask` in Claude Code or Antigravity CLI, or name
the skill in your prompt.

| Host | Project skill directory |
| --- | --- |
| Claude Code | `.claude/skills` |
| Codex and Antigravity CLI | `.agents/skills` |
| Cursor | `.cursor/skills` |
| GitHub Copilot CLI | `.github/skills` |
| Grok Build | `.grok/skills` |

Use `--tool claude`, `codex`, `antigravity-cli`, `cursor`, `copilot` or `grok`
to install only into that host's project directory. Omit it to install into all
five directories. Codex and Antigravity CLI share a directory. `--path /path/to/project` selects a different project.

After a package upgrade, rerun `crossby setup`. Setup reports existing bundles
whose files differ. Review local edits first, then use `crossby setup --force`
to refresh the bundled files. Setup works with an existing `.crossby.yml`.
`crossby init --install-skill` remains available when initializing a new
configuration with the original sync runbook.

Skills sync can reuse a directory created by setup while its bundled contents
are unchanged. If you add or edit skills there, choose that directory as the
source or consolidate its contents before syncing into it.
