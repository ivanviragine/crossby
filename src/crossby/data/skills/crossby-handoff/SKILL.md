---
name: crossby-handoff
description: Carry the context of an existing coding-agent session into another tool with Crossby. Use when the user wants to switch tools and continue the same work.
---

# Hand off a session with Crossby

1. Identify the source tool, project, session, and destination tool. Use
   `crossby handoff --help` for available tools and flags. Use the session ID if
   the latest session in the project is ambiguous. Use `grok` for Grok Build and
   `cursor` for legacy Cursor. Check that the summarizing CLI is available
   and signed in, even with `--no-launch`.
2. Explain that Crossby reads the chosen transcript and sends its retained
   context to a summarizing model. If the transcript includes material the user
   has not authorized sharing, ask what may be included before running.
3. Prepare the handoff without opening a separate tool:

   ```sh
   crossby handoff --from claude --to codex --no-launch
   ```

   Add `--session-id ID` or `--path PROJECT` as needed. Check the generated path
   and review the summary for the current task, decisions, modified files,
   blockers, and next steps. Share the path and note any missing context.
4. Give the user the path to use in the destination tool. Launch a new session
   only when requested. GUI destinations may require opening the handoff
   manually.
