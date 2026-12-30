# Ask another agent

`crossby ask TOOL QUESTION` starts a fresh, unattended read-only session in the project and prints the answer to stdout. Use `--file` for a question saved in a file, or pass `-` to read it from stdin.

```bash
crossby ask codex "Is there a race in src/cache.py invalidate()?"
crossby ask cursor "What handles cache invalidation?" --require-blocked shell_commands
git diff | crossby ask claude -
crossby ask claude "Would you buy this?" --instructions-file persona.md --require-blocked hooks
```

`crossby ask` options: `--model`, `--effort`, `--timeout`, `--path`, `--instructions-file FILE` (sent in the [instructions envelope](python-api.md#python-api)), `--require-blocked CHANNEL` (repeatable: refuse to start unless that channel is verified blocked on the installed build), and `--allow-unverified-build` (run on an older CLI build with a warning). `--json` adds which build ran, the usage it reported and every channel's restriction state to the `tool`, `status`, `answer`, `error` and `duration_seconds` keys.

When a session supplies a Codex MCP server, Crossby accepts an installed server with the same name and effective settings. A disabled server or different inherited arguments, environment or URL still cause a conflict.

## Inspecting a project from Python

Use `inspection_root` to let a reviewer inspect the actual checkout, including from a separate persona folder. Crossby adds the available reads to the prompt. The tool keeps its native read-only profile.

```python
from pathlib import Path
from crossby import api

root = Path.cwd()
request = api.AskRequest(
    backend=api.CliBackend(tool="claude"),
    workspace=api.ProjectWorkspace(path=root),
    prompt="Review the latest commit and find all callers of parse_config.",
    inspection_root=root,
)
result = api.ask(request)
print(result.inspection, result.text)
```

Codex uses its native shell. Claude uses native search and an optional Git server. Antigravity can use that server for listing files and literal search too. Use `api.inspection_servers(tool, root, servers)` for `mcp_servers` when provisioning an Antigravity persona. For a project, Crossby stages a disposable folder only when it can keep the project setup. It leaves the checkout untouched.

The inspection root selects where Git runs. Git can still show changes elsewhere in the same repository. Crossby issues read operations and disables optional index updates. Your normal Git filters can run while Git compares working files, including Git LFS updating its local cache.

If live reads are unavailable, the prompt points to a saved Git snapshot or a complete inventory. Supply `inspection_range="base..head"` to include commit patches. The report names the methods used and any gaps. Isolation and explicitly blocked channels still apply.

## Read-only profiles

Crossby applies the tool's native read-only profile. The result reports each channel as `enforced`, `not_enforced`, or `unknown`. Pass `--require-blocked CHANNEL` to refuse a session unless the installed build enforces that channel. [Restriction reference](python-api.md#what-each-read-only-profile-blocks)

| Tool | Read-only profile | Verified on |
| --- | --- | --- |
| Claude Code | a closed tool set, `--tools Read,Grep,Glob,Skill`, with hooks disabled | 2.1.317 |
| Codex CLI | the OS `read-only` sandbox, with `approval_policy="never"` pinned and hooks disabled; it also runs outside a git repository (`--skip-git-repo-check`) | 0.166.0 |
| Legacy Cursor | a closed tool set of read, search and list tools (`--allowed-tools`) | 2026.11.05 |
| Grok Build (`grok`) | read and search tools (`--tools read_file,grep,glob`), with web search, subagents and MCP calls disabled | 2.0.9 |
| GitHub Copilot | `--deny-tool write --deny-tool shell` | 1.0.105 |
| OpenCode | a session-only agent with edit, bash, subagents and questions denied | 1.19.5 |
| Antigravity CLI | session-only settings with an empty allow list, in plan mode | 1.5.4 |

Crossby warns when a project has hooks that a read-only session will run, because hooks can write files. In text mode the warning goes to stderr. In JSON mode it goes in the result's `warnings` array. Use `--require-blocked hooks` to refuse the run, or `--allow-project-hooks` to acknowledge the warning. [Verification details](unattended-headless-verification.md#project-hooks)

An ask exits with `0` when the tool answers and `1` on a failure or refusal. Crossby puts `CROSSBY_CONVERSE_DEPTH` in the session's environment and refuses a nested ask when the variable reaches the child process.

For multi-agent consultations and panels, see [Comitia](https://github.com/ivanviragine/comitia).
