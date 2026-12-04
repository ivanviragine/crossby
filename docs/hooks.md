# Hooks: one guard, every agent

Claude Code, Codex, Cursor, Copilot and Antigravity CLI each send a hook its input in their own shape, and each expects the decision back in its own shape: a JSON object on stdout, an exit code, or both. `crossby.hooks` reads all five into one event and writes a decision back in the right shape, so a guard is written once.

`crossby.hooks` is supported API, like `crossby.api` and `crossby.ai_tools`. It stays import-light on purpose: a hook runs on every tool call, so importing it does not load the adapters or the services.

## A guard in one file

```python
#!/usr/bin/env python3
"""Refuse writes outside the project, under any coding agent.

Register it once per tool and name the tool: `guard.py claude`, `guard.py cursor`,
`guard.py antigravity-cli`, ... (the `AIToolID` values).
"""
import sys
from pathlib import Path

from crossby.hooks import (
    AIToolID,
    HookDecision,
    detect_tool_id,
    emit_decision,
    output_dialect_for,
    parse_event,
)

event = parse_event(sys.stdin.read())
tool = AIToolID(sys.argv[1]) if len(sys.argv) > 1 else detect_tool_id(event.raw)

root = Path(event.cwd or Path.cwd()).resolve()
decision = HookDecision.allow()
if event.is_write and event.file_path:
    if not (root / event.file_path).resolve().is_relative_to(root):
        decision = HookDecision.deny("Writes outside the project are blocked.")

out = emit_decision(decision, output_dialect_for(tool), event=event.event)
sys.stdout.write(out.stdout)
sys.stderr.write(out.stderr)
sys.exit(out.exit_code)
```

Name the tool when you register the hook. `detect_tool_id` is the fallback: it guesses from the shape of the payload, never answers Copilot, and returns `None` when nothing in the payload tells it. `output_dialect_for(None)`, like a tool without hook support, answers in the Claude Code and Codex shape.

A write whose payload does not name its target has a `file_path` of `None`, and the guard above lets it through. A stricter guard denies it, or reads the target out of `event.raw`.

`crossby sync` writes the hook configuration for Claude Code, Codex, Cursor, Copilot and Antigravity CLI from the hooks you already have in one of them. See [Syncing configuration](sync.md).

## Grok Build compatibility

Sync through the `cursor` ID writes Cursor-format entries. Grok Build's native
hooks use its own format. For Cursor-style entries, Grok Build requires folder
trust and `[features].cursor_hook_entries = true`. Its compatibility runner
supports eligible shell `preToolUse` entries. Crossby's Grok Build adapter
reports Cursor-style session-start, prompt-submit, and stop hooks as unavailable.
[Grok Build hook formats and compatibility](https://docs.grok.com/build/features/hooks)

## What you get

- **`parse_event(stdin)`** returns a `HookEvent`: the canonical `event` name (`pre_tool_use`, `stop`, `session_start`, …), the `tool_name`, the target `file_path` of a write, the shell `command`, the `cwd`, `stop_hook_active`, and the original payload in `raw`. It never raises: an unreadable payload gives an event with nothing in it.
- **`event.is_write`** is true for every tool call except a known read and a shell call, and when the tool is not known at all. It is a deny-list by design: a tool name crossby has never seen, such as Codex's `apply_patch`, counts as a write, so a guard looks at it instead of waving it through. Shell calls are not writes; guard those through `event.command`.
- **`HookDecision.allow()`, `.deny(reason)` and `.context(text)`**: allow, refuse (the reason is what the user sees), or inject text on the events that cannot block (session start, after a tool, prompt submit). There is no "ask": a guard runs without anyone to answer.
- **`emit_decision(decision, dialect, event=...)`** returns what the hook process should write: `stdout`, `stderr` and an `exit_code`.
- **`emit_stop_decision(should_block, reason, stop_dialect_for(tool))`** does the same for a Stop hook, which keeps the agent working. A Stop decision never exits non-zero: that channel fails open, so a broken guard cannot trap an agent in a turn it cannot end.

A deny exits 2 on every tool-call dialect except Antigravity CLI's, so the block holds even for a tool that ignores stdout and a security guard fails closed. Antigravity CLI reads a non-zero exit as a crash and discards stdout, so its deny on a tool call is exit 0 with `{"decision": "deny"}` on stdout. It takes a decision on a tool call only: on its other events every answer is `{}` at exit 0.

## Dialects

| Tool | Tool-call dialect (`output_dialect_for`) | Stop dialect (`stop_dialect_for`) |
| --- | --- | --- |
| Claude Code | `HOOK_SPECIFIC_OUTPUT` | `BLOCK_DECISION` |
| Codex CLI | `HOOK_SPECIFIC_OUTPUT` | `BLOCK_DECISION` |
| Legacy Cursor | `PERMISSION` | `FOLLOWUP_MESSAGE` |
| GitHub Copilot CLI | `PERMISSION_DECISION` | `BLOCK_DECISION` |
| Antigravity CLI | `DECISION` | `CONTINUE_DECISION` |
| any other tool, or `None` | `HOOK_SPECIFIC_OUTPUT` | `NONE` (a silent no-op) |

A tool's Stop channel does not follow from its tool-call channel (Copilot reads a flat `permissionDecision` for a tool call but `{"decision": "block"}` for a stop), which is why there are two functions. These are the values each tool's adapter declares, and a test keeps the two in step.
