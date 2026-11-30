"""Tests for Antigravity CLI's local handoff transcripts."""

from __future__ import annotations

import json
import shutil
from datetime import UTC, datetime
from pathlib import Path

import pytest

from crossby.handoff.picker import pick_latest_session
from crossby.handoff.readers import antigravity_cli as reader
from crossby.models.ai import AIToolID


@pytest.fixture()
def storage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "home"
    monkeypatch.setattr(Path, "home", lambda: home)
    return home / ".gemini" / "antigravity-cli"


def _stage(storage: Path, fixtures_dir: Path, session_id: str, *, full: bool) -> Path:
    logs = storage / "brain" / session_id / ".system_generated" / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    name = "transcript_full.jsonl" if full else "transcript.jsonl"
    fixture = "antigravity_cli_full.jsonl" if full else "antigravity_cli_short.jsonl"
    return Path(shutil.copyfile(fixtures_dir / fixture, logs / name))


def test_full_log_takes_precedence_and_keeps_tool_activity(
    storage: Path, fixtures_dir: Path, tmp_path: Path
) -> None:
    _stage(storage, fixtures_dir, "example", full=False)
    full = _stage(storage, fixtures_dir, "example", full=True)

    ref = reader.locate_session(tmp_path, "example")
    assert ref is not None
    assert ref.path == full
    assert ref.tool_id is AIToolID.ANTIGRAVITY_CLI
    assert ref.cwd is None
    assert ref.started_at == datetime(2026, 11, 29, 13, tzinfo=UTC)

    user, planner, running, error, result, finish, completion, final = reader.read_session(
        ref
    ).turns
    assert (user.role, user.content) == ("user", "Check the unit tests.")
    assert (planner.role, planner.content) == ("assistant", "I'll check the results.")
    command, read = planner.tool_calls
    assert command.name == "run_command"
    assert command.arguments == {"CommandLine": "pytest", "WaitMsBeforeAsync": 100}
    assert running.role == "tool"
    assert running.tool_call_id == command.call_id == "step-2"
    assert "Collecting tests" in running.content
    assert (error.role, error.content, error.tool_call_id) == ("tool", "Tool step failed.", None)
    assert (result.role, result.content) == ("tool", "Pytest configuration found.")
    assert result.tool_call_id == read.call_id == "step-4"
    assert finish.role == "assistant"
    assert finish.content == ""
    assert [call.name for call in finish.tool_calls] == ["finish"]
    assert completion.role == "tool"
    assert completion.tool_call_id == command.call_id
    assert completion.content == (
        "Background task example/task-2 finished:\nCommand exited with code 0.\n12 tests passed."
    )
    assert completion.timestamp == datetime(2026, 11, 29, 13, 0, 5, tzinfo=UTC)
    assert (final.role, final.content) == ("assistant", "The unit tests passed.")


def test_short_log_recovers_partially_written_records(
    storage: Path, fixtures_dir: Path, tmp_path: Path
) -> None:
    short = _stage(storage, fixtures_dir, "example", full=False)

    ref = reader.locate_session(tmp_path, "example")
    assert ref is not None
    assert ref.path == short
    assert ref.started_at == datetime(2026, 11, 29, 16, tzinfo=UTC)
    turns = reader.read_session(ref).turns

    assert [(turn.role, turn.content) for turn in turns] == [
        ("user", "Check the unit tests and tell me"),
        ("assistant", "The short log is readable."),
        ("tool", "Tool result with no recorded call."),
    ]


def test_automatic_selection_requires_unambiguous_workspace(
    storage: Path, fixtures_dir: Path, tmp_path: Path
) -> None:
    project = tmp_path / "project"
    other = tmp_path / "elsewhere"
    for session_id in ("matched", "newer-matched", "other", "unknown", "ambiguous", "relative"):
        _stage(storage, fixtures_dir, session_id, full=session_id != "newer-matched")
    history = [
        {"conversationId": "matched", "workspace": str(project)},
        {"conversationId": "newer-matched", "workspace": str(project)},
        {"conversationId": "other", "workspace": str(other)},
        {"conversationId": "ambiguous", "workspace": str(project)},
        {"conversationId": "ambiguous", "workspace": str(other)},
        {"conversationId": "ambiguous", "workspace": str(project)},
        {"conversationId": "relative", "workspace": "project"},
        {"conversationId": "missing-log", "workspace": str(project)},
        {"workspace": str(project), "display": "No conversation ID here"},
    ]
    (storage / "history.jsonl").write_text(
        "\n".join(json.dumps(entry) for entry in history) + '\n{"conversationId":',
        encoding="utf-8",
    )

    refs = reader.locate_sessions(project)
    assert {ref.session_id for ref in refs} == {"matched", "newer-matched"}
    assert all(ref.cwd == project.resolve() for ref in refs)
    latest = pick_latest_session(refs, project)
    assert latest is not None and latest.session_id == "newer-matched"
    assert reader.locate_session(project, "other") is None
    assert reader.locate_session(project, "missing-log") is None
    assert reader.locate_session(project, "../brain/matched") is None
    ambiguous = reader.locate_session(project, "ambiguous")
    assert ambiguous is not None and ambiguous.cwd is None
