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

## Install and check your setup

[Copy the suite install prompt](https://github.com/ivanviragine/crossby/blob/main/docs/install.md#install-with-an-assistant) · [AI CLI downloads and sign-in commands](https://github.com/ivanviragine/crossby/blob/main/docs/install.md#choose-an-ai-cli)

<details>
<summary>Ask a coding assistant to install CROSSBY</summary>

```text
Set up CROSSBY for this project. Check my platform, existing tools and PATH.
If missing, show the plan and ask before running this command.
uv tool install crossby
Verify crossby --version and check its help for available setup checks.
If my workflow needs AI, help me choose one supported CLI and show its
official install command. Let me sign in privately. Ask before changing
project files, enabling hooks, querying accounts or making model calls.
```

</details>

Crossby requires **Python 3.11+**. [Install uv](https://docs.astral.sh/uv/getting-started/installation/) for the commands below.
You can install Crossby, copy project skills
and run `crossby sync --validate-target` without an AI CLI or provider account.

```bash
uv tool install crossby           # or pipx install crossby
crossby --version
crossby doctor                    # inspect CLI versions and project skills
```

In CROSSBY 0.99.0 and later, `crossby tools install-guide` prints the official download
links and platform commands offline. Add `--tool codex` to see one client.

For a model response, install **one CLI for each tool you intend to call**.
Start it in the same environment as Crossby, sign in or configure its provider,
and check access to the model and project. Make the CLI available on `PATH`.
Each tool uses its own credentials and quotas. Check the CLI separately from
any desktop app.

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
paid quota. [Read-only profiles](https://github.com/ivanviragine/crossby/blob/main/docs/ask.md#read-only-profiles)
explain the default version checks and limits.

### Set up all four tools

**For a fresh install of the published CLIs**, run one command. This
[uv option](https://docs.astral.sh/uv/guides/tools/) exposes the four
commands together. It leaves skills, AI clients and sign-ins to you.

```sh
uv tool install --python 3.13 --with-executables-from 'wade-cli>=2.9.0,comitia>=2.8.0,magoo-pr>=0.36.0' 'crossby>=0.99.0'
```

Run `crossby setup --suite --tool codex --check` in the target project.
Review the plan, then omit `--check` to install the skills. If the commands
are already installed, review `uv tool list` before making changes.

**Optional source install**. For a separate environment, use Python 3.11+
and uv. Put four matching, trusted source checkouts side by side as
`crossby`, `wade`, `comitia` and `magoo` (or `magoo-pr`). From that
directory, run this once with your **target** project's root.

```bash
python3 crossby/scripts/setup-suite.py --sources . --path /path/to/project --tool codex
```

On Windows use `py -3.13` in place of `python3`. Add `--preview` to see
the install plan without creating an environment. Omit `--sources .`
to use compatible releases from the package index. The script uses uv to resolve all four packages together
in `~/.crossby/suite`. Use `--env-dir` for a different dedicated
environment. Other installations and shell profiles are left alone.

For this separate environment, put `~/.crossby/suite/bin` first on your shell and coding host's `PATH`
(Windows `%USERPROFILE%\.crossby\suite\Scripts`). For one terminal, run
`source ~/.crossby/suite/bin/activate` or
`& "$HOME\.crossby\suite\Scripts\Activate.ps1"` in PowerShell.
Run these from a project root for future checks or setup.

```bash
crossby setup --suite --tool codex --check         # inspect without installing skills
crossby setup --suite --tool codex --check --json  # inspect features and plan.errors
crossby setup --suite --tool codex --yes           # accept project skills
```

* The suite uses companions in CROSSBY's Python environment. Separate
  uv tool installations support individual checks only.
* `--tool` chooses a **skill host**. Each workflow chooses its own agents.
  Use `all` for every supported host. Copilot has no Comitia skill,
  and OpenCode has no dedicated project skills. For Codex, setup adds
  three CROSSBY skills, Comitia's `discuss` and three Magoo skills.
  Reload the host. Existing edits are preserved.
* WADE is installed and checked. Add `--register-wade` to review
  `wade repo add . --no-hooks` separately. It can install personal skills
  for **all** detected profiles and update an existing hook preference.
  WADE still requests consent even with `--yes`. Run `wade init` separately
  for managed delivery. The suite leaves tracker credentials, delivery
  approval, review defaults and provider logins alone.
* Setup stops on an installer error. Earlier changes remain. Fix the
  reported issue and rerun. The suite never passes `--force`.

### Read a prerequisite report

Use `crossby setup --check`, `wade init --check-only`,
`comitia setup --check` or `magoo setup --check`. Append `--json` to
any check. These commands and `crossby doctor` share
`crossby.prerequisites.inspect_setup` and `format_setup`.

Routine setup checks the platform, Git, terminal support and executable
locations. Explicit checks also run AI clients with `--version`. This can
initialize a local cache. Shared Cursor/Grok aliases need that extra step
to identify the program. Only `--accounts` requests provider usage and
GitHub sign-in signals. It can contact providers. No check sends a model prompt.

A successful inspection can report blocked features. **Available** means
the checked prerequisites passed. **Limited** marks partial support.
**Unknown** means something still needs verification, including an unchecked
or inconclusive account. **Blocked** names a missing requirement.
Check each role of a mixed recipe.

| Product | macOS and Linux | Native Windows |
| --- | --- | --- |
| CROSSBY | Skills and CLI work independently of the PTY browser launcher. Menu bar is macOS only. | Experimental file setup. No browser terminal or isolated terminal capture. |
| WADE | Offline tracking works without AI. Browser jobs need online mode and a PTY. | Registry, personal setup and jobs require unavailable POSIX operations. |
| Comitia | Human-only runs and HTTP browser work without AI or a PTY. | CLI smoke coverage on Python 3.14. Browser and AI flows remain unverified. |
| Magoo | Project skills are independent of reviews. Browser Ask needs a PTY and Claude or Codex. | No browser Ask. Untracked snapshots and file evidence can be incomplete. |

## Use Crossby in your coding agent

```bash
crossby setup --tool codex    # run in the project root, using your host's ID
```

Omit `--tool` to install all three skills in all five project directories.
Codex and Antigravity CLI share a directory. Setup needs write access and
preserves existing bundles unless you use `--force`. It leaves `.crossby.yml`
alone. The host must discover project skills and be able to run `crossby` on
its own `PATH`. Reload the project or start a fresh session.

| Skill | Try asking |
| --- | --- |
| `crossby-ask` | “Use Crossby to ask Codex why this test might be hanging.” |
| `crossby-handoff` | “Prepare a handoff of this Claude Code session for Codex so I can review it before switching.” |
| `crossby-sync` | “Preview syncing my Claude Code skills into Grok Build.” |

Use `$crossby-ask` in Codex, `/crossby-ask` in Claude Code or
Antigravity CLI, or name the skill in your prompt. [Skill setup](https://github.com/ivanviragine/crossby/blob/main/docs/configuration.md#agent-skills)

## Platform support

Skills call the CLI directly. They work independently of the browser terminal.
Run `crossby` in an interactive terminal for the menu.

| Environment | What to expect |
| --- | --- |
| macOS | CLI, skills and browser terminal. The separate menu bar app requires macOS 14+ and Swift 6. |
| Linux | CLI, skills and browser terminal with POSIX pseudo-terminals. CI runs on Ubuntu with Python 3.11–3.13. Check each provider's Linux availability. |
| Native Windows | The browser terminal, terminal attachment, interactive Codex `--plan` and isolated transcript capture require POSIX and are unavailable natively. |
| WSL | Install Crossby and the Linux agent CLIs inside one distribution and sign in there. WSL has no dedicated CI job. |

**Native Windows** remains experimental. Setup now handles Python 3.11
and 3.12 without `os.fchmod` when writing skill ownership markers. Focused
CI jobs exercise startup and file setup. They do not establish host discovery,
interactive agent support or full sync compatibility.

`crossby ui` starts a loopback server and needs a browser. The page can open
with an empty launcher when no terminal agents are detected. Sign in from a
normal shell first and keep the printed URL private. [Browser terminal](https://github.com/ivanviragine/crossby/blob/main/docs/ui.md)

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

Crossby needs a readable source session and sends its retained context to a
summarizing CLI. By default that is the source tool. Use `--summarizer-tool`
to choose another. `--no-launch` still runs the summarizer, then stops after
writing the file. To continue automatically, install and sign in to the
destination CLI too. [Handoff guide](https://github.com/ivanviragine/crossby/blob/main/docs/handoff.md)

## Launch any tool the same way

```bash
crossby launch --tool codex --plan  # interactive POSIX terminal
crossby launch --scene pr-review    # requires a scene defined in .crossby.yml
```

Model, effort, plan mode and autonomy (`--accept-edits`, `--auto`, `--yolo`) map to each tool's own flags. [Launch](https://github.com/ivanviragine/crossby/blob/main/docs/launch.md) · [Scenes](https://github.com/ivanviragine/crossby/blob/main/docs/scenes.md)

Worktree isolation needs Git, a checkout with a commit and a foreground CLI.
Checking configured checkout filters requires Git 2.43+. A regular launch
with `--transcript` continues without recording if `script` is unavailable.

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

The [menu bar app](https://github.com/ivanviragine/crossby/blob/main/macos/CrossbyUsageBar/README.md)
requires macOS 14+, Swift 6 Command Line Tools (`xcode-select --install`),
and `crossby` on its `PATH`. The default installer uses Git to fetch sources.

```bash
crossby bar install
# or without cloning:
curl -fsSL https://raw.githubusercontent.com/ivanviragine/crossby/main/macos/CrossbyUsageBar/install.sh | bash
```

The app builds locally and displays quota readings from `crossby usage`.
For a read-only view on iOS or Android, deploy the optional [Cloudflare Worker
and D1 relay](https://github.com/ivanviragine/crossby/blob/main/relay/README.md)
and pair the device with the Mac app. The Mac app must be running to refresh
the mobile readings.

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
crossby sync --plan --from claude --to codex
crossby sync --from claude --to codex
```

Sync reads project files and needs no provider login. Preview and apply both
require at least one detected tool executable, even with explicit source and
target IDs. Omit `--to` to target other detected tools by default.
Use `--strategy copy` for rules, agents and skills on filesystems without symlinks.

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

Install `crossby` in the Python environment that runs your scripts or hooks.
A standalone `uv tool` installation keeps its packages in a separate environment.

Read provider usage from an exact native session or a recognized export with the
[interactive accounting API](https://github.com/ivanviragine/crossby/blob/main/docs/interactive-usage.md). Missing evidence remains
unavailable; native session totals are cumulative across resumes.

```python
from pathlib import Path

from crossby.api import AskRequest, CliBackend, ProjectWorkspace, ask

result = ask(AskRequest(backend=CliBackend(tool="codex"), prompt="Review this diff", workspace=ProjectWorkspace(path=Path("."))))
print(result.text, result.restrictions)
```

Unattended, brokered and plan sessions have different requirements.
Brokered Claude and Copilot sessions need `crossby[claude-sdk]` and
`crossby[copilot-sdk]` respectively, in addition to a compatible CLI.
Brokered Copilot requires exactly CLI 1.0.97 with SDK 1.0.21 and protocol 3,
so the same CLI build cannot also meet the default `ask` minimum.
For Copilot, use interactive planning.
[Python API](https://github.com/ivanviragine/crossby/blob/main/docs/python-api.md) · [Headless sessions](https://github.com/ivanviragine/crossby/blob/main/docs/headless.md) · [Plan mode](https://github.com/ivanviragine/crossby/blob/main/docs/plan-mode.md)

## Honest by default

crossby tells you what was enforced and what was not, never deletes what it did not write, and refuses only what you asked it to require.

## What crossby supports

Crossby has seven terminal adapters and two GUI launchers. The GUI launchers
need their own commands (`code` or `antigravity`) and can open a workspace.
Only terminal adapters can answer questions or run in the browser terminal.

### Direct sync targets

The Agents checkmarks describe definition portability, independently of
[runtime subagent readiness](https://github.com/ivanviragine/crossby/blob/main/docs/headless.md#runtime-subagent-readiness).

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
- [Launch](https://github.com/ivanviragine/crossby/blob/main/docs/launch.md) — launch flags, autonomy modes, model names, the Codex sandbox.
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
