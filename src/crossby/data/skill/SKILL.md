---
name: crossby-sync
description: Preview and sync coding-agent rules, skills, subagents, hooks, MCP servers, and permissions across tools. Use when the user asks to share or migrate an agent setup with Crossby.
metadata:
  short-description: Share coding-agent configuration across tools
---

# Sync coding-agent configuration

1. Identify the project, source, targets, and configuration to sync. Use
   `crossby sync --help` to check the available options.
   Ask which source is authoritative if two plausible sources have different
   settings. Use [the differences reference](references/differences.md) when
   a translation needs host-specific details.
2. Preview the requested scope. For example, to share Claude Code skills in the
   Cursor format that Grok Build can load, start with:

   ```sh
   crossby sync skills --plan --from claude --to cursor
   ```

   Grok Build applies its own compatibility settings when loading Cursor files.
   For a translation that may need manual changes, inspect
   `crossby sync --doctor --from SOURCE --to TARGET` and the plan's
   warnings. If the user asked for a preview, stop after reporting it.
3. Apply the same source, target, and concern only when the user authorized
   the change. Surface unexpected changes to hooks, permissions, MCP servers,
   or existing configuration before applying them. Use `--strategy translate`
   on a skills sync when the target needs its own copy of host-specific fields.
4. Read the resulting report and check the project with
   `crossby sync --validate-target`. Identify any manual fixes and the files that
   need them. Preserve existing source files and unrelated target entries.
   When a fix changes behavior, show the decision to the user before editing it.
5. Summarize what changed, validation results, and any unresolved translation
   or unsupported feature. Use the [sync guide](https://github.com/ivanviragine/crossby/blob/main/docs/sync.md)
   for strategy, reporting, and revocation options.

For named subsets of a project's configuration, preview selection with
`crossby scene show NAME` or `crossby scene use NAME --plan`. Use the
[scenes guide](https://github.com/ivanviragine/crossby/blob/main/docs/scenes.md)
for activation, drift, and recovery.
