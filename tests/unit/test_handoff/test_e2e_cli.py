"""End-to-end tests for `crossby handoff`.

Mocks only the external-process boundaries: `AbstractAITool.detect_installed`
(so both adapters pass the installed check) and `subprocess.run` in the
summarizer + CLI launch path. The source readers, handoff writer, path
resolution, and the Typer CLI itself all run for real.
"""

from __future__ import annotations

import errno
import json
import shutil
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest
from typer.testing import CliRunner

from crossby.ai_tools.base import AbstractAITool
from crossby.cli.main import app
from crossby.handoff.prompts import load_launch_template
from crossby.models.ai import AIToolID

_JSON_SUMMARY = (
    '{"current_task": "Refactor auth module", '
    '"key_decisions": ["drop shared cache"], '
    '"modified_files": ["auth.py"], '
    '"blockers": [], '
    '"next_steps": ["run migration"], '
    '"critical_context": "cache is load-bearing"}'
)


def _stage_claude_session(fixtures_dir: Path, fake_home: Path, project_root: Path) -> None:
    """Install a real claude_happy.jsonl fixture into the fake home dir."""
    encoded = str(project_root).replace("/", "-").replace(".", "-")
    session_dir = fake_home / ".claude" / "projects" / encoded
    session_dir.mkdir(parents=True)
    shutil.copy(fixtures_dir / "claude_happy.jsonl", session_dir / "abc.jsonl")


def _make_unified_subprocess_run(launched: dict[str, object]):  # type: ignore[no-untyped-def]
    """Return a fake subprocess.run that dispatches by first-arg binary.

    ``subprocess`` is a shared module singleton — patching ``summarizer.subprocess.run``
    and ``cli.handoff.subprocess.run`` separately collides. A single unified fake
    that inspects the command is simpler and more correct.
    """

    def _run(cmd, **kwargs):  # type: ignore[no-untyped-def]
        binary = cmd[0] if cmd else ""
        if binary == "claude":
            # Summarizer invocation — return canned JSON.
            return subprocess.CompletedProcess(
                args=cmd, returncode=0, stdout=_JSON_SUMMARY, stderr=""
            )
        # Target launch invocation (codex, copilot, etc.) — capture & return 0.
        launched["cmd"] = list(cmd)
        launched["cwd"] = kwargs.get("cwd")
        return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="", stderr="")

    return _run


def test_handoff_claude_to_codex_writes_file_and_launches_under_arg_cap(
    fixtures_dir: Path, tmp_path: Path, monkeypatch
) -> None:
    project_root = tmp_path / "proj"
    project_root.mkdir()
    fake_home = tmp_path / "home"
    monkeypatch.setattr(Path, "home", lambda: fake_home)

    _stage_claude_session(fixtures_dir, fake_home, project_root.resolve())

    launched: dict[str, object] = {}
    fake_run = _make_unified_subprocess_run(launched)

    runner = CliRunner()
    with (
        patch.object(
            AbstractAITool,
            "detect_installed",
            return_value=[AIToolID.CLAUDE, AIToolID.CODEX],
        ),
        patch("subprocess.run", side_effect=fake_run),
    ):
        result = runner.invoke(
            app,
            [
                "handoff",
                "--from",
                "claude",
                "--to",
                "codex",
                "--path",
                str(project_root),
            ],
        )

    assert result.exit_code == 0, result.output

    # 1) Handoff file exists under .crossby/handoffs with expected content.
    handoffs = list((project_root / ".crossby" / "handoffs").glob("HANDOFF-*.md"))
    assert len(handoffs) == 1
    body = handoffs[0].read_text(encoding="utf-8")
    assert "Refactor auth module" in body
    assert "## Key Decisions" in body
    assert "drop shared cache" in body

    # 2) Launch command was assembled for Codex — codex binary + prompt arg.
    assert "cmd" in launched, "codex launch was not invoked"
    cmd = launched["cmd"]
    assert isinstance(cmd, list)
    assert cmd[0] == "codex"
    # Codex takes the initial message as a positional arg — find it.
    prompt_args = [a for a in cmd if isinstance(a, str) and "HANDOFF-" in a]
    assert prompt_args, f"launch command missing handoff path arg: {cmd}"

    # 3) Command total byte size is well under the 4KB safety cap.
    total_bytes = sum(len(a.encode("utf-8")) for a in cmd)
    assert total_bytes < 4 * 1024, f"launch command too large: {total_bytes} bytes"

    # 4) Launch ran in the project root.
    assert launched["cwd"] == project_root.resolve()


def test_handoff_no_launch_skips_target(fixtures_dir: Path, tmp_path: Path, monkeypatch) -> None:
    project_root = tmp_path / "proj"
    project_root.mkdir()
    fake_home = tmp_path / "home"
    monkeypatch.setattr(Path, "home", lambda: fake_home)
    _stage_claude_session(fixtures_dir, fake_home, project_root.resolve())

    launched: dict[str, object] = {}
    fake_run = _make_unified_subprocess_run(launched)

    runner = CliRunner()
    with (
        patch.object(
            AbstractAITool,
            "detect_installed",
            return_value=[AIToolID.CLAUDE, AIToolID.CODEX],
        ),
        patch("subprocess.run", side_effect=fake_run),
    ):
        result = runner.invoke(
            app,
            [
                "handoff",
                "--from",
                "claude",
                "--to",
                "codex",
                "--path",
                str(project_root),
                "--no-launch",
            ],
        )

    assert result.exit_code == 0, result.output
    assert "cmd" not in launched
    handoffs = list((project_root / ".crossby" / "handoffs").glob("HANDOFF-*.md"))
    assert len(handoffs) == 1


@pytest.mark.parametrize("output_kind", ["relative", "absolute", "default"])
@pytest.mark.parametrize("no_launch", [False, True], ids=["launch", "no-launch"])
def test_handoff_output_from_different_cwd(
    fixtures_dir: Path, tmp_path: Path, monkeypatch, output_kind: str, no_launch: bool
) -> None:
    caller = tmp_path / "caller"
    caller.mkdir()
    project_root = tmp_path / "proj"
    project_root.mkdir()
    fake_home = tmp_path / "home"
    monkeypatch.setattr(Path, "home", lambda: fake_home)
    monkeypatch.chdir(caller)
    _stage_claude_session(fixtures_dir, fake_home, project_root.resolve())

    # A same-name project file must never replace the caller's new handoff.
    stale_path = project_root / "handoff.md"
    stale_path.write_text("stale context", encoding="utf-8")
    args = ["handoff", "--from", "claude", "--to", "codex", "--path", "../proj"]
    if output_kind == "relative":
        args.extend(["--output", "handoff.md"])
        expected_path = caller / "handoff.md"
    elif output_kind == "absolute":
        expected_path = tmp_path / "custom output" / "handoff.md"
        args.extend(["--output", str(expected_path)])
    if no_launch:
        args.append("--no-launch")

    launched: dict[str, object] = {}
    with (
        patch.object(
            AbstractAITool,
            "detect_installed",
            return_value=[AIToolID.CLAUDE, AIToolID.CODEX],
        ),
        patch("subprocess.run", side_effect=_make_unified_subprocess_run(launched)),
    ):
        result = CliRunner().invoke(app, args)

    assert result.exit_code == 0, result.output
    if output_kind == "default":
        handoffs = list((project_root / ".crossby" / "handoffs").glob("HANDOFF-*.md"))
        assert len(handoffs) == 1
        expected_path = handoffs[0]
    assert "Refactor auth module" in expected_path.read_text(encoding="utf-8")
    assert stale_path.read_text(encoding="utf-8") == "stale context"
    if output_kind != "relative":
        assert not (caller / "handoff.md").exists()

    if no_launch:
        assert "cmd" not in launched
    else:
        cmd = launched["cmd"]
        assert isinstance(cmd, list)
        assert cmd[0] == "codex"
        assert cmd[1] == load_launch_template().format(path=expected_path.resolve())
        assert launched["cwd"] == project_root.resolve()


def test_handoff_rejects_unsupported_source() -> None:
    runner = CliRunner()
    result = runner.invoke(app, ["handoff", "--from", "antigravity", "--to", "claude"])
    assert result.exit_code == 1
    assert "Antigravity IDE sessions" in result.output


@pytest.mark.parametrize("explicit", [True, False], ids=["explicit-id", "matched-workspace"])
def test_handoff_antigravity_cli_to_codex(
    fixtures_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, explicit: bool
) -> None:
    project = tmp_path / "project"
    project.mkdir()
    home = tmp_path / "home"
    monkeypatch.setattr(Path, "home", lambda: home)
    storage = home / ".gemini" / "antigravity-cli"
    logs = storage / "brain" / "example" / ".system_generated" / "logs"
    logs.mkdir(parents=True)
    shutil.copyfile(fixtures_dir / "antigravity_cli_full.jsonl", logs / "transcript_full.jsonl")

    runner = CliRunner()
    args = ["handoff", "--from", "antigravity-cli", "--to", "codex", "--path", str(project)]
    args.append("--no-launch")
    if explicit:
        result = runner.invoke(app, args)
        assert result.exit_code == 1
        assert "No antigravity-cli sessions" in result.output
        assert "--session-id" in result.output
        args.extend(["--session-id", "example"])
    else:
        (storage / "history.jsonl").write_text(
            json.dumps({"conversationId": "example", "workspace": str(project)}), encoding="utf-8"
        )

    prompts: list[str] = []

    def run_agy(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        assert cmd[0] == "agy"
        assert kwargs["cwd"] == project.resolve()
        prompts.append(cmd[cmd.index("--print") + 1])
        return subprocess.CompletedProcess(cmd, 0, stdout=_JSON_SUMMARY, stderr="")

    with (
        patch.object(AbstractAITool, "detect_installed", return_value=[AIToolID.ANTIGRAVITY_CLI]),
        patch("subprocess.run", side_effect=run_agy),
    ):
        result = runner.invoke(app, args)

    assert result.exit_code == 0, result.output
    assert len(prompts) == 1
    prompt = prompts[0]
    assert "Check the unit tests." in prompt
    assert "tool_call: run_command" in prompt
    assert "12 tests passed." in prompt
    assert "Injected" not in prompt
    assert "Internal reasoning." not in prompt
    (handoff,) = (project / ".crossby" / "handoffs").glob("HANDOFF-*.md")
    assert "antigravity-cli → codex" in handoff.read_text(encoding="utf-8")


def test_handoff_rejects_non_headless_summarizer_tool(
    fixtures_dir: Path, tmp_path: Path, monkeypatch
) -> None:
    """A GUI / non-headless ``--summarizer-tool`` is rejected up front with a
    friendly error, before any subprocess is launched."""
    project_root = tmp_path / "proj"
    project_root.mkdir()
    fake_home = tmp_path / "home"
    monkeypatch.setattr(Path, "home", lambda: fake_home)
    _stage_claude_session(fixtures_dir, fake_home, project_root.resolve())

    launched: dict[str, object] = {}
    fake_run = _make_unified_subprocess_run(launched)

    runner = CliRunner()
    with (
        patch.object(
            AbstractAITool,
            "detect_installed",
            return_value=[AIToolID.CLAUDE, AIToolID.CODEX],
        ),
        patch("subprocess.run", side_effect=fake_run),
    ):
        result = runner.invoke(
            app,
            [
                "handoff",
                "--from",
                "claude",
                "--to",
                "codex",
                "--path",
                str(project_root),
                "--summarizer-tool",
                "vscode",
            ],
        )

    assert result.exit_code == 1
    assert "headless" in result.output.lower()
    # No subprocess (summarizer or launch) was ever spawned.
    assert "cmd" not in launched


def test_handoff_e2big_surfaces_friendly_error(
    fixtures_dir: Path, tmp_path: Path, monkeypatch
) -> None:
    """A mapped ``E2BIG`` from the summarizer surfaces as the friendly
    ``Summarizer failed: ...`` line naming ``--token-budget``, not a raw errno."""
    project_root = tmp_path / "proj"
    project_root.mkdir()
    fake_home = tmp_path / "home"
    monkeypatch.setattr(Path, "home", lambda: fake_home)
    _stage_claude_session(fixtures_dir, fake_home, project_root.resolve())

    def _run(cmd, **kwargs):  # type: ignore[no-untyped-def]
        if cmd and cmd[0] == "claude":
            raise OSError(errno.E2BIG, "Argument list too long")
        return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="", stderr="")

    runner = CliRunner()
    with (
        patch.object(
            AbstractAITool,
            "detect_installed",
            return_value=[AIToolID.CLAUDE, AIToolID.CODEX],
        ),
        patch("subprocess.run", side_effect=_run),
    ):
        result = runner.invoke(
            app,
            [
                "handoff",
                "--from",
                "claude",
                "--to",
                "codex",
                "--path",
                str(project_root),
            ],
        )

    assert result.exit_code == 1
    assert "Summarizer failed" in result.output
    assert "--token-budget" in result.output
    assert "[Errno 7]" not in result.output


def test_handoff_errors_when_session_id_not_found(
    fixtures_dir: Path, tmp_path: Path, monkeypatch
) -> None:
    project_root = tmp_path / "proj"
    project_root.mkdir()
    fake_home = tmp_path / "home"
    monkeypatch.setattr(Path, "home", lambda: fake_home)
    _stage_claude_session(fixtures_dir, fake_home, project_root.resolve())

    runner = CliRunner()
    with patch.object(
        AbstractAITool,
        "detect_installed",
        return_value=[AIToolID.CLAUDE, AIToolID.CODEX],
    ):
        result = runner.invoke(
            app,
            [
                "handoff",
                "--from",
                "claude",
                "--to",
                "codex",
                "--path",
                str(project_root),
                "--session-id",
                "does-not-exist",
            ],
        )
    assert result.exit_code == 1
    assert "does-not-exist" in result.output


def _make_raw_subprocess_run(launched: dict[str, object], summary: str):  # type: ignore[no-untyped-def]
    """Fake subprocess.run that returns free-form text for summarizer, captures launch."""

    def _run(cmd, **kwargs):  # type: ignore[no-untyped-def]
        binary = cmd[0] if cmd else ""
        if binary == "claude":
            return subprocess.CompletedProcess(args=cmd, returncode=0, stdout=summary, stderr="")
        launched["cmd"] = list(cmd)
        launched["cwd"] = kwargs.get("cwd")
        return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="", stderr="")

    return _run


def test_handoff_with_cc_compact_preset_writes_raw_body(
    fixtures_dir: Path, tmp_path: Path, monkeypatch
) -> None:
    project_root = tmp_path / "proj"
    project_root.mkdir()
    fake_home = tmp_path / "home"
    monkeypatch.setattr(Path, "home", lambda: fake_home)
    _stage_claude_session(fixtures_dir, fake_home, project_root.resolve())

    launched: dict[str, object] = {}
    raw_summary = "<analysis>trace</analysis>\n<summary>ship it</summary>"
    fake_run = _make_raw_subprocess_run(launched, raw_summary)

    runner = CliRunner()
    with (
        patch.object(
            AbstractAITool,
            "detect_installed",
            return_value=[AIToolID.CLAUDE, AIToolID.CODEX],
        ),
        patch("subprocess.run", side_effect=fake_run),
    ):
        result = runner.invoke(
            app,
            [
                "handoff",
                "--from",
                "claude",
                "--to",
                "codex",
                "--path",
                str(project_root),
                "--no-launch",
                "--prompt-preset",
                "cc-compact",
            ],
        )

    assert result.exit_code == 0, result.output
    handoffs = list((project_root / ".crossby" / "handoffs").glob("HANDOFF-*.md"))
    assert len(handoffs) == 1
    body = handoffs[0].read_text(encoding="utf-8")
    assert "(raw)" in body
    assert "**Prompt**: cc-compact" in body
    assert "ship it" in body
    assert "<analysis>" not in body
    assert "trace" not in body
    assert "<summary>" not in body
    # None of the structured headings should appear — raw mode skips schema.
    assert "## Current Task" not in body


def test_handoff_errors_when_prompt_and_preset_both_set(tmp_path: Path) -> None:
    custom = tmp_path / "custom.md"
    custom.write_text("my prompt", encoding="utf-8")
    runner = CliRunner()
    result = runner.invoke(
        app,
        [
            "handoff",
            "--from",
            "claude",
            "--to",
            "codex",
            "--prompt",
            str(custom),
            "--prompt-preset",
            "cc-compact",
        ],
    )
    assert result.exit_code == 1
    assert "mutually exclusive" in result.output


def test_handoff_errors_when_custom_prompt_missing(tmp_path: Path) -> None:
    runner = CliRunner()
    result = runner.invoke(
        app,
        [
            "handoff",
            "--from",
            "claude",
            "--to",
            "codex",
            "--prompt",
            str(tmp_path / "nonexistent.md"),
        ],
    )
    assert result.exit_code == 1
    assert "not found" in result.output.lower()


def test_handoff_custom_prompt_with_config_preset_succeeds(
    fixtures_dir: Path, tmp_path: Path, monkeypatch
) -> None:
    """``--prompt custom.md`` must win over a configured non-default preset.

    Regression for #44: previously the resolver overwrote ``prompt_preset``
    with the configured ``cc-compact`` *before* ``_resolve_prompt`` ran, so
    the mutual-exclusivity check fired even though the user only set ``--prompt``.
    """
    project_root = tmp_path / "proj"
    project_root.mkdir()
    fake_home = tmp_path / "home"
    monkeypatch.setattr(Path, "home", lambda: fake_home)
    _stage_claude_session(fixtures_dir, fake_home, project_root.resolve())

    (project_root / ".crossby.yml").write_text(
        "version: 1\nhandoff_defaults:\n  prompt_preset: cc-compact\n",
        encoding="utf-8",
    )

    custom = tmp_path / "custom.md"
    custom.write_text("Custom prompt body — {transcript}", encoding="utf-8")

    launched: dict[str, object] = {}
    fake_run = _make_raw_subprocess_run(launched, "raw summary text")

    runner = CliRunner()
    with (
        patch.object(
            AbstractAITool,
            "detect_installed",
            return_value=[AIToolID.CLAUDE, AIToolID.CODEX],
        ),
        patch("subprocess.run", side_effect=fake_run),
    ):
        result = runner.invoke(
            app,
            [
                "handoff",
                "--from",
                "claude",
                "--to",
                "codex",
                "--path",
                str(project_root),
                "--no-launch",
                "--prompt",
                str(custom),
            ],
        )

    assert result.exit_code == 0, result.output
    assert "mutually exclusive" not in result.output
    handoffs = list((project_root / ".crossby" / "handoffs").glob("HANDOFF-*.md"))
    assert len(handoffs) == 1
    body = handoffs[0].read_text(encoding="utf-8")
    # Custom prompt takes the raw-passthrough path; the resolved prompt source
    # in the handoff body should reference the custom file, not "cc-compact".
    assert str(custom.resolve()) in body
    assert "cc-compact" not in body


def test_handoff_explicit_default_preset_overrides_config(
    fixtures_dir: Path, tmp_path: Path, monkeypatch
) -> None:
    """``--prompt-preset default`` must override a configured non-default preset."""
    project_root = tmp_path / "proj"
    project_root.mkdir()
    fake_home = tmp_path / "home"
    monkeypatch.setattr(Path, "home", lambda: fake_home)
    _stage_claude_session(fixtures_dir, fake_home, project_root.resolve())

    (project_root / ".crossby.yml").write_text(
        "version: 1\nhandoff_defaults:\n  prompt_preset: cc-compact\n",
        encoding="utf-8",
    )

    launched: dict[str, object] = {}
    fake_run = _make_unified_subprocess_run(launched)

    runner = CliRunner()
    with (
        patch.object(
            AbstractAITool,
            "detect_installed",
            return_value=[AIToolID.CLAUDE, AIToolID.CODEX],
        ),
        patch("subprocess.run", side_effect=fake_run),
    ):
        result = runner.invoke(
            app,
            [
                "handoff",
                "--from",
                "claude",
                "--to",
                "codex",
                "--path",
                str(project_root),
                "--no-launch",
                "--prompt-preset",
                "default",
            ],
        )

    assert result.exit_code == 0, result.output
    handoffs = list((project_root / ".crossby" / "handoffs").glob("HANDOFF-*.md"))
    assert len(handoffs) == 1
    body = handoffs[0].read_text(encoding="utf-8")
    # Default preset goes through the structured path; cc-compact would not.
    assert "## Current Task" in body
    assert "(raw)" not in body


def test_handoff_explicit_default_token_budget_overrides_config(
    fixtures_dir: Path, tmp_path: Path, monkeypatch
) -> None:
    """``--token-budget 32000`` must override a configured non-default budget."""
    project_root = tmp_path / "proj"
    project_root.mkdir()
    fake_home = tmp_path / "home"
    monkeypatch.setattr(Path, "home", lambda: fake_home)
    _stage_claude_session(fixtures_dir, fake_home, project_root.resolve())

    (project_root / ".crossby.yml").write_text(
        "version: 1\nhandoff_defaults:\n  token_budget: 16000\n",
        encoding="utf-8",
    )

    launched: dict[str, object] = {}
    fake_run = _make_unified_subprocess_run(launched)

    runner = CliRunner()
    with (
        patch.object(
            AbstractAITool,
            "detect_installed",
            return_value=[AIToolID.CLAUDE, AIToolID.CODEX],
        ),
        patch("subprocess.run", side_effect=fake_run),
    ):
        result = runner.invoke(
            app,
            [
                "handoff",
                "--from",
                "claude",
                "--to",
                "codex",
                "--path",
                str(project_root),
                "--no-launch",
                "--token-budget",
                "32000",
            ],
        )

    assert result.exit_code == 0, result.output
    # The summarizer step prints the active budget — the explicit CLI value
    # must beat the configured 16000.
    assert "budget=32000" in result.output
    assert "budget=16000" not in result.output


def test_handoff_token_budget_zero_produces_friendly_error(tmp_path: Path) -> None:
    """``--token-budget 0`` exits cleanly instead of raising a ValueError."""
    runner = CliRunner()
    result = runner.invoke(
        app,
        [
            "handoff",
            "--from",
            "claude",
            "--to",
            "codex",
            "--path",
            str(tmp_path),
            "--token-budget",
            "0",
        ],
    )
    assert result.exit_code == 1
    assert "must be positive" in result.output
    # No traceback — friendly errors do not bubble exceptions out.
    assert "Traceback" not in result.output


# --- interactive session picker e2e -----------------------------------------

_OLDER_SESSION_JSONL = (
    '{"type":"file-history-snapshot","messageId":"old1","snapshot":{"messageId":"old1",'
    '"trackedFileBackups":{},"timestamp":"2026-03-20T10:00:00.000Z"},"isSnapshotUpdate":false}\n'
    '{"parentUuid":null,"type":"user","message":{"role":"user","content":"Old session user."},'
    '"uuid":"ou1","timestamp":"2026-03-20T10:00:00.100Z","cwd":"/Users/tester/proj",'
    '"sessionId":"session-older"}\n'
    '{"parentUuid":"ou1","type":"assistant","message":{"model":"claude-sonnet-4-6","role":'
    '"assistant","content":[{"type":"text","text":"Old session assistant reply."}]},'
    '"uuid":"oa1","timestamp":"2026-03-20T10:00:02.000Z","cwd":"/Users/tester/proj",'
    '"sessionId":"session-older"}\n'
)

_NEWER_SESSION_JSONL = (
    '{"type":"file-history-snapshot","messageId":"new1","snapshot":{"messageId":"new1",'
    '"trackedFileBackups":{},"timestamp":"2026-03-24T18:35:33.582Z"},"isSnapshotUpdate":false}\n'
    '{"parentUuid":null,"type":"user","message":{"role":"user","content":"Newer session user."},'
    '"uuid":"nu1","timestamp":"2026-03-24T18:35:33.597Z","cwd":"/Users/tester/proj",'
    '"sessionId":"session-newer"}\n'
    '{"parentUuid":"nu1","type":"assistant","message":{"model":"claude-sonnet-4-6","role":'
    '"assistant","content":[{"type":"text","text":"Newer session assistant reply."}]},'
    '"uuid":"na1","timestamp":"2026-03-24T18:35:36.002Z","cwd":"/Users/tester/proj",'
    '"sessionId":"session-newer"}\n'
)


def _stage_two_claude_sessions(fake_home: Path, project_root: Path) -> tuple[str, str]:
    """Install two sessions (newer + older) into the fake home dir.

    Returns (newer_session_id, older_session_id) — the JSONL file stems.
    """
    encoded = str(project_root).replace("/", "-").replace(".", "-")
    session_dir = fake_home / ".claude" / "projects" / encoded
    session_dir.mkdir(parents=True)
    (session_dir / "session_newer.jsonl").write_text(_NEWER_SESSION_JSONL, encoding="utf-8")
    (session_dir / "session_older.jsonl").write_text(_OLDER_SESSION_JSONL, encoding="utf-8")
    return "session_newer", "session_older"


def test_interactive_picker_selects_older_session_when_index_1_chosen(
    tmp_path: Path, monkeypatch
) -> None:
    """With >1 sessions and TTY active, picking index 1 hands off the older session."""
    project_root = tmp_path / "proj"
    project_root.mkdir()
    fake_home = tmp_path / "home"
    monkeypatch.setattr(Path, "home", lambda: fake_home)

    newer_id, older_id = _stage_two_claude_sessions(fake_home, project_root.resolve())

    launched: dict[str, object] = {}
    fake_run = _make_unified_subprocess_run(launched)

    runner = CliRunner()
    with (
        patch.object(
            AbstractAITool,
            "detect_installed",
            return_value=[AIToolID.CLAUDE, AIToolID.CODEX],
        ),
        patch("subprocess.run", side_effect=fake_run),
        patch("crossby.ui.prompts.is_tty", return_value=True),
        patch("crossby.ui.prompts.select", return_value=1),
    ):
        result = runner.invoke(
            app,
            [
                "handoff",
                "--from",
                "claude",
                "--to",
                "codex",
                "--path",
                str(project_root),
                "--no-launch",
            ],
        )

    assert result.exit_code == 0, result.output

    handoffs = list((project_root / ".crossby" / "handoffs").glob("HANDOFF-*.md"))
    assert len(handoffs) == 1
    body = handoffs[0].read_text(encoding="utf-8")
    # The handoff document must reference the older session (index 1 = 2nd-newest).
    assert older_id in body
    assert newer_id not in body
