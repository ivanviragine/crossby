# Install the coding tools

Start with the [copyable prompt](#install-with-an-assistant) or
[install the four commands together](#install-the-four-commands-together).
For model calls, choose [one AI CLI](#choose-an-ai-cli) you already have
access to. You can install project skills and explore local features before
connecting an AI account.

## Install with an assistant

Paste this into a coding assistant with terminal access in your target
project. You can replace the first line with the name of just one tool.

```text
Help me set up CROSSBY, WADE, Comitia and Magoo for this project.

Check my OS and shell (including WSL), project root, PATH, uv, Git, gh,
existing installations and AI CLIs. Ask which coding host and workflow I
want if unclear. Show the plan and get my approval before making changes.

On a fresh machine use the official uv installer if needed, then run
uv tool install --python 3.13 --with-executables-from wade-cli,comitia,magoo-pr crossby

If I requested one project, use uv tool install with only its package
(crossby, wade-cli, comitia or magoo-pr). Preserve existing installations.
Never force an upgrade or change my shell profile without permission.

If I supplied matching source checkouts for the suite, run this instead
from their parent directory, replacing the target path and host ID.
python3 crossby/scripts/setup-suite.py --sources . --path "<project>" --tool <host> --preview
Review the plan with me before removing --preview. Use Python 3.11+.
On native Windows explain the limits on WADE and browser terminals.

For AI work, reuse a compatible CLI. If I need one, recommend ONE that
supports my workflow. Show its official download link, platform-specific
command and sign-in steps. Let me sign in privately. Never request or
display credentials. Ask separately before account queries, personal
registration, hooks, overwrites or any model call that could use quota.

Verify each requested command with --version. Check --help before using
new flags. Use crossby doctor if available. When supported, also run
crossby setup --suite --check. For a single project, use its own inspection.
Report what works, what is blocked and the next command for each gap.
Distinguish skills, browser features, AI calls and GitHub access.
```

## Install the four commands together

For a **fresh install**, use [uv](https://docs.astral.sh/uv/getting-started/installation/).
On macOS with Homebrew run `brew install uv`. On Windows with WinGet run
`winget install --id=astral-sh.uv -e`. On Linux or WSL, review the
[standalone installer](https://docs.astral.sh/uv/getting-started/installation/)
and run `curl -LsSf https://astral.sh/uv/install.sh | sh` if appropriate.
Open a new terminal and check `uv --version`.

```sh
uv tool install --python 3.13 --with-executables-from wade-cli,comitia,magoo-pr crossby
```

This uses [uv's shared tool environment](https://docs.astral.sh/uv/guides/tools/)
to expose all four commands. It installs no AI clients, project skills or
hooks. If the commands are missing, check `uv tool dir --bin` and the
terminal's PATH. `uv tool update-shell` can edit shell startup files.
Restart the editor if it inherited an old PATH.

**Already installed something?** Check `uv tool list` and where your shell
finds each command before changing it. Skip the combined command if it would
replace an existing install. For the new checks from matching checkouts use
[the source installer](../README.md#set-up-all-four-tools) in its own
environment. The published CROSSBY 0.97.0, WADE 2.8.2,
Comitia 2.7.0 and Magoo 0.35.0 builds predate these checks. A source checkout is optional for the released CLIs.

### Install just one project

| Project | Package command | Check the executable | Inspect with the new builds |
| --- | --- | --- | --- |
| [CROSSBY](https://github.com/ivanviragine/crossby) | `uv tool install crossby` | `crossby --version` | `crossby setup --check` |
| [WADE](https://github.com/ivanviragine/wade) | `uv tool install wade-cli` | `wade --version` | `wade init --check-only` |
| [Comitia](https://github.com/ivanviragine/comitia) | `uv tool install comitia` | `comitia --version` | `comitia setup --check` |
| [Magoo](https://github.com/ivanviragine/magoo-pr) | `uv tool install magoo-pr` | `magoo --version` | `magoo setup --check` |

Individual installs have separate Python environments. Each uses its own
CROSSBY library. For shared setup, the commands must be installed together.

## Choose an AI CLI

If you're unsure where to begin, Claude Code or Codex can each cover
CROSSBY Ask, WADE assessment, a single-tool Comitia plan and a Magoo
review. Mixed recipes need each selected tool. Your skill host can be
different from the tool that answers.

Use the links for official downloads and alternatives. Pick **one row**.
Commands that pipe a download to a shell execute vendor code. Review the
script before running it. npm commands need [Node.js and npm](https://nodejs.org/en/download).
Copilot's npm package needs Node.js 22 or later. In WSL, install and sign
in inside Linux. A Windows installer does not guarantee native support for
the [suite's terminal or file operations](../README.md#platform-support).

| CLI and official guide | macOS, Linux or WSL | Native Windows PowerShell | Sign in privately |
| --- | --- | --- | --- |
| [Codex](https://github.com/openai/codex#installing-and-running-codex-cli) | `npm install -g @openai/codex` | Same npm command | `codex login` |
| [Claude Code](https://code.claude.com/docs/en/quickstart) | `curl -fsSL https://claude.ai/install.sh \| bash` | `winget install Anthropic.ClaudeCode` | `claude auth login` |
| [Antigravity CLI](https://antigravity.google/docs/getting-started/?tab=cli) | `curl -fsSL https://antigravity.google/cli/install.sh \| bash` | `irm https://antigravity.google/cli/install.ps1 \| iex` | `agy login` |
| [GitHub Copilot CLI](https://docs.github.com/en/copilot/how-tos/copilot-cli/set-up-copilot-cli/install-copilot-cli) | `npm install -g @github/copilot` | `winget install GitHub.Copilot` | `copilot login` |
| [Grok Build](https://docs.grok.com/build/overview) | `curl -fsSL https://x.ai/cli/unified/install.sh \| bash` | `irm https://x.ai/cli/unified/install.ps1 \| iex` | Start `grok` |
| [Legacy Cursor](https://docs.grok.com/build/agents-window/cloud-agent/self-hosted/worker-reference#install-cursor-agent) | `curl https://cursor.com/install -fsS \| bash` | No verified command here | Check the alias below first |
| [OpenCode](https://opencode.ai/docs/) | `npm install -g @opencode/cli` | Same npm command | `opencode auth login` |

**Cursor and Grok** can take over the same command names. Run
`cursor-agent --version` before changing an installation. For a date-based
Cursor build use `cursor-agent login`. If it reports Grok, use `grok`.
Avoid installing both over existing aliases.

**OpenCode** now distributes v2. The CROSSBY read-only profile was verified
against 1.19.5. Review the [v2 migration guide](https://opencode.ai/docs/migrate-v1/)
before upgrading. Verify your provider with `opencode auth list`. The
automatic account check cannot confirm OpenCode access.

## Verify the workflow

1. Reopen the terminal in the target project. Check the chosen binary
   with `--version`. Use [`codex login status`](https://learn.chatgpt.com/docs/auth),
   [`claude auth status`](https://code.claude.com/docs/en/cli-reference) or
   [`agy login --status`](https://antigravity.google/docs/install/?tab=cli)
   for those clients. Keep the output private.
2. Run `crossby doctor` to inspect CLI versions. On matching builds use
   `crossby tools install-guide --tool codex` for offline installation
   instructions and `crossby setup --suite --check` for feature checks.
   Add `--accounts` to a check only if you want provider and GitHub queries.
   A positive signal cannot guarantee access to a model or quota.
3. For Git workflows, install [Git](https://git-scm.com/install/) and check
   `git --version`. Magoo reviews need Git 2.41+ and a commit. For GitHub
   operations install [GitHub CLI](https://cli.github.com/) with
   `brew install gh`, `winget install --id GitHub.cli --source winget` or the
   [Linux instructions](https://github.com/cli/cli/blob/trunk/docs/install_linux.md).
   Run `gh auth login` and `gh auth status`. Copilot sign-in is separate.
4. For project skills on matching builds, review
   `crossby setup --suite --tool codex --check` and run it without
   `--check` when ready. Skip this if the source installer already set up
   the project. Reload the coding host. WADE personal registration is
   optional and uses its own confirmation.
