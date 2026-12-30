"""Read-only inspection from project and persona folders."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest
from crossby.services.inspection import git_read

from crossby import api
from crossby.models.ai import RestrictionChannel
from crossby.services.ask import session_request


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr("crossby.services.reads.detect_tool_version", lambda _: (3, 0, 0))
    root = tmp_path / "repo"
    root.mkdir()

    def git(*args: str) -> None:
        subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)

    git("init", "-q")
    file = root / "-odd path"
    file.write_text("original\n")
    git("add", "--", file.name)
    git("-c", "user.name=test", "-c", "user.email=test@example.org", "commit", "-qm", "initial")
    file.write_text("staged version\n")
    git("add", "--", file.name)
    file.write_text("uncommitted\n")
    return root


def request_for(tool: str, folder: Path, **kwargs: Any) -> api.AskRequest:
    return api.AskRequest(
        backend=api.CliBackend(tool=tool),
        workspace=api.ProjectWorkspace(path=folder),
        prompt="review",
        **kwargs,
    )


def test_git_reads_are_literal_and_leave_the_index_untouched(project: Path) -> None:
    index = project / ".git" / "index"
    before = index.read_bytes(), index.stat().st_mtime_ns
    paths = ["-odd path"]
    assert "MM" in git_read(project, "git_status", paths=paths)
    assert "+uncommitted" in git_read(project, "git_diff", paths=paths)
    assert "+staged version" in git_read(project, "git_diff", paths=paths, staged=True)
    assert "+original" in git_read(project, "git_show", paths=paths)
    assert "initial" in git_read(project, "git_log")
    for arg in ("--output=bad", "HEAD; touch bad"):
        with pytest.raises(ValueError):
            git_read(project, "git_show", revision=arg)
    assert not (project / "bad").exists()
    assert before == (index.read_bytes(), index.stat().st_mtime_ns)
    assert (project / "-odd path").read_text() == "uncommitted\n"


def test_older_tool_and_project_setup_keep_direct_reads(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("crossby.services.reads.detect_tool_version", lambda _: (1, 5, 5))
    request = request_for("antigravity-cli", project, inspection_root=project)
    with api.prepare_ask(request) as prepared:
        assert prepared.workspace.path == project
        assert "Saved Git snapshot" in prepared.prompt
        assert "complete inventory" in prepared.prompt
        folder = prepared.readable_dirs[0]
        assert "-odd path" in (folder / "inventory.txt").read_text()
        assert "+uncommitted" in (folder / "git-snapshot.txt").read_text()
    assert not folder.exists()


def test_no_optional_server_when_isolated(project: Path) -> None:
    request = request_for(
        "claude",
        project,
        inspection_root=project,
        require_blocked={RestrictionChannel.READS_OUTSIDE_WORKSPACE},
    )
    with api.prepare_ask(request) as prepared:
        session = session_request(prepared, timeout_seconds=10, environment={})
        assert session.isolated and not session.mcp_servers and not session.trusted_dirs


def test_snapshot_mapping_lasts_for_the_session(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("crossby.services.reads.read_strategy", lambda tool: "copy")
    folder = tmp_path / "seat"
    folder.mkdir()
    (folder / "context").write_text("keep")
    (project / "nested").mkdir()
    (project / "nested" / "read").write_text("here")
    request = request_for("claude", folder, readable_dirs=(project,))
    with api.prepare_ask(request) as prepared:
        assert prepared.inspection is not None
        target = prepared.inspection.mapped_dirs[project]
        assert (target / "nested" / "read").read_text() == "here"
        session = session_request(prepared, timeout_seconds=10, environment={})
        assert str(target) in session.prompt and target.is_relative_to(session.working_dir)
        assert (session.working_dir / "context").read_text() == "keep"
        assert not session.trusted_dirs
    assert not target.exists() and list(folder.iterdir()) == [folder / "context"]
