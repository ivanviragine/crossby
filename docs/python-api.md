# Python API

For interactive session accounting, see the [provider audit and exact-session
reader](interactive-usage.md). `AbstractAITool.read_session_usage(id,
working_dir=path)` returns provider-reported cumulative metrics without selecting
an ambient recent session. `parse_transcript(path)` continues to accept recognized
native artifacts and provider terminal summaries.

`crossby.api` is the supported interface for programs that use crossby as a library. Everything it exports is the contract, and so are the exports of `crossby.ai_tools` and [`crossby.hooks`](hooks.md); every other module is internal. Before 1.0, patch releases keep it compatible and a minor release may change it only with a migration note, so pin a minor series (for example `crossby>=0.46,<0.47`). Serialized results carry a `schema_version` of their own.

For the discussion APIs formerly exported by Crossby, use `comitia.api`. [Comitia](https://github.com/ivanviragine/comitia)

Use `AIToolID.GROK` or `tool="grok"` for Grok Build and `AIToolID.CURSOR`
or `tool="cursor"` for legacy Cursor. Grok Build persona folders use
`AGENTS.md` and `.grok/skills/`. `route()` checks known Grok Build endpoints
and raises `RouteError` for custom endpoints it cannot identify.
[Launch compatibility](launch.md#grok-build-and-legacy-cursor)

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
- **Failures say why when the tool did.** `failure_reason` is `not_signed_in`, `model_unavailable`, `rate_limited`, `action_denied` (the tool ended the turn without an answer after denying an action) or `untrusted_folder`, recognized from the tool's own error wording or status codes, which crossby never exposes; `None` means unrecognized. `error` names it too, for example `codex session ended with status failed: not signed in (native: turn.failed)`, and `crossby ask` adds what to do (`Sign in with codex login.`). [What each tool reports](unattended-headless-verification.md#failure-reasons).
- **Refusals raise before any agent starts:** `AskRequestError` (an invalid request or missing folder), `AskUnsupportedError` (a tool, build or option that can't run it), `RequirementNotMetError` (a `require_blocked` channel that isn't enforced on the installed build; its `unmet` lists them), `AskPreflightError` (the check could not finish for a reason that may pass: `retryable` is true when the CLI's version probe timed out twice on a busy machine), and `NestedAskError`. Once the agent starts, every outcome is an `AskResult`, including `failed`, `cancelled`, `timed_out` and `invalid_output`, with whatever the run reported.
- **An `AskResult` carries its evidence:** `output` (`TextOutput` or `JsonOutput`, where JSON `null` still counts as present), `usage` (tokens, Copilot's premium requests, Claude Code's own `reported_cost_usd`, and `tool_steps`, how many times the agent used its tools, as the tools reported them, or `None`; an unreported field is never zero, and crossby keeps no prices), `provenance` (the tool, installed and verified builds, transport, requested and observed model, native session IDs), `restrictions` (every channel's state, below), `denials` and `warnings`. It round-trips through JSON (`model_dump_json()` / `AskResult.model_validate_json()`).
- **Persona folders.** `provision(OwnedWorkspaceSpec(path, tool, instructions=..., skills=(...), files={...}))` writes the instructions, skills and material files verbatim into one tool's own layout (for example `CLAUDE.md` and `.claude/skills/` for Claude Code, `AGENTS.md` and `.agents/skills/` for Codex), in a new or empty plain folder, and returns an `OwnedWorkspace` with a manifest of every file's hash; nothing of crossby's is written into the folder. Asking with that workspace sends the question as written (`delivery="native_files"`), refuses a folder that changed since (`WorkspaceChangedError`), and reports `workspace_unchanged` afterwards. `cleanup(workspace)` removes only the files it wrote. A folder serves one tool, because tools read each other's instruction files ([layouts and evidence](unattended-headless-verification.md#persona-folders)). Material and skill files may not be hidden or named like an instruction or configuration file at any depth (`AGENTS.md`, `AGENTS.override.md`, `CLAUDE.md`, …).
- **MCP servers for a persona.** `OwnedWorkspaceSpec(..., mcp_servers={"docs": MCPServerConfig(command="npx", args=[...])})` gives that persona's agent extra MCP servers on every ask in the folder, on top of the ones the tool already has. Their tools are pre-approved, because nobody is there to approve a call, so the result reports `mcp_tools` as `not_enforced`: an MCP server can do whatever it does, read-only session or not. Claude Code takes them from a private file made for the session, Codex CLI on the command line and Antigravity CLI from a file in the folder (readable by its owner only); Cursor, Copilot and OpenCode are refused at `provision`. A `panel` member in a persona folder gets them on every turn, as an ask does. An environment entry under its own name (`KEY: "${KEY}"`) is forwarded from the caller's environment on all three; Codex CLI also forwards a header that is one reference, and `Authorization: Bearer ${VAR}`; any other `${VAR}` reference works on Claude Code only and is refused elsewhere. A referenced variable that is not set stops the ask before it starts. A value written out in a server's headers or environment is never put on a command line, where other local accounts could read it; a stdio server's `args` are, on Codex CLI. Each tool must be at least the build this was verified on (Claude Code 2.1.322, Codex CLI 0.167.2, Antigravity CLI 1.5.7) ([evidence](unattended-headless-verification.md#mcp-servers-for-one-session)).
- **Reading another folder.** `readable_dirs=(project,)` names existing folders outside `workspace.path` the agent may also read, such as the project a persona folder's agent reviews. The session is still read-only, so they are never writable. Claude Code and Copilot get the grant on their command line (`--add-dir`); Codex, Cursor and Antigravity read any path under their read-only profile, so nothing is passed; OpenCode 1.19.6+ uses session-only `external_directory` rules for the selected paths without registering them as workspace roots. For a tool without native access, Crossby stages a temporary copy. Use `with api.prepare_ask(request) as prepared` to share paths across preflight and execution. The copies are listed in `prepared.inspection.mapped_dirs`. Extra directories cannot be combined with `require_blocked={reads_outside_workspace}` ([evidence](unattended-headless-verification.md#readable-folders)).
- **[Project inspection](ask.md#inspecting-a-project-from-python).** Pass `inspection_root` for native, MCP or saved reads. Check `result.inspection.git` and `result.inspection.search` for the effective methods. `write_project_inventory(root, destination)` writes the full project file list.
- **Search commands, opt-in.** Antigravity CLI has no built-in search tool in a headless session. `allow_search_commands=True` lets it run search and read commands (`rg`, `grep`, `ls`, `find`, `cat`, `git grep`, …). Its allow rules match only the start of a command line, so a redirect or chained command can write: the result then reports `shell_commands` and `shell_writes` as `not_enforced`, and an ask that requires either blocked is refused. Other tools ignore the option ([evidence](unattended-headless-verification.md#search-commands)). `has_search_tool(tool, search_commands=False)` says whether a read-only session of a tool can search at all, and `project_files(root, limit=300)` returns up to `limit` project paths (shallowest first) and the total count, for a caller that wants a short list in the prompt.
- `preflight(request)` reports the same provenance and restrictions, plus the required channels that would be refused, without starting the agent. With `resumed=True` the request is checked as a turn in an existing session, so a build whose unattended resume was not verified raises `AskUnsupportedError` before anything starts.
- **Calls are independent and safe to run in parallel threads.** Each session gets its own process group, environment and cancellation: pass `cancel=threading.Event()` and set it to stop that session alone. The tools' own global state (logins, settings, session stores) is still shared between parallel sessions.
- `response_schema=` asks for structured output, validated by the runtime, on tools whose read-only profile supports it.
- **An older CLI build is refused, with the way out.** A build older than the one crossby verified (for unattended sessions, resuming, the read-only profile, MCP servers or a persona folder) raises `AskUnsupportedError` saying `crossby tools update --tool <tool>` or `allow_unverified_build`. With `allow_unverified_build=True` (`--allow-unverified-build`) the session runs and the result's `warnings` name each floor the build missed. Channels are reported only for builds at or above the read-only floor, so a `require_blocked` channel still refuses on an older build. Brokered sessions keep their exact pins and reject the option, and a version that could not be read is still refused.
- **Which companies a prompt reaches.** `route(tool, model, project=path)` says where a session's prompt goes, read from the tool's own settings and environment, without starting anything: a `Route` with the model's `family` (`"anthropic"`), every company it passes through in order (`companies`: `("amazon", "anthropic")` for Claude Code on Bedrock, `("cursor", "anthropic")` for Cursor on a Claude model, `("opencode", "openrouter", "alibaba")` for OpenCode on `openrouter/qwen-3`), and the `source` it was read from. Claude Code's settings files (the user's, relocated by `CLAUDE_CONFIG_DIR`, the project's, and the managed `managed-settings.json` and `managed-settings.d/` of the system folder; a variable set there wins over the shell's, as in Claude Code) and `CLAUDE_CODE_USE_*` switches with their gateway addresses (`ANTHROPIC_BEDROCK_BASE_URL` and the like), Codex's `config.toml` files (the system's and the user's under `CODEX_HOME`; a project's `.codex/config.toml` is not read, because Codex ignores its provider and base-URL keys), OpenCode's configuration layers (the user's `config.json` and `opencode.json[c]`, the project's, `.opencode` folders, `OPENCODE_CONFIG`, `OPENCODE_CONFIG_CONTENT`, and the managed `opencode.json[c]` of the system folder; a provider's `options.baseURL` or `api`, or a model's `provider.api`, that is not the provider's own address has an unknown recipient) and a base URL that is not the provider's own are all read; a route that cannot be determined (an unreadable settings file, a model of another company's, a gateway with no `model`, a tool with no known route) raises `RouteError`, and whether that is a warning or a refusal is the caller's choice: crossby only reports. `family_of(model)` names a model's company (`None` when unknown) and `company_name("openai")` is `"OpenAI"`. What reaches a tool another way is not visible: managed settings that an organization delivers through a server, a macOS configuration profile or the Windows registry, Codex's cloud-managed config and profiles, OpenCode's remote and organization config and macOS managed preferences, and command-line flags. `env` and `home` default to the machine's, and can be passed to test.
- **Tool and company names.** `tool_display_name()` returns the selected adapter's display name. `COMPANIES` is the tuple of keys with explicit display names in `company_name()`. Routes can also contain company keys outside that tuple.
- **Direct parent program.** `parent_program()` gives the operating system's short name for the process that started the caller, such as `"zsh"` or `"uv"`, or `None` when unavailable. It looks only at the immediate parent using the same process readers as `nearest_agent()`.
- **Which coding agent a process runs under.** A program that an agent started can ask which agent that is, and how it was started: `nearest_agent()` returns an `AgentProcess` (`pid`, `tool`, `argv`, `cwd`, the last two `None` when unreadable) for the closest agent above the caller, `agent_ancestors()` all of them, nearest first, and `under_agent(env=None)` whether there is one: true when `CLAUDECODE=1` or `AI_AGENT`, `CODEX_THREAD_ID` or `CODEX_SANDBOX` is set, when not even the parent process can be read (an unreadable tree is not proof of a user), or when an ancestor is an agent. Agents are recognized by program name (`claude`, `codex`, `cursor-agent` or `agent`/`node`/`bun` running Cursor's folder, `opencode`, `agy`, `copilot`) on Linux (`/proc`) and macOS (`libproc`, `sysctl`), with `ps` and `lsof` as fallbacks. It reads from `/proc` and `libproc` before `ps` and `lsof`, which run by absolute path with a scrubbed environment, because the agent controls the environment of what it starts and a `ps` on `PATH` must not be able to forge the answer. It reads and decides nothing, and what it says is evidence, not proof: a process that detached from its agent (a daemon) is no longer below it, and a process can clear the environment markers. What counts as approval stays with the caller.
- **Helpers for programs that run their own multi-turn protocols** on `crossby.ai_tools` sessions (`HeadlessSessionRequest(resume_id=…, read_only=True)`): `read_grants(tool, readable_dirs)` (the folders to grant a read-only session so it can read them), `failure_hint(tool, reason)` (what a person can do about a recognized failure), `describe_session_status(result)` (`failed: not signed in (native: api_error)`), `run_cancellable(tool, request, cancel)` (run one session that a `threading.Event`, or Ctrl-C, stops cleanly), and the `Workspace` type.

Use `crossby.api.model_efforts(tool, model)` for the effort levels accepted by static unattended headless validation. A blank model returns no candidates. This local query launches no CLI. Some adapters validate individual models only at dispatch. Model availability, brokered support and account access are separate checks. Always preflight the resolved request before dispatch.

## What each read-only profile blocks

Every result reports each channel as `enforced`, `not_enforced` or `unknown`, resolved for the build and profile that actually ran. `enforced` means crossby's own profile blocks it whatever the user's settings say; a tool default the user's configuration can loosen is `unknown`, and `unknown` never counts as blocked. Verified on each tool's read-only floor ([evidence](unattended-headless-verification.md#what-read-only-blocks)):

| Channel | Claude Code | Codex CLI | Legacy Cursor | Grok Build | Copilot | OpenCode | Antigravity CLI |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `file_edits` | enforced | enforced | enforced | enforced | enforced | enforced | enforced |
| `shell_writes` | enforced | enforced | enforced | enforced | enforced | enforced | enforced |
| `shell_commands` | enforced | not enforced (sandboxed) | enforced | enforced | enforced | enforced | enforced |
| `hooks` | enforced | enforced | not enforced | not enforced | not enforced | not enforced | not enforced |
| `web` | enforced | not enforced | enforced | enforced | unknown | not enforced | not enforced |
| `reads_outside_workspace` | unknown (enforced when isolated) | not enforced | not enforced | not enforced | unknown | unknown | not enforced |
| `plugins` | unknown | unknown | unknown | unknown | unknown | not enforced | unknown |
| `mcp_tools` | unknown (enforced when isolated) | unknown | unknown | enforced | not enforced | unknown | unknown |
| `connectors` | unknown | unknown | unknown | unknown | unknown | unknown | unknown |

So a persona that must not change anything or run hooks (`require_blocked={file_edits, shell_writes, hooks}`) can run on Claude Code and Codex today. An empty persona folder isolates nothing by itself: on most tools the agent can still read elsewhere, reach the web, and use the user's MCP servers and connectors.

**Isolation.** An ask that requires `reads_outside_workspace` blocked runs isolated. On Claude Code 2.1.328 or later that session also gets `permissions.blockReadsOutsideWorkingDirectories`, so Read, Grep and Glob refuse any path outside its folder (and `--add-dir` folders) whatever allow rules say, and `--strict-mcp-config`, so none of the user's MCP servers load (claude.ai's Drive or Gmail, say). It reports `reads_outside_workspace` and `mcp_tools` as enforced. A session given MCP servers of its own reports both not enforced, since a server reads whatever it can reach. Claude Code still loads its own files outside the folder, such as the user's `~/.claude/CLAUDE.md` and skills. Other tools ignore isolation and are refused when it is required ([evidence](unattended-headless-verification.md#isolation)).

## Icons for an app's page

`icons_script()` returns a JavaScript module with the icons crossby uses, so
an app shows the same ones. Serve the bytes as `text/javascript` from your own
server and import them:

```js
import {participantIcon, participantIcons, toolIcon} from "./icons.js";

heading.prepend(toolIcon("claude"));
```

- `toolIcon(tool)` returns the SVG mark of a tool ID. `"human"` draws a person,
  and any other name a terminal.
- `participantIcon(name)` returns a line icon in the color of the text around
  it, or `null` for an unknown name. `participantIcons` lists the names:
  members of a discussion (`architect`, `cto`, `skeptic`, …) and review lenses
  (`concurrency`, `data-contracts`, `performance`, …).
- Size them with CSS: `.ai-tool-icon` and `.participant-icon`.
- Set `color-scheme` on the page. Tool colors follow it in light and dark.
- They are hidden from screen readers, so keep the name beside them.

The participant icons come from [Lucide](https://lucide.dev). Serve the file from
the installed package instead of copying it: the package carries their license.

## Attach to a running terminal

A CLI that owns a long-running interactive command can keep its original
terminal connected and let a local browser join the same session. Open it
through Crossby at launch time. An already running process with inherited
stdio has no attachment ticket.

```python
from pathlib import Path
from crossby import api

root = Path.cwd()
if api.pty_supported():
    with api.open_terminal(["python3", "-q"], cwd=root) as owner:
        # A separate process may resolve the ticket using its expected PID and cwd.
        url = api.terminal_url(owner.ticket, pid=owner.pid, cwd=root)
        # Hand the private URL to the local developer through your application.
        status = owner.wait()
```

- Supply a trusted argv sequence. The owner decides what to run. This API
  does not add a sandbox or authorize the command.
- By default stdin and stdout must be interactive terminals. Use
  `mirror=False` for a browser-only host. POSIX PTYs are required in both
  cases. Check `pty_supported()` before choosing this transport.
- `TerminalSession.pid` is the child PID. `poll()` returns its exit status
  or `None` while running. `wait(timeout)` waits up to the given seconds
  and returns the same result. Omitting the timeout waits for exit.
- The opaque `ticket` and the URL are secrets. Pass the ticket privately
  across processes and discard it when the owner leaves the context. Never
  put it in logs, command lines, reports or committed files. Resolve it using
  the expected PID and working directory of **that launch**. A mismatch,
  missing listener or exited child returns `None`. There is no search by
  title or most recent process.
- The URL opens one terminal on IPv4 loopback. It supports input, resizing
  and replay. Closing or reloading a tab leaves the child alive. Leaving the
  context ends the listener and any remaining child and restores the
  original console. A browser can type into this command, including any
  prompts it opens. Keep the owner's separate approval prompts outside it.
- A local application served on `http://127.0.0.1` may embed the page. On
  exit or disconnection the frame sends `crossby-terminal-closed` to its
  parent. Check the frame source and exact origin before reacting, then
  resolve the ticket again to distinguish an interruption from an exit.
  This event contains no terminal data and grants no permissions.
