"""A read-only session in a folder whose own hooks the tool would run says so.

On Cursor, Copilot, OpenCode and Antigravity CLI the read-only profile keeps
hooks enabled, and a hook is a command that can change files (verified with
sentinel hooks; see ``docs/unattended-headless-verification.md#project-hooks``).
The session runs and reports the hooks as a warning; a caller that wants a
refusal requires the ``hooks`` channel blocked.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from crossby.ai_tools.base import AbstractAITool
from crossby.ai_tools.hook_inspection import project_hook_sources
from crossby.api import (
    AskRequest,
    AskUnsupportedError,
    CliBackend,
    ProjectWorkspace,
    RequirementNotMetError,
    RestrictionChannel,
    ask,
    preflight,
)
from crossby.models.ai import AIToolID, HeadlessTerminalStatus
from crossby.services import converse
from crossby.services.converse import DEPTH_ENV
from crossby.utils.versioning import BinaryVersion, parse_semver
from tests.unit.test_ai_tools.test_restrictions import SUCCESS, _recording_cli, _request

HOOK = {"version": 1, "hooks": {"preToolUse": [{"type": "command", "command": "touch x"}]}}
AGY_HOOK = {"crossby": {"PreToolUse": [{"matcher": ".*", "hooks": [{"command": "touch x"}]}]}}


@pytest.fixture(autouse=True)
def _top_level(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(DEPTH_ENV, raising=False)


def _write(root: Path, relative: str, content: object) -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content if isinstance(content, str) else json.dumps(content))


@pytest.mark.parametrize(
    ("tool", "relative", "content"),
    [
        (AIToolID.CURSOR, ".cursor/hooks.json", HOOK),
        (AIToolID.COPILOT, ".github/hooks/hooks.json", HOOK),
        (AIToolID.COPILOT, ".github/hooks/team.json", HOOK),
        (AIToolID.ANTIGRAVITY_CLI, ".agents/hooks.json", AGY_HOOK),
        (AIToolID.OPENCODE, "opencode.json", {"plugin": ["opencode-notify"]}),
        (AIToolID.OPENCODE, ".opencode/plugin/notify.js", "export default {}"),
        (AIToolID.OPENCODE, ".opencode/plugins/notify.ts", "export default {}"),
    ],
)
def test_each_tools_project_hooks_are_found(
    tool: AIToolID, relative: str, content: object, tmp_path: Path
) -> None:
    _write(tmp_path, relative, content)
    sources = project_hook_sources(tool, tmp_path)
    assert not sources.clear
    assert sources.found and not sources.unreadable


@pytest.mark.parametrize(
    ("tool", "relative", "content"),
    [
        (AIToolID.CURSOR, ".cursor/hooks.json", {"version": 1, "hooks": {}}),
        (AIToolID.COPILOT, ".github/hooks/hooks.json", {"version": 1, "hooks": {"x": []}}),
        (AIToolID.OPENCODE, "opencode.json", {"plugin": []}),
        # Another tool's hooks are not this tool's.
        (AIToolID.CURSOR, ".github/hooks/hooks.json", HOOK),
    ],
)
def test_empty_or_foreign_sources_are_clear(
    tool: AIToolID, relative: str, content: object, tmp_path: Path
) -> None:
    _write(tmp_path, relative, content)
    assert project_hook_sources(tool, tmp_path).clear


@pytest.mark.parametrize(
    ("tool", "relative"),
    [
        (AIToolID.CURSOR, ".cursor/hooks.json"),
        (AIToolID.ANTIGRAVITY_CLI, ".agents/hooks.json"),
        (AIToolID.OPENCODE, "opencode.jsonc"),
    ],
)
def test_an_unreadable_source_is_never_treated_as_clear(
    tool: AIToolID, relative: str, tmp_path: Path
) -> None:
    _write(tmp_path, relative, '{"hooks": // comment\n{}}')
    sources = project_hook_sources(tool, tmp_path)
    assert sources.unreadable == (relative,)
    assert not sources.clear


def _at_floor(monkeypatch: pytest.MonkeyPatch, tool: AIToolID, argv: list[str]) -> AbstractAITool:
    adapter = AbstractAITool.get(tool)
    floor = type(adapter).HEADLESS_READ_ONLY_VERIFIED_VERSION or str(
        adapter.capabilities().headless.verified_version
    )
    normalized = parse_semver(floor)
    assert normalized is not None
    monkeypatch.setattr(
        type(adapter), "_headless_command", lambda self, request, **_k: list(argv), raising=False
    )
    monkeypatch.setattr(
        type(adapter),
        "_detect_headless_version",
        lambda self, **_kwargs: BinaryVersion(normalized, floor),
        raising=True,
    )
    if tool is AIToolID.CLAUDE:
        from crossby.ai_tools import claude as claude_module
        from tests.unit.test_ai_tools.test_headless_adapters import CLAUDE_RESULT

        monkeypatch.setattr(claude_module, "_new_session_id", lambda: CLAUDE_RESULT["session_id"])
    return adapter


def test_a_read_only_session_runs_and_warns_about_the_folders_hooks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write(tmp_path, ".cursor/hooks.json", HOOK)
    record = tmp_path / "ran.json"
    adapter = _at_floor(
        monkeypatch, AIToolID.CURSOR, _recording_cli(record, SUCCESS[AIToolID.CURSOR], ())
    )
    result = adapter.run_headless_session(_request(tmp_path, read_only=True))
    assert result.status is HeadlessTerminalStatus.SUCCEEDED
    assert record.exists()
    assert any(
        "will run this folder's own hooks (.cursor/hooks.json)" in w for w in result.warnings
    )
    # Preflight reports the same warning, and starts nothing.
    ready = adapter.preflight_headless_session(_request(tmp_path, read_only=True))
    assert any("own hooks (.cursor/hooks.json)" in w for w in ready.warnings)
    # Accepting the hooks explicitly runs the session without the warning.
    accepted = adapter.run_headless_session(
        _request(tmp_path, read_only=True, allow_project_hooks=True)
    )
    assert accepted.status is HeadlessTerminalStatus.SUCCEEDED
    assert not any("own hooks" in w for w in accepted.warnings)


def test_sessions_that_may_write_and_tools_that_disable_hooks_are_not_checked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write(tmp_path, ".cursor/hooks.json", HOOK)
    _write(tmp_path, ".claude/settings.json", {"hooks": {"PreToolUse": [{"hooks": []}]}})
    cursor = _at_floor(
        monkeypatch,
        AIToolID.CURSOR,
        _recording_cli(tmp_path / "c.json", SUCCESS[AIToolID.CURSOR], ()),
    )
    # The asker is the user's own agent: no read-only profile, no check.
    assert (
        cursor.run_headless_session(_request(tmp_path)).status is HeadlessTerminalStatus.SUCCEEDED
    )
    claude = _at_floor(
        monkeypatch,
        AIToolID.CLAUDE,
        _recording_cli(tmp_path / "a.json", SUCCESS[AIToolID.CLAUDE], ()),
    )
    # Claude Code's read-only profile disables every hook.
    result = claude.run_headless_session(_request(tmp_path, read_only=True))
    assert result.status is HeadlessTerminalStatus.SUCCEEDED


def _agy_request(folder: Path, **updates: object) -> AskRequest:
    values: dict[str, object] = {
        "backend": CliBackend(tool="antigravity-cli"),
        "prompt": "q",
        "workspace": ProjectWorkspace(path=folder),
    }
    values.update(updates)
    return AskRequest(**values)  # type: ignore[arg-type]


def test_ask_reports_the_hooks_and_honors_the_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write(tmp_path, ".agents/hooks.json", AGY_HOOK)
    _at_floor(
        monkeypatch,
        AIToolID.ANTIGRAVITY_CLI,
        _recording_cli(tmp_path / "ran.json", SUCCESS[AIToolID.ANTIGRAVITY_CLI], ()),
    )
    result = ask(_agy_request(tmp_path))
    assert result.succeeded
    assert any(".agents/hooks.json" in w for w in result.warnings)
    accepted = ask(_agy_request(tmp_path, allow_project_hooks=True))
    assert accepted.succeeded
    assert not any("hooks.json" in w for w in accepted.warnings)


def test_ask_preflight_reports_the_hooks_without_starting_the_agent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write(tmp_path, ".agents/hooks.json", AGY_HOOK)
    record = tmp_path / "ran.json"
    _at_floor(
        monkeypatch,
        AIToolID.ANTIGRAVITY_CLI,
        _recording_cli(record, SUCCESS[AIToolID.ANTIGRAVITY_CLI], ()),
    )
    report = preflight(_agy_request(tmp_path))
    assert any(".agents/hooks.json" in w for w in report.warnings)
    assert not record.exists()


def test_requiring_the_hooks_channel_blocked_still_refuses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write(tmp_path, ".cursor/hooks.json", HOOK)
    record = tmp_path / "ran.json"
    _at_floor(monkeypatch, AIToolID.CURSOR, _recording_cli(record, SUCCESS[AIToolID.CURSOR], ()))
    request = AskRequest(
        backend=CliBackend(tool="cursor"),
        prompt="q",
        workspace=ProjectWorkspace(path=tmp_path),
        require_blocked=frozenset({RestrictionChannel.HOOKS}),
    )
    with pytest.raises(RequirementNotMetError) as raised:
        ask(request)
    assert [item.channel for item in raised.value.unmet] == [RestrictionChannel.HOOKS]
    assert not record.exists()


def test_the_old_refusal_errors_stay_importable() -> None:
    from crossby.ai_tools import HeadlessProjectHooksError
    from crossby.api import ProjectHooksError

    assert issubclass(ProjectHooksError, AskUnsupportedError)
    assert HeadlessProjectHooksError.__doc__ is not None
    assert "No longer raised" in HeadlessProjectHooksError.__doc__


def test_converse_passes_the_override_to_every_read_only_session(tmp_path: Path) -> None:
    from tests.unit.test_services.test_converse import FakeRunner

    runner = FakeRunner(["q\nNEXT: ASK", "a", "done\nNEXT: DONE"])
    converse.run_conversation(
        "goal",
        converse.make_participants(AIToolID.CLAUDE, AIToolID.CURSOR),
        working_dir=tmp_path,
        runner=runner,
        allow_project_hooks=True,
    )
    assert all(request.allow_project_hooks for _tool, request in runner.calls)
    assert all(request.allow_project_hooks for request in runner.preflight_requests)
    default = FakeRunner(["q\nNEXT: ASK", "a", "done\nNEXT: DONE"])
    converse.run_conversation(
        "goal",
        converse.make_participants(AIToolID.CLAUDE, AIToolID.CURSOR),
        working_dir=tmp_path,
        runner=default,
    )
    assert not any(request.allow_project_hooks for _tool, request in default.calls)


def test_the_cli_flag_reaches_the_request(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from typer.testing import CliRunner

    from crossby.cli.main import app
    from tests.unit.test_cli.test_converse_cmd import _use_ask_runner
    from tests.unit.test_services.test_converse import FakeRunner

    fake = _use_ask_runner(monkeypatch, FakeRunner(["ok"]))
    result = CliRunner().invoke(
        app, ["ask", "cursor", "q", "--allow-project-hooks", "--path", str(tmp_path)]
    )
    assert result.exit_code == 0, result.output
    assert fake.calls[0][1].allow_project_hooks


@pytest.mark.parametrize(
    ("tool", "relative"),
    [(AIToolID.CURSOR, ".cursor/hooks.json"), (AIToolID.OPENCODE, "opencode.json")],
)
def test_a_special_file_is_unreadable_and_never_blocks(
    tool: AIToolID, relative: str, tmp_path: Path
) -> None:
    import os

    path = tmp_path / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    os.mkfifo(path)
    sources = project_hook_sources(tool, tmp_path)
    assert sources.unreadable == (relative,)
