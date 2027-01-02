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

Preserve existing installations. Never force an upgrade or change my shell
profile without permission. On native Windows explain the limits on WADE
and browser terminals. Use the official uv installer if needed.

Choose one installation method. For a fresh four-tool install from PyPI, run
uv tool install --python 3.13 --with-executables-from 'wade-cli>=2.9.0,comitia>=2.8.0,magoo-pr>=0.36.0' 'crossby>=0.99.0'

If I requested one project, use uv tool install with just its package.
Run the matching check in the project root.
- crossby    → crossby setup --check
- wade-cli   → wade init --check-only
- comitia    → comitia setup --check
- magoo-pr   → magoo setup --check

If I supplied matching source checkouts for the suite, run this instead
from their parent directory, replacing the target path and host ID.
python3 crossby/scripts/setup-suite.py --sources . --path "<project>" --tool <host> --preview
Review the plan with me before removing --preview. Use Python 3.11+.
The source installer also handles project skills. Skip a second install.

Verify each requested command with --version. Check --help before using
new flags. For the four-tool PyPI install, replace codex in both commands with
my chosen skill host. Use all only if I explicitly request every host.
Run crossby setup --suite --tool codex --check and explain the plan.
If there are blockers, tell me which features they affect. Fix any plan
errors with my permission before proceeding. If I want project skills,
ask before running crossby setup --suite --tool codex and let me confirm
the installer prompt. Remind me to reload my host after installation.

For AI work, reuse compatible CLIs. Start with one when possible. Check
every role in a mixed recipe. Give me official download links, install
commands and sign-in steps for any missing tools. Let me sign in privately.
Never request or display credentials. Ask before account queries, personal
registration, hooks, overwrites or any model call that could use quota.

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
uv tool install --python 3.13 --with-executables-from 'wade-cli>=2.9.0,comitia>=2.8.0,magoo-pr>=0.36.0' 'crossby>=0.99.0'
```

This uses [uv's shared tool environment](https://docs.astral.sh/uv/guides/tools/)
to expose all four commands. It installs no AI clients, project skills or
hooks. If the commands are missing, check `uv tool dir --bin` and the
terminal's PATH. `uv tool update-shell` can edit shell startup files.
Restart the editor if it inherited an old PATH.

**Already installed something?** Check `uv tool list` and where your shell
finds each command before changing it. Skip the combined command if it would
replace an existing install. You can also run
[the source installer](#install-from-source) in its own
environment. Suite setup requires CROSSBY 0.99.0, WADE 2.9.0, Comitia 2.8.0
and Magoo 0.36.0 or later.

### Preview and install project skills

From your project root, replace `codex` with your chosen skill host in
both commands. The first prints a plan without writing skills. The second
asks before installing them. Skip this step if the source installer has
already added the skills.

```sh
crossby setup --suite --tool codex --check
crossby setup --suite --tool codex
```

For automation, add `--json` to the check and inspect `plan.errors`.
Use `--yes` on the install command only after reviewing the plan.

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

### Install from source

For a separate environment, use Python 3.11+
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

### Install just one project

| Project | Package command | Check the executable | Inspect prerequisites |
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
the [suite's terminal or file operations](#platform-support).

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
   instructions. For the full suite, run
   `crossby setup --suite --tool codex --check` with your own host ID.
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

## Read a prerequisite report

Use `crossby setup --check`, `wade init --check-only`,
`comitia setup --check` or `magoo setup --check`. Append `--json` to
any check. These commands and `crossby doctor` share
`crossby.prerequisites.inspect_setup` and `format_setup`.

Routine setup checks the platform, Git, terminal support and executable
locations. Explicit checks also run AI clients with `--version`. This can
initialize a local cache. Shared Cursor/Grok aliases need that extra step
to identify the program. Only `--accounts` requests provider usage and
GitHub sign-in signals. It can contact providers. No check sends a model prompt.

The report starts with how many features can run. **Ready** needs nothing else.
**Check first** lists what to verify, such as an unchecked or inconclusive
account, and which features wait for it. **Missing** names a requirement and
**Works with limits** marks partial support. **Tools** shows the installed ones
with their sign-in, and **Next** the commands that answer open questions.

A successful inspection can report blocked features. With `--json`, each feature
has a state: `available`, `unknown`, `blocked` or `limited`, with every open need
in `needs`. Check each role of a mixed recipe.

| Product | macOS and Linux | Native Windows |
| --- | --- | --- |
| CROSSBY | Skills and CLI work independently of the PTY browser launcher. Menu bar is macOS only. | Experimental file setup. No browser terminal or isolated terminal capture. |
| WADE | Offline tracking works without AI. Browser jobs need online mode and a PTY. | Registry, personal setup and jobs require unavailable POSIX operations. |
| Comitia | Human-only runs and HTTP browser work without AI or a PTY. | CLI smoke coverage on Python 3.14. Browser and AI flows remain unverified. |
| Magoo | Project skills are independent of reviews. Browser Ask needs a PTY and Claude or Codex. | No browser Ask. Untracked snapshots and file evidence can be incomplete. |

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
normal shell first and keep the printed URL private. [Browser terminal](ui.md)
