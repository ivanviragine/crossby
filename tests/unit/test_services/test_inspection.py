"""Read-only inspection from project and persona folders."""

from __future__ import annotations

import json
import os
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from crossby import api
from crossby.ai_tools import AbstractAITool
from crossby.models.ai import AIToolID, RestrictionChannel
from crossby.models.config import MCPServerConfig
from crossby.services.ask import read_grants, session_request
from crossby.services.inspection import _reply, git_read


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr("crossby.services.reads._version", lambda *_: (3, 0, 0))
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


def test_reads_follow_the_selected_checkout_inside_git_hooks(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from crossby.utils.project_files import iter_project_files

    other = tmp_path / "other"
    subprocess.run(["git", "init", "-q", str(other)], check=True)
    (other / "unrelated").touch()
    monkeypatch.setenv("GIT_OBJECT_DIRECTORY", str(other / ".git/objects"))
    monkeypatch.setenv("GIT_DIR", str(other / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(other))
    monkeypatch.setenv("GIT_INDEX_FILE", str(other / ".git/index"))
    assert "staged version" in git_read(project, "git_diff", staged=True)
    assert list(iter_project_files(project, [])) == ["-odd path"]


@pytest.mark.skipif(os.name == "nt", reason="uses a POSIX stand-in executable")
@pytest.mark.parametrize("cancelled", [False, True])
def test_stop_during_inspection_never_launches_the_agent(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cancelled: bool
) -> None:
    binary = tmp_path / "git"
    binary.write_text("#!/bin/sh\nexec sleep 20\n")
    binary.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    req = request_for(
        "codex", project, inspection_root=project, timeout_seconds=10 if cancelled else 0.2
    )
    event = threading.Event()
    if cancelled:
        threading.Timer(0.2, event.set).start()
    start = time.monotonic()
    result = api.ask(req, cancel=event)
    assert time.monotonic() - start < 5
    assert result.status.value == ("cancelled" if cancelled else "timed_out")


@pytest.mark.skipif(os.name == "nt", reason="uses POSIX stand-in executables")
@pytest.mark.parametrize(
    ("tool", "cancelled"), [("claude", False), ("antigravity-cli", True), ("opencode", False)]
)
def test_version_probes_honor_the_ask_deadline_and_cancellation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: str, cancelled: bool
) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    binary = tmp_path / AbstractAITool.get(tool).capabilities().binary
    binary.write_text("#!/bin/sh\nexec sleep 10\n")
    binary.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    req = request_for(tool, root, inspection_root=root, timeout_seconds=2 if cancelled else 0.2)
    event = threading.Event()
    if cancelled:
        threading.Timer(0.2, event.set).start()
    start = time.monotonic()
    result = api.ask(req, cancel=event)
    assert time.monotonic() - start < 1.5
    assert result.status.value == ("cancelled" if cancelled else "timed_out")


def test_search_and_tool_dispatch(project: Path, tmp_path: Path) -> None:
    def call(name: str, **arguments: Any) -> dict[str, Any]:
        return _reply(
            {"id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}},
            project,
            tmp_path,
        )["result"]

    for number in range(305):
        (project / str(number)).touch()
    (project / "zzz").write_text("first\nneedle.*\n")
    assert "zzz" in call("list_files")["content"][0]["text"]
    assert "zzz:2:needle.*" in call("search", query="needle.*")["content"][0]["text"]
    assert call("git_add", paths=["zzz"])["isError"]
    assert call("git_diff", output="bad")["isError"]
    assert "initial" in call("git_show", revision="HEAD")["content"][0]["text"]


@pytest.mark.parametrize("tool", ["codex", "claude", "antigravity-cli"])
def test_inspection_uses_native_or_read_only_session_tools(project: Path, tool: str) -> None:
    request = request_for(tool, project, inspection_root=project)
    (project / "AGENTS.md").write_text("read project instructions")
    with api.prepare_ask(request) as prepared:
        session = session_request(prepared, timeout_seconds=10, environment={})
        assert session.read_only and not session.search_commands
        assert str(project) in session.prompt
        adapter = AbstractAITool.get(tool)
        if tool == "codex":
            assert "--no-optional-locks" in session.prompt
            assert not session.mcp_servers
        else:
            assert set(session.mcp_servers) == {"crossby-inspect"}
            states = {
                item.channel: item for item in adapter.headless_restrictions(session, "3.0.0")
            }
            assert states[RestrictionChannel.SHELL_WRITES].enforced
            assert not states[RestrictionChannel.MCP_TOOLS].enforced
        if tool == "antigravity-cli":
            assert session.working_dir != project
            assert "read project instructions" in (session.working_dir / "AGENTS.md").read_text()
            data = json.loads((session.working_dir / ".agents/mcp_config.json").read_text())
            assert "crossby-inspect" in data["mcpServers"]
    assert not (project / ".agents").exists()
    if tool == "antigravity-cli":
        assert not session.working_dir.exists()


def test_older_tool_and_project_setup_keep_direct_reads(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("crossby.services.reads._version", lambda *_: (1, 5, 5))
    request = request_for("antigravity-cli", project, inspection_root=project)
    with api.prepare_ask(request) as prepared:
        assert prepared.workspace.path == project
        assert "Saved Git snapshot" in prepared.prompt
        assert "complete inventory" in prepared.prompt
        folder = prepared.readable_dirs[0]
        assert "-odd path" in (folder / "inventory.txt").read_text()
        assert "+uncommitted" in (folder / "git-snapshot.txt").read_text()
    assert not folder.exists()


def test_persona_server_collision_falls_back(project: Path, tmp_path: Path) -> None:
    tool = AIToolID.ANTIGRAVITY_CLI
    servers = {"crossby-inspect": MCPServerConfig(command="my-server")}
    persona = api.provision(
        api.OwnedWorkspaceSpec(
            path=tmp_path / "seat",
            tool=tool,
            mcp_servers=api.inspection_servers(tool, project, servers),
        )
    )
    request = api.AskRequest(
        backend=api.CliBackend(tool=tool),
        prompt="inspect",
        workspace=persona,
        inspection_root=project,
    )
    try:
        with api.prepare_ask(request) as prepared:
            session = session_request(prepared, timeout_seconds=10, environment={})
            assert session.mcp_servers["crossby-inspect"]["command"] == "my-server"
            assert "complete inventory" in session.prompt
            assert "Saved Git snapshot" in session.prompt
    finally:
        api.cleanup(persona)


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
    monkeypatch.setattr("crossby.services.reads.read_strategy", lambda tool, **kwargs: "copy")
    folder = tmp_path / "seat"
    folder.mkdir()
    (folder / "context").write_text("keep")
    (project / "nested").mkdir()
    (project / "nested" / "read").write_text("here")
    sibling = tmp_path / "library"
    sibling.mkdir()
    (sibling / "other").write_text("sibling file")
    if os.name != "nt":
        (project / "link").symlink_to("../library/other")
    request = request_for("claude", folder, readable_dirs=(project, sibling))
    with api.prepare_ask(request) as prepared:
        assert prepared.inspection is not None
        target = prepared.inspection.mapped_dirs[project]
        assert (target / "nested" / "read").read_text() == "here"
        if os.name != "nt":
            assert (target / "link").read_text() == "sibling file"
        session = session_request(prepared, timeout_seconds=10, environment={})
        assert str(target) in session.prompt and target.is_relative_to(session.working_dir)
        assert (session.working_dir / "context").read_text() == "keep"
        assert not session.trusted_dirs
    assert not target.exists() and list(folder.iterdir()) == [folder / "context"]


def test_snapshot_preserves_persona_and_in_workspace_reads(
    project: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("crossby.services.reads._version", lambda *_: (1, 19, 5))
    assert read_grants(AIToolID.OPENCODE, [project]) == (project,)
    skill = tmp_path / "sample-skill"
    (skill / "example" / ".git").mkdir(parents=True)
    (skill / "example" / ".git" / "sample").write_text("fixture")
    (skill / "SKILL.md").write_text("Review instructions")
    seat = api.provision(
        api.OwnedWorkspaceSpec(
            path=tmp_path / "persona",
            tool=AIToolID.OPENCODE,
            instructions="reviewer",
            skills=(skill,),
            files={"notes.txt": "notes"},
        )
    )
    request = api.AskRequest(
        backend=api.CliBackend(tool=seat.tool),
        prompt="review",
        workspace=seat,
        inspection_root=project,
    )
    try:
        with api.prepare_ask(request) as prepared:
            session = session_request(prepared, timeout_seconds=10, environment={})
            assert prepared.workspace == seat
            assert session.minimum_version == seat.layout.verified_version
            assert (session.working_dir / "notes.txt").read_text() == "notes"
            assert session.working_dir != seat.path
            assert len(list(session.working_dir.rglob("git-snapshot.txt"))) == 1
    finally:
        api.cleanup(seat)
    with api.prepare_ask(request_for("opencode", project, inspection_root=project)) as prepared:
        session = session_request(prepared, timeout_seconds=10, environment={})
        assert (session.working_dir / "-odd path").read_text() == "uncommitted\n"
        assert len(list(session.working_dir.rglob("git-snapshot.txt"))) == 1
        assert str(session.working_dir) in session.prompt
        assert not session.trusted_dirs
