"""Local store for usage metadata shared by Crossby callers."""

from __future__ import annotations

import os
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from stat import S_IMODE

from pydantic import ValidationError

from crossby.models.usage_detail import UsageDetails
from crossby.models.usage_history import UsageAttempt, UsageHistoryReport
from crossby.utils.git_worktree import git_common_directory

_SCHEMA_VERSION = 1


class UsageHistoryError(RuntimeError):
    """A storage failure that callers can handle separately from a run result."""


def resolve_usage_project(directory: Path) -> Path:
    """Return a shared project key for linked worktrees and nested directories.

    Separate clones keep separate keys. Bare repositories and repositories
    with separate metadata directories use the shared Git directory when it
    has no conventional checkout root. For a non-Git workspace, supply its root.
    Unreadable Git metadata raises :class:`UsageHistoryError` so a recorder can retry.
    """
    try:
        root = directory.resolve()
        common = git_common_directory(root)
    except (OSError, RuntimeError) as exc:
        raise UsageHistoryError(f"Could not resolve usage project {directory}: {exc}") from exc
    if common is None:
        if any((parent / ".git").exists() for parent in (root, *root.parents)):
            raise UsageHistoryError(f"Could not resolve the Git repository for {directory}")
        return root
    return common.parent if common.name == ".git" else common


def _database() -> Path:
    if os.name == "nt":
        state = Path(os.environ.get("LOCALAPPDATA", ""))
        if not state.is_absolute():
            state = Path.home() / "AppData" / "Local"
    else:
        state = Path(os.environ.get("XDG_STATE_HOME", ""))
        if not state.is_absolute():
            state = Path.home() / ".local" / "state"
    return state / "crossby" / "usage" / "history.sqlite3"


def _prepare_database(path: Path) -> None:
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    # Windows inherits access controls from the per-user app data directory.
    if path.parent.is_symlink() or (
        os.name == "posix" and S_IMODE(path.parent.stat().st_mode) & 0o077
    ):
        raise UsageHistoryError("The usage history directory must be private to the user")
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError as exc:
        if (
            path.is_symlink()
            or not path.is_file()
            or (os.name == "posix" and S_IMODE(path.stat().st_mode) & 0o077)
        ):
            raise UsageHistoryError("The usage history database must be a private file") from exc
    else:
        os.close(descriptor)


def _version(db: sqlite3.Connection) -> int:
    version = int(db.execute("PRAGMA user_version").fetchone()[0])
    if version not in {0, _SCHEMA_VERSION}:
        raise UsageHistoryError(f"Unsupported usage history schema version {version}")
    if (
        version == 0
        and db.execute("SELECT 1 FROM sqlite_schema WHERE name = 'attempts'").fetchone()
    ):
        raise UsageHistoryError("The existing usage history has no schema version")
    return version


def record_usage_attempt(attempt: UsageAttempt) -> bool:
    """Record the attempt once. Return False if its originating ID exists.

    First accepted records are immutable. A nested caller or import should use
    the originating ID, and retries must use a new ID. Handle
    :class:`UsageHistoryError` without changing the provider run outcome.
    """
    try:
        project = resolve_usage_project(attempt.project)
        if project != attempt.project:
            attempt = attempt.model_copy(update={"project": project})
        path = _database()
        _prepare_database(path)
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if _version(db) == 0:
                db.execute(
                    """CREATE TABLE attempts (
                        attempt_id TEXT PRIMARY KEY,
                        project TEXT NOT NULL,
                        started_at TEXT NOT NULL,
                        record TEXT NOT NULL
                    )"""
                )
                db.execute("CREATE INDEX attempts_by_start ON attempts (started_at, attempt_id)")
                db.execute(
                    "CREATE INDEX attempts_by_project ON attempts (project, started_at, attempt_id)"
                )
                db.execute(f"PRAGMA user_version = {_SCHEMA_VERSION}")
            cursor = db.execute(
                """INSERT INTO attempts VALUES (?, ?, ?, ?)
                   ON CONFLICT(attempt_id) DO NOTHING""",
                (
                    attempt.attempt_id,
                    str(attempt.project),
                    attempt.started_at.isoformat(timespec="microseconds"),
                    attempt.model_dump_json(exclude={"usage": {"details"}}),
                ),
            )
            if cursor.rowcount != 1:
                return False
            if attempt.usage and attempt.usage.details:
                db.execute(
                    "CREATE TABLE IF NOT EXISTS usage_details "
                    "(attempt_id TEXT PRIMARY KEY, details TEXT NOT NULL)"
                )
                db.execute(
                    "INSERT INTO usage_details VALUES (?,?)",
                    (attempt.attempt_id, attempt.usage.details.model_dump_json()),
                )
            return True
    except (OSError, sqlite3.Error) as exc:
        raise UsageHistoryError(f"Could not record usage history: {exc}") from exc


def _timestamp(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.utcoffset() is None:
        raise ValueError("Usage history time filters must have a timezone")
    return value.astimezone(UTC).isoformat(timespec="microseconds")


def query_usage_attempts(
    *,
    project: Path | None = None,
    include_details: bool = False,
    since: datetime | None = None,
    until: datetime | None = None,
) -> UsageHistoryReport:
    """Read attempts sorted by start time, using an inclusive/exclusive range.

    Pass a project or worktree path to select one project. The report counts
    unreadable rows so callers can detect a partial history.

    Raises :class:`ValueError` for naive timestamps or a reversed or empty
    interval, and :class:`UsageHistoryError` for storage or project lookup failures.
    """
    start, end = _timestamp(since), _timestamp(until)
    if start is not None and end is not None and start >= end:
        raise ValueError("Usage history since must precede until")
    clauses: list[str] = []
    parameters: list[str] = []
    if project is not None:
        clauses.append("project = ?")
        parameters.append(str(resolve_usage_project(project)))
    if start is not None:
        clauses.append("started_at >= ?")
        parameters.append(start)
    if end is not None:
        clauses.append("started_at < ?")
        parameters.append(end)
    query = "SELECT record FROM attempts"
    if clauses:
        query += " WHERE " + " AND ".join(clauses)
    query += " ORDER BY started_at, attempt_id"
    try:
        path = _database()
        if not path.exists():
            return UsageHistoryReport()
        with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as db:
            db.execute("BEGIN")
            if _version(db) == 0:
                return UsageHistoryReport()
            attempts: list[UsageAttempt] = []
            skipped_records = 0
            enriched = (
                include_details
                and db.execute(
                    "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='usage_details'"
                ).fetchone()
                is not None
            )
            for (record,) in db.execute(query, parameters):
                try:
                    attempt = UsageAttempt.model_validate_json(record)
                    if enriched and attempt.usage:
                        row = db.execute(
                            "SELECT details FROM usage_details WHERE attempt_id=?",
                            (attempt.attempt_id,),
                        ).fetchone()
                        if row:
                            try:
                                detail = UsageDetails.model_validate_json(row[0])
                            except ValidationError:
                                skipped_records += 1
                            else:
                                attempt = attempt.model_copy(
                                    update={
                                        "usage": attempt.usage.model_copy(
                                            update={"details": detail}
                                        )
                                    }
                                )
                    attempts.append(attempt)
                except ValidationError:
                    skipped_records += 1
            return UsageHistoryReport(attempts=tuple(attempts), skipped_records=skipped_records)
    except (OSError, sqlite3.Error) as exc:
        raise UsageHistoryError(f"Could not read usage history: {exc}") from exc
