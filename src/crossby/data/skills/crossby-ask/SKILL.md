---
name: crossby-ask
description: Ask one other coding agent a focused question with Crossby. Use for a one-off second opinion on code, a diff, or a plan when the user asks to consult another tool.
---

# Ask another agent with Crossby

1. Identify the question and target tool. Use the tool the user named. If they want
   a second opinion, `crossby tools update --dry-run` lists installed CLI
   backends that Crossby can update. Choose a different agent from the current
   host. Ask when the choice changes which provider may receive sensitive material.
   Use `crossby ask cursor` for Grok Build.
2. State which agent will see the question and what project or files it needs.
   Use `--path` for the intended workspace and share only the requested context.
3. Use the installed `crossby` command. Require the restrictions the task depends
   on. For a code question that must leave the workspace untouched, use:

   ```sh
   crossby ask codex "What could cause this test to hang?" --require-blocked file_edits --require-blocked shell_writes --json
   ```

   If Crossby refuses a required restriction, report it. Keep the restriction
   when choosing an alternative tool. Read-only behavior is reported by channel
   and may leave some channels available.
4. Report the answer, the agent that produced it, any material enforcement or
   failure details, and what evidence would settle any remaining uncertainty.

For repeatable multi-participant consultations or panels, use Comitia when the
user asks for that workflow.
