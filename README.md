# crossby

**Use every coding agent as if it were one tool.**

https://github.com/user-attachments/assets/a71b20a4-f802-485f-ae76-ab6343c7cf94

<p align="center"><sub>The real app and commands, with sample limits, scripted agent replies and shortened output.</sub></p>

You use more than one coding agent. Each has its own limits, settings and commands, and when one runs out in the middle of a task, you start explaining everything again in the next.

Crossby connects them. See which agent has room, hand it your session, ask another for a second opinion, and use one setup, one set of guards and one set of flags in all of them.

Claude Code · Codex CLI · Cursor · Grok Build · GitHub Copilot CLI · OpenCode · Antigravity CLI

## When an agent is about to run out

1. **See it coming.** `crossby bar install` puts your limits in the Mac menu bar. Anywhere else, run `crossby usage`.
2. **Hand over the work.** `crossby handoff --from claude --to codex` sums up the session and starts Codex with it.
3. **Keep your setup.** `crossby sync --from claude --to codex` carries over your rules, skills, subagents, hooks and MCP servers.

## Install

[Install all four tools](https://github.com/ivanviragine/crossby/blob/main/docs/install.md#install-the-four-commands-together) · [Copy the suite install prompt](https://github.com/ivanviragine/crossby/blob/main/docs/install.md#install-with-an-assistant) · [AI CLI downloads and sign-in](https://github.com/ivanviragine/crossby/blob/main/docs/install.md#choose-an-ai-cli)

For Crossby alone, use **Python 3.11+** and [uv](https://docs.astral.sh/uv/getting-started/installation/) or pipx. Run the checks from your project root.

```bash
uv tool install crossby           # or pipx install crossby
crossby doctor                    # find coding tools and check their versions
crossby setup --check             # see what's ready before installing skills
```

**Before signing in**, you can install [project skills](#use-it-inside-your-coding-agent) and validate configuration. Sync needs a detectable tool. To ask a model or summarize a handoff, sign in to the CLI that will answer. Each tool uses its own account and quota.

[Sign-in commands and minimum versions](https://github.com/ivanviragine/crossby/blob/main/docs/tools.md#sign-in-and-minimum-versions) · [Platform support](https://github.com/ivanviragine/crossby/blob/main/docs/install.md#platform-support)

<details>
<summary>Ask a coding assistant to install CROSSBY</summary>

```text
Set up CROSSBY for this project. Check my OS, uv, PATH and existing installs.
Show the plan and ask before changes. If Crossby is missing, install it
with uv tool install crossby after approval.
Run crossby --version, crossby doctor and crossby setup --check in the
project root. Tell me what works and what each missing prerequisite affects.
If I want skills, confirm my host. Ask before installing them with
crossby setup --tool codex (replace codex with my host). Then remind me
to reload the host.
For AI work, run crossby tools install-guide for official install and
sign-in instructions. Let me sign in privately. Ask separately before
account queries, overwrites or model calls.
```

</details>

## What you can do with it

| You want to | Run |
| --- | --- |
| See what's left on your accounts | `crossby usage` |
| Continue a session in another tool | `crossby handoff --from claude --to codex` |
| Get a second opinion | `crossby ask codex "Is there a race in invalidate()?"` |
| Use one setup in every tool | `crossby sync --from claude` |
| Start any tool with the same flags | `crossby launch --tool cursor --plan` |
| Load only what a task needs | `crossby launch --scene pr-review` |
| Use the agents in a browser | `crossby ui` |
| Write one guard for every agent | [`crossby.hooks`](#one-guard-every-agent) |
| Call agents from Python | [`crossby.api`](#build-on-it) |

## See your limits without opening anything

<p align="center">
  <img src="https://raw.githubusercontent.com/ivanviragine/crossby/main/docs/assets/crossby-usage.png" alt="The Crossby menu bar strip and panel next to the phone view, both showing sample limits for Claude Code, Codex, GitHub Copilot and Grok Build" width="800" />
</p>

```bash
crossby bar install    # macOS 14+ with the Swift 6 command line tools
```

Each tool's session and overall use sits in the menu bar and turns amber, orange, then red as it fills up. Click it to see when each limit resets. The app is built on your own Mac and gets its numbers from `crossby usage`.

To check from your phone, deploy the optional [relay](https://github.com/ivanviragine/crossby/blob/main/relay/README.md) to your own Cloudflare account and scan a QR code. The phone view is read-only. [More on limits](https://github.com/ivanviragine/crossby/blob/main/docs/usage.md)

## Continue in another tool

```bash
crossby handoff --from claude --to codex
```

Crossby reads the session, writes a short handoff file with the task, decisions, changed files and next steps, then starts the other tool with it. Add `--no-launch` to read the file first.

**Already out of quota?** The tool you're leaving normally writes the summary. Add `--summarizer-tool codex` to let the next one do it. [Handoff guide](https://github.com/ivanviragine/crossby/blob/main/docs/handoff.md)

## Ask another agent

```bash
crossby ask codex "Is there a race in src/cache.py invalidate()?"
git diff | crossby ask claude -
```

You get an answer from a fresh session in that tool's own read-only mode. Crossby tells you which protections were really in place, and `--require-blocked CHANNEL` refuses to start without the ones you name. [How asking works](https://github.com/ivanviragine/crossby/blob/main/docs/ask.md)

## Carry your setup

```bash
crossby sync --plan --from claude --to codex    # preview, writes nothing
crossby sync --from claude --to codex
```

Rules, skills, subagents, hooks and MCP servers are translated into each tool's own format. Leave out `--to` to sync every other supported tool Crossby finds, unless you've [set a default target](https://github.com/ivanviragine/crossby/blob/main/docs/sync.md#choosing-the-target). When something has no exact match, Crossby marks it for you to check. It only removes what it wrote itself. [Sync guide](https://github.com/ivanviragine/crossby/blob/main/docs/sync.md) · [What each tool supports](https://github.com/ivanviragine/crossby/blob/main/docs/tools.md#direct-sync-targets)

## Launch any tool the same way

```bash
crossby launch --tool codex --plan
crossby launch --scene pr-review    # a scene you define in .crossby.yml
```

Model, effort, plan mode and autonomy (`--accept-edits`, `--auto`, `--yolo`) become each tool's own flags. A **scene** narrows a session to the skills, servers and permissions a task needs, as far as each tool allows. [Launch options](https://github.com/ivanviragine/crossby/blob/main/docs/launch.md) · [Scenes](https://github.com/ivanviragine/crossby/blob/main/docs/scenes.md)

## One guard, every agent

Claude Code, Codex, Cursor, Copilot and Antigravity CLI each describe an action to a hook in their own way, and expect the answer in their own way. `crossby.hooks` handles all five, so you write the rule once. A deny exits non-zero wherever the tool allows it.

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

[Hooks guide](https://github.com/ivanviragine/crossby/blob/main/docs/hooks.md)

## Build on it

```python
from pathlib import Path

from crossby.api import AskRequest, CliBackend, ProjectWorkspace, ask

result = ask(AskRequest(backend=CliBackend(tool="codex"), prompt="Review this diff", workspace=ProjectWorkspace(path=Path("."))))
print(result.text, result.restrictions)
```

Install `crossby` in the Python environment that runs your script. A `uv tool` installation keeps its packages separate. [Python API](https://github.com/ivanviragine/crossby/blob/main/docs/python-api.md) · [Headless sessions](https://github.com/ivanviragine/crossby/blob/main/docs/headless.md) · [Plan mode](https://github.com/ivanviragine/crossby/blob/main/docs/plan-mode.md)

## Use it inside your coding agent

```bash
crossby setup --tool codex    # run in the project root, with your own tool's ID
```

| Skill | Try asking |
| --- | --- |
| `crossby-ask` | “Use Crossby to ask Codex why this test might be hanging.” |
| `crossby-handoff` | “Prepare a handoff of this Claude Code session for Codex so I can review it before switching.” |
| `crossby-sync` | “Preview syncing my Claude Code skills into Grok Build.” |

Start a fresh session after setup. Files you've already changed are kept unless you use `--force`. [Skill setup](https://github.com/ivanviragine/crossby/blob/main/docs/configuration.md#agent-skills)

## Honest by default

Crossby tells you what was enforced and what was not, never deletes what it did not write, and refuses only what you asked it to require.

## What works with each tool

| Tool | Limits | Ask | Hand off from | Hand off to | Sync to |
| --- | :---: | :---: | :---: | :---: | :---: |
| Claude Code | ✓ | ✓ | ✓ | ✓ | ✓ |
| Codex CLI | ✓ | ✓ | ✓ | ✓ | ✓ |
| GitHub Copilot CLI | ✓ | ✓ | ✓ | ✓ | ✓ |
| Antigravity CLI | ✓ | ✓ | ✓ | ✓ | ✓ |
| Grok Build | ✓ | ✓ | ✓ | ✓ | Skills, pre-tool hooks |
| Cursor (legacy CLI) | Plan name | ✓ | ✓ | ✓ | ✓ |
| OpenCode | — | ✓ | — | ✓ | — |

Crossby can also open VS Code and the Antigravity IDE. Permissions sync only to Claude Code and Cursor. [Full details and exceptions](https://github.com/ivanviragine/crossby/blob/main/docs/tools.md)

## Works with Crossby

- [Comitia](https://github.com/ivanviragine/comitia) gets several agents to discuss a question before you decide.
- [Magoo](https://github.com/ivanviragine/magoo-pr) reviews code and challenges its own findings before you see them.
- [WADE](https://github.com/ivanviragine/wade) keeps track of your agents' work and takes a task through to a reviewed PR.

### Set up all four tools

For a fresh install, one command adds Crossby, WADE, Comitia and Magoo. If you have any of them already, [check your installations first](https://github.com/ivanviragine/crossby/blob/main/docs/install.md#install-the-four-commands-together).

```sh
uv tool install --python 3.13 --with-executables-from 'wade-cli>=2.9.0,comitia>=2.8.0,magoo-pr>=0.36.0' 'crossby>=0.99.0'
```

From the project root, replace `codex` with your skill host in both commands. Review the plan before installing. WADE registration is optional and separate.

```sh
crossby setup --suite --tool codex --check
crossby setup --suite --tool codex
```

Reload the host to discover the skills. [Copy the assistant prompt](https://github.com/ivanviragine/crossby/blob/main/docs/install.md#install-with-an-assistant) · [Choose an AI CLI](https://github.com/ivanviragine/crossby/blob/main/docs/install.md#choose-an-ai-cli)

## Documentation

- [Install](https://github.com/ivanviragine/crossby/blob/main/docs/install.md) — one tool or all four, prerequisite reports, platform support.
- [Supported tools](https://github.com/ivanviragine/crossby/blob/main/docs/tools.md) — sign-in, minimum versions, and what each tool can sync, launch and hand off.
- [Account limits](https://github.com/ivanviragine/crossby/blob/main/docs/usage.md) — `crossby usage`, the menu bar app and the phone view.
- [Usage history](https://github.com/ivanviragine/crossby/blob/main/docs/usage-history.md) — what past runs used, across projects.
- [Interactive usage](https://github.com/ivanviragine/crossby/blob/main/docs/interactive-usage.md) — read one native session's usage from Python.
- [Releases](https://github.com/ivanviragine/crossby/blob/main/docs/releases.md) — release approval, publishing, setup and recovery.
- [Sync](https://github.com/ivanviragine/crossby/blob/main/docs/sync.md) — what gets synced, strategies, manual-fix blocks, revocation.
- [Scenes](https://github.com/ivanviragine/crossby/blob/main/docs/scenes.md) — task-shaped scenes, session-scoped launches, isolated worktrees, authoring.
- [Handoff guide](https://github.com/ivanviragine/crossby/blob/main/docs/handoff.md) — continue a session in another tool.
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
