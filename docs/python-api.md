# Python API

`crossby.api` is the supported interface for programs that use crossby as a library. Everything it exports is the contract, and so are the exports of `crossby.ai_tools` and [`crossby.hooks`](hooks.md); every other module is internal. Before 1.0, patch releases keep it compatible and a minor release may change it only with a migration note, so pin a minor series (for example `crossby>=0.46,<0.47`). Serialized results carry a `schema_version` of their own.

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
- **Reading another folder.** `readable_dirs=(project,)` names existing folders outside `workspace.path` the agent may also read, such as the project a persona folder's agent reviews. The session is still read-only, so they are never writable. Claude Code and Copilot get the grant on their command line (`--add-dir`); Codex, Cursor and Antigravity read any path under their read-only profile, so nothing is passed; OpenCode is refused (`AskUnsupportedError`). It cannot be combined with `require_blocked={reads_outside_workspace}` ([evidence](unattended-headless-verification.md#readable-folders)).
- **Search commands, opt-in.** Antigravity CLI has no search or list tool in a headless session, so a read-only ask there can only read files whose paths it already knows. `allow_search_commands=True` lets it run search and read commands (`rg`, `grep`, `ls`, `find`, `cat`, `git grep`, …). Its allow rules match only the start of a command line, so a redirect or chained command can write: the result then reports `shell_commands` and `shell_writes` as `not_enforced`, and an ask that requires either blocked is refused. Other tools ignore the option ([evidence](unattended-headless-verification.md#search-commands)). `has_search_tool(tool, search_commands=False)` says whether a read-only session of a tool can search at all, and `project_files(root, limit=300)` returns up to `limit` project paths (shallowest first) and the total count, for a caller that would rather put a file list in the prompt: `ask` still sends the prompt exactly as written.
- `preflight(request)` reports the same provenance and restrictions, plus the required channels that would be refused, without starting the agent. With `resumed=True` the seat is checked as a panel's later turns run, resuming a session, so a build whose unattended resume was not verified raises `AskUnsupportedError` before anything starts.
- **Calls are independent and safe to run in parallel threads.** Each session gets its own process group, environment and cancellation: pass `cancel=threading.Event()` and set it to stop that session alone. The tools' own global state (logins, settings, session stores) is still shared between parallel sessions.
- `response_schema=` asks for structured output, validated by the runtime, on tools whose read-only profile supports it.
- **An older CLI build is refused, with the way out.** A build older than the one crossby verified (for unattended sessions, resuming, the read-only profile, MCP servers or a persona folder) raises `AskUnsupportedError` saying `crossby tools update --tool <tool>` or `allow_unverified_build`. With `allow_unverified_build=True` (`--allow-unverified-build`) the session runs and the result's `warnings` name each floor the build missed. Channels are reported only for builds at or above the read-only floor, so a `require_blocked` channel still refuses on an older build. Brokered sessions keep their exact pins and reject the option, and a version that could not be read is still refused.
- **Helpers for programs that run their own multi-turn protocols** on `crossby.ai_tools` sessions (`HeadlessSessionRequest(resume_id=…, read_only=True)`): `read_grants(tool, readable_dirs)` (the folders to grant a read-only session so it can read them), `failure_hint(tool, reason)` (what a person can do about a recognized failure), `describe_session_status(result)` (`failed: not signed in (native: api_error)`), `run_cancellable(tool, request, cancel)` (run one session that a `threading.Event`, or Ctrl-C, stops cleanly), and the `Workspace` type.

## What each read-only profile blocks

Every result reports each channel as `enforced`, `not_enforced` or `unknown`, resolved for the build and profile that actually ran. `enforced` means crossby's own profile blocks it whatever the user's settings say; a tool default the user's configuration can loosen is `unknown`, and `unknown` never counts as blocked. Verified on each tool's read-only floor ([evidence](unattended-headless-verification.md#what-read-only-blocks)):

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

**Isolation.** An ask or panel that requires `reads_outside_workspace` blocked runs isolated. On Claude Code 2.1.328 or later that session also gets `permissions.blockReadsOutsideWorkingDirectories`, so Read, Grep and Glob refuse any path outside its folder (and `--add-dir` folders) whatever allow rules say, and `--strict-mcp-config`, so none of the user's MCP servers load (claude.ai's Drive or Gmail, say). It reports `reads_outside_workspace` and `mcp_tools` as enforced. A session given MCP servers of its own reports both not enforced, since a server reads whatever it can reach. Claude Code still loads its own files outside the folder, such as the user's `~/.claude/CLAUDE.md` and skills. Other tools ignore isolation and are refused when it is required ([evidence](unattended-headless-verification.md#isolation)).
