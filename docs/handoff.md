# Session handoff

```bash
# Hand off the latest session from the source tool
crossby handoff --from claude --to codex

# Or pick a specific session by id
crossby handoff --from claude --to codex --session-id 019cb497-ec14-7453-9224

# Hand off an Antigravity CLI conversation with no recorded workspace
crossby handoff --from antigravity-cli --to codex --session-id "$conversation_id" --no-launch

# Review a legacy Cursor handoff before switching tools
crossby handoff --from cursor --to copilot --no-launch

# Use the bundled Claude Code "compact" prompt instead of the default summary
crossby handoff --from claude --to codex --prompt-preset cc-compact

# Or supply your own summarization prompt (mutually exclusive with --prompt-preset)
crossby handoff --from claude --to codex --prompt ./my-prompt.md
```

Handoffs include user messages and visible assistant responses, including progress updates. Antigravity CLI handoffs also include tool calls, results, and recognized background task completions. Readers skip reasoning, system and developer instructions, and empty turns. Older turns can be dropped to fit the transcript token budget.

Antigravity CLI logs live under `~/.gemini/antigravity-cli/brain/<conversation-id>/.system_generated/logs/`. Crossby prefers `transcript_full.jsonl` and uses `transcript.jsonl` when the full log is unavailable. Automatic session selection requires a workspace match in Antigravity CLI's local history. Pass `--session-id` when the history has no verified workspace for that conversation.

For Grok Build, use `--from grok` or `--to grok`. Crossby matches the workspace
against Grok Build's local session metadata under `$GROK_HOME/agent-host/sessions/`
(`~/.grok/agent-host/sessions/` by default) and reads user and visible assistant
messages through ACP session replay. Legacy Cursor transcripts in
`~/.cursor/projects/` are also eligible.

crossby reads the chosen session from the source tool, asks an LLM to summarize it into a structured handoff document, writes it to `.crossby/handoffs/HANDOFF-<timestamp>.md`, and — for a CLI target — launches the tool with the file **path** (not its contents) as the initial prompt, so it fits under OS argv limits regardless of transcript size.

The source tool writes the summary by default. Use `--summarizer-tool codex` to choose another, for example when the source tool has no quota left. `--no-launch` still runs the summarizer and stops after writing the file. To continue automatically, the destination CLI must be installed and signed in.

Use `--output <path>` to choose the destination. Relative output paths are resolved from your current directory, even when `--path` selects a different project; the target receives the absolute path to the written file.

The default preset produces a structured six-section handoff (current task, key decisions, modified files, blockers, next steps, critical context). Pass `--prompt-preset cc-compact` to use Claude Code's partial-compaction prompt, or `--prompt <path>` to supply your own; both paths skip structured parsing and write the summarizer's output verbatim. The two flags are mutually exclusive.

Crossby reads sessions from **Claude, Grok Build, legacy Cursor, Codex, Copilot, and Antigravity CLI**. All supported tools can be handoff targets.

- **Claude, Grok Build, legacy Cursor, Codex, Copilot, OpenCode, and Antigravity CLI** are launched with the handoff pre-loaded.
- **VS Code and the Antigravity IDE** can't receive an initial message, so crossby writes the handoff file and prints its path for you to open by hand.
