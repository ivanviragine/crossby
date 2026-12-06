# Shared usage history

`crossby stats --all-projects` summarizes completed attempts reported by apps
that use Crossby's usage API. Filter by project or worktree with
`--project PATH`. The `--since` and `--until` options use UTC dates and filter
by start time. The first date is inclusive and the second is exclusive.
`--json` returns the individual records, their accounting scope, and the
number of invalid records skipped by the report.

On Unix the database lives at `${XDG_STATE_HOME:-~/.local/state}/crossby/usage/history.sqlite3`.
On Windows it lives at `%LOCALAPPDATA%\crossby\usage\history.sqlite3` and
inherits the profile directory's access controls.
It stores run metadata and reported counters. The original app owns prompts,
transcripts, and workflow state. Linked Git worktrees share a project key.
Separate clones keep separate keys. Repositories with a separate Git metadata
directory use that shared directory as their project key where there is no
conventional checkout root.

## Recording from an app

Use the public types and functions from `crossby.api`. The originating app
generates a globally unique ID when each provider attempt starts and propagates
it to any wrapper or journal that will report the same attempt. A retry gets a
new ID. Emit a record when the attempted invocation finishes, including failed
or cancelled attempts and their usage when available. Keep preflight refusals
and other operations that launch no provider out of the history.

```python
from crossby.api import (
    RunUsage,
    UsageAttempt,
    UsageHistoryError,
    record_usage_attempt,
    resolve_usage_project,
)

try:
    record_usage_attempt(
        UsageAttempt(
            attempt_id=attempt_id,
            app="my-app",
            workflow="review",
            project=resolve_usage_project(repository_root),
            working_dir=working_dir.resolve(),
            tool="codex",
            started_at=started_at,
            finished_at=finished_at,
            outcome="succeeded",
            usage=RunUsage(scope="invocation", source="native-json", input_tokens=0),
        )
    )
except UsageHistoryError as error:
    logger.warning("Could not record usage history: %s", error)
```

Use timezone-aware timestamps and only report metrics that the provider
returned. Use `scope="session"` for cumulative snapshots. The first write for an
attempt ID is kept, so replay can use the same ID. `query_usage_attempts` returns
a report with matching attempts and a count of any unreadable rows.
