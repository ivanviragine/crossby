"""The public usage history API and its CLI report."""

import json
import os
import sqlite3
import subprocess
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from stat import S_IMODE
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from crossby.api import (
    RunUsage,
    UsageAttempt,
    UsageHistoryError,
    query_usage_attempts,
    record_usage_attempt,
    resolve_usage_project,
)
from crossby.cli.main import app
from crossby.services import usage_history

START = datetime(2026, 12, 1, tzinfo=UTC)


@pytest.fixture(autouse=True)
def local_history(tmp_path, monkeypatch):
    state = tmp_path / "state"
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    monkeypatch.setenv("LOCALAPPDATA", str(state))
    return state / "crossby" / "usage" / "history.sqlite3"


def attempt(project: Path, attempt_id: str, **kwargs) -> UsageAttempt:
    return UsageAttempt(
        **(
            {
                "attempt_id": attempt_id,
                "app": "example",
                "workflow": "review",
                "project": project,
                "started_at": START,
                "finished_at": START + timedelta(minutes=1),
                "tool": "codex",
                "model": "gpt-6-sol",
                "outcome": "succeeded",
            }
            | kwargs
        )
    )


def test_empty_history_is_read_only(local_history):
    assert query_usage_attempts().attempts == ()
    assert not local_history.parent.exists()


def test_concurrent_recorders_count_attempts_once(tmp_path, local_history):
    project = tmp_path / "repo"
    records = [attempt(project, str(n)) for n in range(12)]
    with ThreadPoolExecutor(max_workers=8) as executor:
        writes = list(executor.map(record_usage_attempt, records * 3))
    assert sum(writes) == 12
    assert set(a.attempt_id for a in query_usage_attempts().attempts) == {str(n) for n in range(12)}
    if os.name == "posix":
        assert S_IMODE(local_history.stat().st_mode) == 0o600
        assert S_IMODE(local_history.parent.stat().st_mode) == 0o700


def test_windows_uses_local_app_data_without_posix_mode_checks(tmp_path, monkeypatch):
    local_app_data = tmp_path / "AppData" / "Local"
    monkeypatch.setenv("LOCALAPPDATA", str(local_app_data))
    windows_os = SimpleNamespace(**(vars(os) | {"name": "nt"}))
    monkeypatch.setattr(usage_history, "os", windows_os)
    path = local_app_data / "crossby" / "usage" / "history.sqlite3"
    path.parent.mkdir(parents=True)
    path.parent.chmod(0o755)
    assert record_usage_attempt(attempt(tmp_path, "first"))
    path.chmod(0o644)
    assert record_usage_attempt(attempt(tmp_path, "second"))
    assert len(query_usage_attempts().attempts) == 2


def test_unsupported_store_schema_is_preserved(tmp_path, local_history):
    attempt_one = attempt(tmp_path, "first")
    assert record_usage_attempt(attempt_one)
    with sqlite3.connect(local_history) as db:
        db.execute("PRAGMA user_version = 99")
    with pytest.raises(UsageHistoryError, match="schema version 99"):
        record_usage_attempt(attempt(tmp_path, "next"))
    with pytest.raises(UsageHistoryError, match="schema version 99"):
        query_usage_attempts()


def test_populated_database_without_a_version_is_not_reported_as_empty(tmp_path, local_history):
    record_usage_attempt(attempt(tmp_path, "first"))
    with sqlite3.connect(local_history) as db:
        db.execute("PRAGMA user_version = 0")
    with pytest.raises(UsageHistoryError, match="no schema version"):
        query_usage_attempts()
    with pytest.raises(UsageHistoryError, match="no schema version"):
        record_usage_attempt(attempt(tmp_path, "next"))


def test_invalid_row_does_not_hide_other_attempts(tmp_path, local_history):
    record_usage_attempt(attempt(tmp_path, "first"))
    record_usage_attempt(attempt(tmp_path, "second"))
    with sqlite3.connect(local_history) as db:
        db.execute("UPDATE attempts SET record = '{}' WHERE attempt_id = 'first'")
    report = query_usage_attempts()
    assert report.skipped_records == 1
    assert [a.attempt_id for a in report.attempts] == ["second"]
    result = CliRunner().invoke(app, ["stats", "--all-projects", "--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["skipped_records"] == 1


def test_projects_follow_git_worktrees_but_keep_separate_repos(tmp_path):
    def git(*args):
        subprocess.run(["git", *args], check=True, capture_output=True)

    root = tmp_path / "project"
    linked = tmp_path / "linked"
    clone = tmp_path / "clone"
    git("init", str(root))
    git(
        "-C",
        str(root),
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.test",
        "commit",
        "--allow-empty",
        "-m",
        "initial",
    )
    git("-C", str(root), "worktree", "add", "--detach", str(linked))
    git("clone", str(root), str(clone))
    nested = linked / "src"
    nested.mkdir()

    canonical = resolve_usage_project(root)
    assert resolve_usage_project(nested) == canonical
    assert resolve_usage_project(clone) != canonical
    assert resolve_usage_project(tmp_path) == tmp_path.resolve()
    assert record_usage_attempt(attempt(nested, "linked", working_dir=linked))
    assert record_usage_attempt(attempt(resolve_usage_project(clone), "clone"))
    report = query_usage_attempts(project=canonical)
    assert [a.attempt_id for a in report.attempts] == ["linked"]
    assert report.attempts[0].project == canonical


def test_project_filters_normalize_symlink_aliases(tmp_path):
    canonical = tmp_path / "project"
    canonical.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(canonical, target_is_directory=True)
    record_usage_attempt(attempt(alias, "first"))
    for key in (alias, canonical):
        assert query_usage_attempts(project=key).attempts[0].project == canonical.resolve()


def test_failed_git_probe_cannot_split_a_project(tmp_path, monkeypatch):
    root = tmp_path / "project"
    subprocess.run(["git", "init", str(root)], check=True, capture_output=True)
    monkeypatch.setattr("crossby.services.usage_history.git_common_directory", lambda _path: None)
    with pytest.raises(UsageHistoryError, match="Could not resolve the Git repository"):
        record_usage_attempt(attempt(root, "first"))
    assert query_usage_attempts().attempts == ()


def test_separate_metadata_and_bare_repositories_use_their_own_key(tmp_path):
    checkout = tmp_path / "checkout"
    metadata = tmp_path / "metadata"
    bare = tmp_path / "bare.git"
    subprocess.run(
        ["git", "init", "--separate-git-dir", str(metadata), str(checkout)],
        check=True,
        capture_output=True,
    )
    subprocess.run(["git", "init", "--bare", str(bare)], check=True, capture_output=True)
    record_usage_attempt(attempt(checkout, "checkout"))
    record_usage_attempt(attempt(bare, "bare"))
    for folder, expected in [(checkout, metadata), (bare, bare)]:
        assert query_usage_attempts(project=folder).attempts[0].project == expected.resolve()


def test_date_filters_use_exact_utc_boundaries(tmp_path):
    local = START.astimezone(timezone(timedelta(hours=-3)))
    before = local - timedelta(microseconds=1)
    for attempt_id, instant in [("before", before), ("in", local), ("after", START + timedelta(1))]:
        record_usage_attempt(attempt(tmp_path, attempt_id, started_at=instant, finished_at=instant))
    report = query_usage_attempts(since=START, until=START + timedelta(days=1))
    assert [a.attempt_id for a in report.attempts] == ["in"]


def test_cli_uses_invocation_totals_including_failed_attempts(tmp_path):
    run = RunUsage(scope="invocation", source="native", total_tokens=0, reported_cost_usd=0)
    failed = attempt(tmp_path.resolve(), "failed", usage=run, outcome="failed")
    assert record_usage_attempt(failed)
    assert not record_usage_attempt(failed.model_copy(update={"outcome": "succeeded"}))
    snapshot = RunUsage(scope="session", source="native", total_tokens=12345)
    record_usage_attempt(attempt(tmp_path.resolve(), "snapshot", usage=snapshot))
    record_usage_attempt(attempt(tmp_path / "other", "other"))
    runner = CliRunner()
    arguments = ["stats", "--all-projects", "--project", str(tmp_path), "--since", "2026-12-01"]

    result = runner.invoke(app, arguments, terminal_width=160)
    assert result.exit_code == 0, result.output
    assert "0 (1/2)" in result.output
    assert "12,345" not in result.output
    result = runner.invoke(app, [*arguments, "--json"])
    assert result.exit_code == 0, result.output
    data = json.loads(result.stdout)
    assert data["schema_version"] == 1
    assert len(data["attempts"]) == 2
    failed, snapshot = data["attempts"]
    assert failed["outcome"] == "failed"
    assert failed["usage"]["reported_cost_usd"] == 0
    assert failed["usage"]["input_tokens"] is None
    assert snapshot["usage"]["scope"] == "session"


@pytest.mark.parametrize(
    "arguments",
    [
        ["--json"],
        ["--all-projects", "--session", "id", "--tool", "codex"],
        ["--all-projects", "--since", "invalid"],
        ["--all-projects", "--since", "2026-12-02", "--until", "2026-12-01"],
    ],
)
def test_cli_rejects_incompatible_history_flags(arguments):
    result = CliRunner().invoke(app, ["stats", *arguments])
    assert result.exit_code == 2, result.output
