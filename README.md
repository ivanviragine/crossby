# crossby

**One interface to every coding agent.**

<p align="center">
  <img src="https://raw.githubusercontent.com/ivanviragine/crossby/main/docs/assets/crossby.jpeg" alt="Crossby logo with a multicolored suspension bridge" width="400" />
</p>

Ask another coding agent a question, hand off your session to another tool, or sync your setup from the coding agent you already use. Crossby also gives you a terminal and Python interface for launching agents, sharing configuration, and writing portable hooks.

Claude Code · Codex CLI · Cursor · Grok Build · GitHub Copilot CLI · OpenCode · Antigravity CLI

| | |
| --- | --- |
| **Ask** | `crossby ask codex "Is there a race in invalidate()?"`: one question to another agent, with reported read-only controls |
| **Continue** | `crossby handoff --from claude --to codex`: carry a session into another tool |
| **Launch** | `crossby launch --tool cursor --plan`: one set of flags for every tool |
| **Carry** | `crossby sync --from claude`: your setup, translated into each tool's format, and revocable |
| **Guard** | `crossby.hooks`: one hook script, every agent's hook format |
| **Build** | `crossby.api`: headless, plan and read-only sessions where supported |

## Use Crossby in your coding agent

```bash
uv tool install crossby    # or: pipx install crossby, pip install crossby
crossby setup              # run in your project to install the skills
```

Requires Python 3.11+ and at least one configured coding tool. Open or reload the project in your host, then try a prompt:

| Skill | Try asking |
| --- | --- |
| `crossby-ask` | “Use Crossby to ask Codex why this test might be hanging.” |
| `crossby-handoff` | “Prepare a handoff of this Claude Code session for Codex so I can review it before switching.” |
| `crossby-sync` | “Preview syncing my Claude Code skills into Grok Build.” |

Use `$crossby-ask` in Codex, `/crossby-ask` in Claude Code or
Antigravity CLI, or name the skill in your prompt. Install for one host with
`crossby setup --tool codex`. Setup leaves `.crossby.yml` alone and preserves
existing skill files unless you explicitly use `--force`. [Skill setup](https://github.com/ivanviragine/crossby/blob/main/docs/configuration.md#agent-skills)

Run `crossby doctor` to check installed CLI versions against the read-only minimums and inspect the project's Crossby skill files. It uses the same executable selection as the adapters, including Cursor's versioned home installation. Version checks share ten seconds.
Add `--accounts` to check sign-in signals through supported usage readers or `--json` for automation.
Unknown account status gives no assurance that a model is available.
Antigravity CLI uses the `agy` executable and the tool ID `antigravity-cli`.

Run `crossby` with no arguments for the interactive terminal menu.

## Ask another agent

```bash
crossby ask codex "Is there a race in src/cache.py invalidate()?"
git diff | crossby ask claude -
```

The answer comes from a fresh session under that tool's own read-only mode, and crossby reports which channels were really blocked (`enforced`, `not_enforced` or `unknown`) instead of assuming. `--require-blocked CHANNEL` refuses to start unless a channel is blocked. [More](https://github.com/ivanviragine/crossby/blob/main/docs/ask.md)

For a discussion, install [Comitia](https://github.com/ivanviragine/comitia) separately with
`uv tool install comitia`. With Claude Code, try
`comitia check second-opinion --goal "What assumption should we test first?"`.
Move older panels to [Comitia 2 recipes](https://github.com/ivanviragine/comitia#upgrading-from-0x).
For managed code reviews, see [Magoo](https://github.com/ivanviragine/magoo-pr).

## Continue in another tool

```bash
crossby handoff --from claude --to codex
```

Crossby summarizes a session from Claude Code, Codex, Grok Build or legacy Cursor, Copilot, or Antigravity CLI and starts the other tool with it. [Handoff guide](https://github.com/ivanviragine/crossby/blob/main/docs/handoff.md)

## Launch any tool the same way

```bash
crossby launch --tool codex --model gpt-6-sol --effort high --plan
crossby launch --scene pr-review    # only the skills, agents and MCP servers this task needs
```

Model, effort, plan mode and autonomy (`--accept-edits`, `--auto`, `--yolo`) map to each tool's own flags. [Launch](https://github.com/ivanviragine/crossby/blob/main/docs/launch.md) · [Scenes](https://github.com/ivanviragine/crossby/blob/main/docs/scenes.md)

## Check current account usage

```bash
crossby usage
crossby usage --tool claude --tool grok --json
```

Read the signed-in account's quota windows for Claude Code, Codex, GitHub Copilot,
Antigravity CLI, and Grok Build. Cursor has its own row and shows the plan
reported by the standalone Cursor CLI. The terminal groups windows by tool and shows the
time until each reset. Usage above 80%, 90%, and 95% gets one, two, and three
warning icons, respectively. JSON output includes the source and observation time
for each reading. Each detected tool reports its own availability, so one failed query
still leaves the other readings visible. Tools whose CLI is not installed are
omitted unless explicitly requested with `--tool`; if no supported CLI is
installed, the command exits non-zero and prints `No supported AI CLIs found.`
(or `[]` with `--json`). The command exits successfully if at least
one tool reports quota or a plan, including a plan-only Cursor reading. When a provider reports the used and total amounts,
Crossby shows them alongside the percentage and labels the provider's unit.

To estimate how many comparable runs fit within the included quota, specify a
native model and the workflow name used in your recorded usage history.

```bash
crossby usage --tool grok --model composer-2.5 --workflow review
```

Use `--directory` for the native launch directory and pass `--effort` or
`--diff-lines` when the recorded workload uses them. The preview makes no model
calls. Its estimate needs a verified quota window and comparable measurements.
See the [capacity preview guide](https://github.com/ivanviragine/crossby/blob/main/docs/usage-history.md#previewing-quota-for-a-candidate).

Claude Code can report rolling quotas or spend limits, depending on the account.
Crossby asks Claude for structured usage without starting a model turn and falls
back to `/usage` on older clients. For a signed-in Claude.ai subscription, try
`crossby usage --tool claude --model claude-sonnet-5.6` to preview the shared
and model-specific limits. Paid spend and text-only readings cannot establish
included capacity. Codex reports monthly credits or spend limits
when the account provides them.

To see Cursor's used amount and included limit when its dashboard reports them,
save the `GetCurrentPeriodUsage` JSON response body from the signed-in billing
dashboard's Network tab. Pass the response body alone to Crossby.

```bash
crossby usage --tool cursor --tool grok --cursor-usage-file cursor-usage.json
```

The Cursor row is marked as a saved reading and requires a current billing
period. An X Subscription can share a weekly quota across the two clients.
[Billing dashboard](https://grok.com/dashboard/billing) · [Usage and limits](https://docs.grok.com/build/agents-window/help/models-and-usage/usage-limits)

### macOS menu bar & mobile PWA

Install the native SwiftUI/AppKit menu bar app ([docs](https://github.com/ivanviragine/crossby/blob/main/macos/CrossbyUsageBar/README.md)) on macOS 14+ with Swift Command Line Tools (`xcode-select --install`):

```bash
crossby bar install
# or without cloning:
curl -fsSL https://raw.githubusercontent.com/ivanviragine/crossby/main/macos/CrossbyUsageBar/install.sh | bash
```

It builds locally (no Xcode or Gatekeeper prompt) and displays inline `session/overall%` quotas, reset-horizon colors, provider links, and synced tool ordering. For iOS/Android access without opening inbound ports, deploy the optional free-tier Cloudflare Worker + D1 relay and installable PWA in [`relay/`](https://github.com/ivanviragine/crossby/blob/main/relay/README.md) with Keychain-stored `ADMIN_TOKEN` and one-time QR pairing (`/#pair=...`).

## Report usage across projects

```bash
crossby stats --all-projects
crossby stats --all-projects --group-by day
crossby stats --all-projects --group-by provider --json
crossby stats --all-projects --insights --plans ~/plans.json
crossby stats --all-projects --project . --reconcile owner.json --group-by tool
crossby stats --all-projects --project . --since 2026-12-01 --json
```

`crossby usage` shows the US monthly list price for recognized account tiers.
For a calculation, give `--plans` the billing dates and the share attributable
to this history. Specify a tier, pass `--detect-plans` for the current period,
or override the price with `fee_usd`. The report labels each source.

Crossby reports metadata recorded by apps using the shared usage API. Linked
Git worktrees share a project, and reported invocation totals stay separate
from cumulative native session readings. Use `crossby stats TRANSCRIPT` or
`crossby stats --session ID --tool TOOL` to inspect one session.
[Usage history guide](https://github.com/ivanviragine/crossby/blob/main/docs/usage-history.md)

## Carry your setup

```bash
crossby sync --plan --from claude    # see what would be written
crossby sync --from claude
```

Hooks, MCP servers, permissions and subagents are translated into each tool's own format, with Codex TOML, environment-variable syntax and auth headers handled. crossby removes only what it wrote itself. [More](https://github.com/ivanviragine/crossby/blob/main/docs/sync.md)

## One guard, every agent

Claude Code, Codex, Cursor, Copilot and Antigravity CLI each send a hook its input in their own shape and expect the decision back in their own. `crossby.hooks` reads all five and answers in the right one, and a deny exits non-zero wherever the tool allows it, so a guard fails closed.

```python
import sys

from crossby.hooks import AIToolID, HookDecision, emit_decision, output_dialect_for, parse_event

event = parse_event(sys.stdin.read())
tool = AIToolID(sys.argv[1])    # registered per tool: guard.py claude, guard.py cursor, ...
blocked = event.is_write and "migrations/" in (event.file_path or "")
decision = HookDecision.deny("migrations/ is generated.") if blocked else HookDecision.allow()

out = emit_decision(decision, output_dialect_for(tool), event=event.event)
sys.stdout.write(out.stdout)
sys.stderr.write(out.stderr)
sys.exit(out.exit_code)
```

[Hooks](https://github.com/ivanviragine/crossby/blob/main/docs/hooks.md)

## Build on it

Read provider usage from an exact native session or a recognized export with the
[interactive accounting API](https://github.com/ivanviragine/crossby/blob/main/docs/interactive-usage.md). Missing evidence remains
unavailable; native session totals are cumulative across resumes.

```python
from pathlib import Path

from crossby.api import AskRequest, CliBackend, ProjectWorkspace, ask

result = ask(AskRequest(backend=CliBackend(tool="codex"), prompt="Review this diff", workspace=ProjectWorkspace(path=Path("."))))
print(result.text, result.restrictions)
```

Unattended and brokered headless sessions, native plan collection and persona folders, on every CLI, with tested minimum versions. [Python API](https://github.com/ivanviragine/crossby/blob/main/docs/python-api.md) · [Headless sessions](https://github.com/ivanviragine/crossby/blob/main/docs/headless.md) · [Plan mode](https://github.com/ivanviragine/crossby/blob/main/docs/plan-mode.md)

## Honest by default

crossby tells you what was enforced and what was not, never deletes what it did not write, and refuses only what you asked it to require.

## What crossby supports

crossby drives eight tools, but **not every tool does every job.** The tables below are the source of truth for every support claim in this README.

### Direct sync targets

The Agents checkmarks describe definition portability, independently of
[runtime subagent readiness](https://github.com/ivanviragine/crossby/blob/main/docs/headless.md#runtime-subagent-readiness).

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
handling, see [Launching Grok Build](https://github.com/ivanviragine/crossby/blob/main/docs/launch.md#grok-build-and-legacy-cursor).

- **OpenCode and VS Code are launch adapters, not sync targets.** crossby can launch them (and hand off *to* them), but neither has its own sync writer, so a sync never targets them directly. (One shared-file caveat: Copilot's MCP config lives at `.vscode/mcp.json`, so a sync *to Copilot* does write into that workspace file — as the Copilot target, not a VS Code one.)
- **The Antigravity IDE consumes the CLI's configuration transitively.** It reads the same project-level `.agents/` layout as **Antigravity CLI** (`AGENTS.md`, `.agents/skills`, `.agents/agents`, `.agents/mcp_config.json`), so syncing to `antigravity-cli` provisions the IDE too. There is no separate IDE sync target.
- **"✓ auto" vs "manual" handoff.** For CLI targets, crossby launches the tool with the handoff summary pre-loaded as the initial prompt. GUI tools (VS Code, Antigravity IDE) can't take an initial message, so crossby **writes the handoff file and prints its path for you to open by hand** — it does not launch them with the context loaded.

Per-tool flag mappings and adapter internals live in [CONTRIBUTING.md](https://github.com/ivanviragine/crossby/blob/main/CONTRIBUTING.md#tool-reference).

## Documentation

- [Releases](https://github.com/ivanviragine/crossby/blob/main/docs/releases.md) — release approval, publishing, setup and recovery.
- [Sync](https://github.com/ivanviragine/crossby/blob/main/docs/sync.md) — what gets synced, strategies, manual-fix blocks, revocation.
- [Scenes](https://github.com/ivanviragine/crossby/blob/main/docs/scenes.md) — task-shaped scenes, session-scoped launches, isolated worktrees, authoring.
- [Handoff](https://github.com/ivanviragine/crossby/blob/main/docs/handoff.md) — continue a session in another tool.
- [Ask](https://github.com/ivanviragine/crossby/blob/main/docs/ask.md) — questions, instructions files, and read-only profiles.
- [Python API](https://github.com/ivanviragine/crossby/blob/main/docs/python-api.md) — `crossby.api`, persona folders, what each read-only profile blocks.
- [Launch](https://github.com/ivanviragine/crossby/blob/main/docs/launch.md) — launch flags, autonomy modes, model translation, the Codex sandbox.
- [Headless](https://github.com/ivanviragine/crossby/blob/main/docs/headless.md) — managed headless sessions, the verified support matrix, subagent readiness.
- [Plan mode](https://github.com/ivanviragine/crossby/blob/main/docs/plan-mode.md) — native plan mode, collected plan sessions, interactive planning.
- [Hooks](https://github.com/ivanviragine/crossby/blob/main/docs/hooks.md) — `crossby.hooks`, one guard script for every agent's hook dialect.
- [Browser terminal](https://github.com/ivanviragine/crossby/blob/main/docs/ui.md) — launch with `crossby ui` or [attach to one application-owned terminal](https://github.com/ivanviragine/crossby/blob/main/docs/python-api.md#attach-to-a-running-terminal).
- [macOS menu bar app](https://github.com/ivanviragine/crossby/blob/main/macos/CrossbyUsageBar/README.md) — native SwiftUI/AppKit menu bar widget backed by `crossby usage --json`.
- [Mobile usage relay & PWA](https://github.com/ivanviragine/crossby/blob/main/relay/README.md) — optional Cloudflare Worker + D1 outbound-only relay, QR pairing, and installable iOS/Android PWA.
- [Configuration](https://github.com/ivanviragine/crossby/blob/main/docs/configuration.md) — `.crossby.yml`, updating installed tools, the agent runbook.
- [CONTRIBUTING.md](https://github.com/ivanviragine/crossby/blob/main/CONTRIBUTING.md) — architecture, how to add a new tool, per-tool flag reference, release process.
- Evidence and audits: [unattended headless sessions](https://github.com/ivanviragine/crossby/blob/main/docs/unattended-headless-verification.md), [brokered sessions](https://github.com/ivanviragine/crossby/blob/main/docs/brokered-headless-verification.md), [native plan launch](https://github.com/ivanviragine/crossby/blob/main/docs/native-plan-launch-verification.md), [Codex terminal plan](https://github.com/ivanviragine/crossby/blob/main/docs/codex-terminal-plan-verification.md), [isolated scene launches](https://github.com/ivanviragine/crossby/blob/main/docs/isolated-scene-launches.md), [MCP activation](https://github.com/ivanviragine/crossby/blob/main/docs/mcp-activation-discovery.md), [MCP environment references](https://github.com/ivanviragine/crossby/blob/main/docs/mcp-environment-references.md).

## Contributing

Issues and PRs welcome. See [CONTRIBUTING.md](https://github.com/ivanviragine/crossby/blob/main/CONTRIBUTING.md) for development setup and architecture.

## License

MIT
