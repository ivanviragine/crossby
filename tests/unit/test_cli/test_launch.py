"""Tests for launch CLI command."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, ClassVar
from unittest.mock import MagicMock, patch

import pytest
import yaml
from typer.testing import CliRunner

from crossby.ai_tools import AbstractAITool
from crossby.ai_tools.claude import ClaudeAdapter
from crossby.ai_tools.codex import CodexAdapter
from crossby.ai_tools.copilot import CopilotAdapter
from crossby.ai_tools.plan_mode import PlanModeUnsupportedError
from crossby.cli.main import app
from crossby.models.ai import (
    AIToolID,
    PlanArtifactLocation,
    PlanModeActivation,
    PlanModeCapability,
)

runner = CliRunner()


def _mock_adapter() -> MagicMock:
    """Create a standard mock adapter for launch tests."""
    mock = MagicMock()
    mock.launch.return_value = 0
    mock.capabilities.return_value = MagicMock(
        display_name="Claude Code",
        supports_initial_message=True,
    )
    mock.parse_transcript.return_value = MagicMock(total_tokens=None, session_id=None)
    return mock


@pytest.mark.parametrize("source", ["global", "command", "profile"])
def test_saved_launch_skips_detection_and_picker(tmp_path: Path, source: str) -> None:
    choices = {"tool": "claude", "model": "opus", "effort": "high", "yolo": False}
    args = ["launch", str(tmp_path)]
    if source == "profile":
        config = {"profiles": {"saved": choices}}
        args += ["--profile", "saved"]
    elif source == "command":
        config = {"ai": {"commands": {"saved": choices}}}
        args += ["--command", "saved"]
    else:
        config = {
            "ai": {
                "default_tool": "claude",
                "default_model": "opus",
                "effort": "high",
                "yolo": False,
            }
        }
    (tmp_path / ".crossby.yml").write_text(yaml.safe_dump({"version": 1, **config}))
    with (
        patch("os.isatty", return_value=True),
        patch.object(AbstractAITool, "detect_installed") as detect,
        patch("crossby.services.confirm.confirm_defaults") as confirm,
        patch.object(ClaudeAdapter, "launch", return_value=0) as launch,
    ):
        result = runner.invoke(app, args)
    assert result.exit_code == 0, (result.output, result.exception)
    detect.assert_not_called()
    confirm.assert_not_called()
    assert launch.call_args.kwargs["model"] == "opus"
    assert launch.call_args.kwargs["yolo"] is False


@pytest.mark.parametrize("override", [[], ["--command", "saved"], ["--profile", "saved"]])
def test_overriding_the_tool_skips_only_paired_models(tmp_path: Path, override: list[str]) -> None:
    pair = {"tool": "claude", "model": "opus"}
    config = {
        "version": 1,
        "ai": {
            "default_tool": "claude",
            "default_model": "claude-sonnet-4.6",
            "commands": {"saved": pair},
        },
        "profiles": {"saved": pair},
    }
    (tmp_path / ".crossby.yml").write_text(yaml.safe_dump(config))
    args = ["launch", str(tmp_path), "--tool", "codex", *override]
    with patch.object(CodexAdapter, "launch", return_value=0) as launch:
        assert runner.invoke(app, args).exit_code == 0
        assert launch.call_args.kwargs["model"] is None
        assert runner.invoke(app, [*args, "--model", "opus"]).exit_code == 0
        assert launch.call_args.kwargs["model"] == "opus"


@pytest.mark.parametrize("tool", ["cursor", "antigravity-cli", "grok"])
def test_tool_switch_without_a_model_reports_native_effort(tmp_path: Path, tool: str) -> None:
    config = {"version": 1, "ai": {"default_tool": "claude", "default_model": "opus"}}
    (tmp_path / ".crossby.yml").write_text(yaml.safe_dump(config))
    args = ["launch", str(tmp_path), "--tool", tool, "--effort", "high"]
    with patch.object(type(AbstractAITool.get(tool)), "launch", return_value=0) as launch:
        result = runner.invoke(app, args)
    assert result.exit_code == 0, result.output
    assert launch.call_args.kwargs["model"] is None
    assert launch.call_args.kwargs["effort"] is None
    assert "needs a model to apply effort" in result.output


def test_switching_tools_uses_the_selected_tools_complexity_settings(tmp_path: Path) -> None:
    config = {
        "version": 1,
        "models": {
            "claude": {"complex": "opus", "complex_effort": "high"},
            "codex": {"complex": "my-codex-alias", "complex_effort": "medium"},
        },
    }
    (tmp_path / ".crossby.yml").write_text(yaml.safe_dump(config))
    with (
        patch("os.isatty", return_value=True),
        patch("crossby.ui.prompts.is_tty", return_value=True),
        patch("crossby.ui.prompts.select", side_effect=[1, 1, 0]),
        patch.object(
            AbstractAITool, "detect_installed", return_value=[AIToolID.CLAUDE, AIToolID.CODEX]
        ),
        patch.object(CodexAdapter, "launch", return_value=0) as launch,
    ):
        result = runner.invoke(app, ["launch", str(tmp_path), "--complexity", "complex"])
    assert result.exit_code == 0, (result.output, result.exception)
    assert launch.call_args.kwargs["model"] == "my-codex-alias"
    assert launch.call_args.kwargs["effort"].value == "medium"


class TestNetworkFlag:
    """--network is capability-gated: forwarded to Codex, warned+ignored elsewhere."""

    def _run(self, tmp_path: Path, *, supports_network: bool) -> tuple[Any, MagicMock]:
        (tmp_path / ".crossby.yml").write_text("version: 1\nai:\n  default_tool: claude\n")
        mock_adapter = MagicMock()
        mock_adapter.launch.return_value = 0
        mock_adapter.capabilities.return_value = MagicMock(
            display_name="A Tool",
            supports_initial_message=True,
            supports_trusted_dirs=False,
            supports_network_access=supports_network,
        )
        mock_adapter.parse_transcript.return_value = MagicMock(total_tokens=None, session_id=None)
        with (
            patch("crossby.ai_tools.base.AbstractAITool.get", return_value=mock_adapter),
            patch(
                "crossby.services.ai_resolution.confirm_ai_selection",
                return_value=("claude", None, None, False, False, False),
            ),
        ):
            result = runner.invoke(app, ["launch", str(tmp_path), "--tool", "claude", "--network"])
        return result, mock_adapter

    def test_forwarded_when_supported(self, tmp_path: Path) -> None:
        result, mock_adapter = self._run(tmp_path, supports_network=True)
        assert result.exit_code == 0, result.output
        assert mock_adapter.launch.call_args.kwargs["network_access"] is True
        assert "does not support --network" not in result.output

    def test_warned_and_ignored_when_unsupported(self, tmp_path: Path) -> None:
        result, mock_adapter = self._run(tmp_path, supports_network=False)
        assert result.exit_code == 0, result.output
        assert mock_adapter.launch.call_args.kwargs["network_access"] is None
        assert "does not support --network" in result.output


class TestTranscriptRelativePath:
    """Relative --transcript path is resolved against work_dir before use."""

    def test_relative_transcript_resolved_against_work_dir(self, tmp_path: Path) -> None:
        """crossby launch /proj --transcript deep/session.txt creates /proj/deep/ and passes
        the absolute path to adapter.launch."""
        work_dir = tmp_path / "proj"
        work_dir.mkdir()
        (work_dir / ".crossby.yml").write_text("version: 1\nai:\n  default_tool: claude\n")

        mock_adapter = MagicMock()
        mock_adapter.launch.return_value = 0
        mock_adapter.capabilities.return_value = MagicMock(
            display_name="Claude Code",
            supports_initial_message=True,
            supports_trusted_dirs=False,
        )
        mock_adapter.parse_transcript.return_value = MagicMock(total_tokens=None, session_id=None)

        with (
            patch("crossby.ai_tools.base.AbstractAITool.get", return_value=mock_adapter),
            patch(
                "crossby.services.ai_resolution.confirm_ai_selection",
                return_value=("claude", None, None, False, False, False),
            ),
        ):
            result = runner.invoke(
                app,
                ["launch", str(work_dir), "--tool", "claude", "--transcript", "deep/session.txt"],
            )

        assert result.exit_code == 0, result.output
        expected_transcript = work_dir / "deep" / "session.txt"
        assert expected_transcript.parent.is_dir()
        _, kwargs = mock_adapter.launch.call_args
        assert kwargs.get("transcript_path") == expected_transcript


class TestTranscriptParentDir:
    """Fix 3: transcript parent directory is created before launch."""

    def test_transcript_parent_dir_created_before_launch(self, tmp_path: Path) -> None:
        """The real launch() must create the transcript parent dir before adapter.launch()."""
        transcript = tmp_path / "deep" / "nested" / "transcript.txt"
        config_file = tmp_path / ".crossby.yml"
        config_file.write_text("version: 1\nai:\n  default_tool: claude\n")

        call_order: list[str] = []

        mock_adapter = MagicMock()

        def fake_launch(**kwargs: object) -> int:
            if transcript.parent.is_dir():
                call_order.append("launch_after_mkdir")
            else:
                call_order.append("launch_before_mkdir")
            return 0

        mock_adapter.launch.side_effect = fake_launch
        mock_adapter.capabilities.return_value = MagicMock(
            display_name="Claude Code",
            supports_initial_message=True,
        )
        mock_adapter.parse_transcript.return_value = MagicMock(total_tokens=None, session_id=None)

        with (
            patch("crossby.ai_tools.base.AbstractAITool.get", return_value=mock_adapter),
            patch(
                "crossby.services.ai_resolution.confirm_ai_selection",
                return_value=("claude", None, None, False, False, False),
            ),
        ):
            result = runner.invoke(
                app,
                ["launch", str(tmp_path), "--tool", "claude", "--transcript", str(transcript)],
            )

        assert result.exit_code == 0, result.output
        assert call_order == ["launch_after_mkdir"]
        assert transcript.parent.is_dir()

    def test_launch_works_without_transcript(self, tmp_path: Path) -> None:
        """Launch without --transcript should not fail."""
        config_file = tmp_path / ".crossby.yml"
        config_file.write_text("version: 1\nai:\n  default_tool: claude\n")

        mock_adapter = MagicMock()
        mock_adapter.launch.return_value = 0
        mock_adapter.capabilities.return_value = MagicMock(
            display_name="Claude Code",
            supports_initial_message=True,
        )

        with (
            patch("crossby.ai_tools.base.AbstractAITool.get", return_value=mock_adapter),
            patch(
                "crossby.services.ai_resolution.confirm_ai_selection",
                return_value=("claude", None, None, False, False, False),
            ),
        ):
            result = runner.invoke(app, ["launch", str(tmp_path), "--tool", "claude"])

        assert result.exit_code == 0, result.output
        mock_adapter.launch.assert_called_once()


class TestResumeFlag:
    """--resume routes to build_resume_command and run_with_transcript."""

    def _make_adapter(
        self, supports_resume: bool = True, supports_network: bool = False
    ) -> MagicMock:
        adapter = MagicMock()
        adapter.capabilities.return_value = MagicMock(
            display_name="Claude Code",
            supports_resume=supports_resume,
            supports_initial_message=True,
            supports_network_access=supports_network,
        )
        adapter.build_resume_command.return_value = ["claude", "--resume", "abc-123"]
        adapter.parse_transcript.return_value = MagicMock(total_tokens=None, session_id=None)
        return adapter

    def test_resume_network_warned_and_ignored_on_unsupported_tool(self, tmp_path: Path) -> None:
        """--resume --network on a non-Codex tool warns and passes network_access=None."""
        (tmp_path / ".crossby.yml").write_text("version: 1\nai:\n  default_tool: claude\n")
        mock_adapter = self._make_adapter(supports_network=False)
        with (
            patch("crossby.ai_tools.base.AbstractAITool.get", return_value=mock_adapter),
            patch(
                "crossby.services.ai_resolution.confirm_ai_selection",
                return_value=("claude", None, None, False, False, False),
            ),
            patch("crossby.utils.process.run_with_transcript", return_value=0),
        ):
            result = runner.invoke(
                app,
                ["launch", str(tmp_path), "--tool", "claude", "--resume", "abc-123", "--network"],
            )
        assert result.exit_code == 0, result.output
        assert "does not support --network" in result.output
        assert mock_adapter.build_resume_command.call_args.kwargs["network_access"] is None

    def test_resume_calls_build_resume_command(self, tmp_path: Path) -> None:
        """--resume reaches adapter.build_resume_command with the correct session ID."""
        config_file = tmp_path / ".crossby.yml"
        config_file.write_text("version: 1\nai:\n  default_tool: claude\n")
        mock_adapter = self._make_adapter()

        with (
            patch("crossby.ai_tools.base.AbstractAITool.get", return_value=mock_adapter),
            patch(
                "crossby.services.ai_resolution.confirm_ai_selection",
                return_value=("claude", None, None, False, False, False),
            ),
            patch("crossby.utils.process.run_with_transcript", return_value=0) as mock_run,
        ):
            result = runner.invoke(
                app, ["launch", str(tmp_path), "--tool", "claude", "--resume", "abc-123"]
            )

        assert result.exit_code == 0, result.output
        # Resume now forwards the sandbox context (working_dir + the gated
        # network flag) so a Codex worktree resume can grant its writable roots.
        mock_adapter.build_resume_command.assert_called_once_with(
            "abc-123", working_dir=tmp_path.resolve(), network_access=None
        )
        mock_run.assert_called_once()
        launched_cmd = mock_run.call_args[0][0]
        assert launched_cmd == ["claude", "--resume", "abc-123"]
        # Normal adapter.launch() must NOT be called
        mock_adapter.launch.assert_not_called()

    def test_resume_unsupported_tool_exits_1(self, tmp_path: Path) -> None:
        """--resume with a tool that lacks supports_resume exits 1."""
        config_file = tmp_path / ".crossby.yml"
        config_file.write_text("version: 1\nai:\n  default_tool: cursor\n")
        mock_adapter = self._make_adapter(supports_resume=False)

        with (
            patch("crossby.ai_tools.base.AbstractAITool.get", return_value=mock_adapter),
            patch(
                "crossby.services.ai_resolution.confirm_ai_selection",
                return_value=("cursor", None, None, False, False, False),
            ),
        ):
            result = runner.invoke(
                app, ["launch", str(tmp_path), "--tool", "cursor", "--resume", "any"]
            )

        assert result.exit_code == 1
        assert "does not support session resume" in result.output

    def test_resume_build_command_returns_none_exits_1(self, tmp_path: Path) -> None:
        """Adapter claims supports_resume but build_resume_command returns None → exits 1."""
        config_file = tmp_path / ".crossby.yml"
        config_file.write_text("version: 1\nai:\n  default_tool: claude\n")
        mock_adapter = self._make_adapter(supports_resume=True)
        mock_adapter.build_resume_command.return_value = None

        with (
            patch("crossby.ai_tools.base.AbstractAITool.get", return_value=mock_adapter),
            patch(
                "crossby.services.ai_resolution.confirm_ai_selection",
                return_value=("claude", None, None, False, False, False),
            ),
        ):
            result = runner.invoke(
                app, ["launch", str(tmp_path), "--tool", "claude", "--resume", "abc-123"]
            )

        assert result.exit_code == 1
        assert "build_resume_command returned None" in result.output

    def test_resume_with_transcript(self, tmp_path: Path) -> None:
        """--resume + --transcript creates transcript dir and parses the transcript."""
        config_file = tmp_path / ".crossby.yml"
        config_file.write_text("version: 1\nai:\n  default_tool: claude\n")
        transcript = tmp_path / "deep" / "session.txt"
        mock_adapter = self._make_adapter(supports_resume=True)
        mock_adapter.parse_transcript.return_value = MagicMock(
            total_tokens=1000, session_id="abc-123"
        )
        # Make the transcript file exist so parse_transcript is triggered
        transcript.parent.mkdir(parents=True, exist_ok=True)
        transcript.write_text("")

        with (
            patch("crossby.ai_tools.base.AbstractAITool.get", return_value=mock_adapter),
            patch(
                "crossby.services.ai_resolution.confirm_ai_selection",
                return_value=("claude", None, None, False, False, False),
            ),
            patch("crossby.utils.process.run_with_transcript", return_value=0),
        ):
            result = runner.invoke(
                app,
                [
                    "launch",
                    str(tmp_path),
                    "--tool",
                    "claude",
                    "--resume",
                    "abc-123",
                    "--transcript",
                    str(transcript),
                ],
            )

        assert result.exit_code == 0, result.output
        assert transcript.parent.is_dir()
        mock_adapter.parse_transcript.assert_called_once_with(transcript)


class TestTrustedDirFlag:
    """--trusted-dir passes directories through to adapter.launch."""

    def _make_adapter(self, supports_trusted_dirs: bool = True) -> MagicMock:
        adapter = MagicMock()
        adapter.launch.return_value = 0
        adapter.capabilities.return_value = MagicMock(
            display_name="Claude Code",
            supports_resume=False,
            supports_initial_message=True,
            supports_trusted_dirs=supports_trusted_dirs,
        )
        adapter.parse_transcript.return_value = MagicMock(total_tokens=None, session_id=None)
        return adapter

    def test_single_trusted_dir_passed_to_launch(self, tmp_path: Path) -> None:
        """A single --trusted-dir value reaches adapter.launch as trusted_dirs."""
        config_file = tmp_path / ".crossby.yml"
        config_file.write_text("version: 1\nai:\n  default_tool: claude\n")
        mock_adapter = self._make_adapter()

        with (
            patch("crossby.ai_tools.base.AbstractAITool.get", return_value=mock_adapter),
            patch(
                "crossby.services.ai_resolution.confirm_ai_selection",
                return_value=("claude", None, None, False, False, False),
            ),
        ):
            result = runner.invoke(
                app,
                ["launch", str(tmp_path), "--tool", "claude", "--trusted-dir", "/tmp/plan"],
            )

        assert result.exit_code == 0, result.output
        mock_adapter.launch.assert_called_once()
        _, kwargs = mock_adapter.launch.call_args
        assert kwargs.get("trusted_dirs") == ["/tmp/plan"]

    def test_multiple_trusted_dirs_passed_to_launch(self, tmp_path: Path) -> None:
        """Multiple --trusted-dir values are collected and passed as a list."""
        config_file = tmp_path / ".crossby.yml"
        config_file.write_text("version: 1\nai:\n  default_tool: claude\n")
        mock_adapter = self._make_adapter()

        with (
            patch("crossby.ai_tools.base.AbstractAITool.get", return_value=mock_adapter),
            patch(
                "crossby.services.ai_resolution.confirm_ai_selection",
                return_value=("claude", None, None, False, False, False),
            ),
        ):
            result = runner.invoke(
                app,
                [
                    "launch",
                    str(tmp_path),
                    "--tool",
                    "claude",
                    "--trusted-dir",
                    "/a",
                    "--trusted-dir",
                    "/b",
                ],
            )

        assert result.exit_code == 0, result.output
        mock_adapter.launch.assert_called_once()
        _, kwargs = mock_adapter.launch.call_args
        assert set(kwargs.get("trusted_dirs", [])) == {"/a", "/b"}

    def test_trusted_dir_unsupported_tool_exits_1(self, tmp_path: Path) -> None:
        """--trusted-dir with a tool that lacks supports_trusted_dirs exits 1."""
        config_file = tmp_path / ".crossby.yml"
        config_file.write_text("version: 1\nai:\n  default_tool: cursor\n")
        mock_adapter = self._make_adapter(supports_trusted_dirs=False)

        with (
            patch("crossby.ai_tools.base.AbstractAITool.get", return_value=mock_adapter),
            patch(
                "crossby.services.ai_resolution.confirm_ai_selection",
                return_value=("cursor", None, None, False, False, False),
            ),
        ):
            result = runner.invoke(
                app,
                ["launch", str(tmp_path), "--tool", "cursor", "--trusted-dir", "/tmp/plan"],
            )

        assert result.exit_code == 1
        assert "does not support --trusted-dir" in result.output


class TestProfileFlag:
    """Test --profile flag loads settings from .crossby.yml profiles."""

    def test_profile_applies_tool_override(self, tmp_path: Path) -> None:
        config = {
            "version": 1,
            "profiles": {
                "ccyolo": {"tool": "claude", "yolo": True, "effort": "max"},
            },
        }
        (tmp_path / ".crossby.yml").write_text(yaml.dump(config))

        adapter = _mock_adapter()
        with (
            patch("crossby.ai_tools.base.AbstractAITool.get", return_value=adapter),
            patch(
                "crossby.services.ai_resolution.confirm_ai_selection",
                return_value=("claude", None, None, False, False, True),
            ),
        ):
            result = runner.invoke(
                app,
                ["launch", str(tmp_path), "--profile", "ccyolo"],
            )

        assert result.exit_code == 0, result.output
        adapter.launch.assert_called_once()

    def test_unknown_profile_exits_1(self, tmp_path: Path) -> None:
        (tmp_path / ".crossby.yml").write_text("version: 1\n")
        result = runner.invoke(
            app,
            ["launch", str(tmp_path), "--profile", "nonexistent"],
        )
        assert result.exit_code == 1
        assert "Unknown profile" in result.output

    def test_cli_flags_override_profile(self, tmp_path: Path) -> None:
        config = {
            "version": 1,
            "profiles": {
                "fast": {"tool": "cursor", "model": "haiku"},
            },
        }
        (tmp_path / ".crossby.yml").write_text(yaml.dump(config))

        adapter = _mock_adapter()
        with (
            patch("crossby.ai_tools.base.AbstractAITool.get", return_value=adapter),
            patch(
                "crossby.services.ai_resolution.confirm_ai_selection",
                return_value=("claude", "opus", None, False, False, False),
            ),
        ):
            result = runner.invoke(
                app,
                [
                    "launch",
                    str(tmp_path),
                    "--profile",
                    "fast",
                    "--tool",
                    "claude",
                    "--model",
                    "opus",
                ],
            )

        assert result.exit_code == 0, result.output

    def test_launch_without_config_file(self, tmp_path: Path) -> None:
        """Launch works without any .crossby.yml — auto-detects everything."""
        adapter = _mock_adapter()
        with (
            patch("crossby.ai_tools.base.AbstractAITool.get", return_value=adapter),
            patch(
                "crossby.ai_tools.base.AbstractAITool.detect_installed",
                return_value=["claude"],
            ),
            patch(
                "crossby.services.ai_resolution.confirm_ai_selection",
                return_value=("claude", None, None, False, False, False),
            ),
        ):
            result = runner.invoke(
                app,
                ["launch", str(tmp_path), "--tool", "claude"],
            )

        assert result.exit_code == 0, result.output
        adapter.launch.assert_called_once()


class TestProfileNativeAllowTools:
    """Real CLI-to-argv coverage for Copilot profile-native approvals."""

    _ALLOW_TOOLS: ClassVar[list[str]] = ["shell(git:*)", "github", "github(create_issue)"]

    @staticmethod
    def _passthrough(tool: Any, model: Any, **kw: Any) -> tuple[Any, ...]:
        return (
            tool,
            model,
            kw.get("resolved_effort"),
            kw.get("resolved_accept_edits", False),
            kw.get("resolved_auto", False),
            kw.get("resolved_yolo", False),
        )

    @staticmethod
    def _allow_values(cmd: list[str]) -> list[str]:
        return [cmd[index + 1] for index, arg in enumerate(cmd) if arg == "--allow-tool"]

    def _write_config(
        self,
        tmp_path: Path,
        *,
        tool: str = "copilot",
        scenes: dict[str, Any] | None = None,
    ) -> None:
        config: dict[str, Any] = {
            "version": 1,
            "profiles": {"cop": {"tool": tool, "allow_tools": self._ALLOW_TOOLS}},
        }
        if scenes is not None:
            config["scenes"] = scenes
        (tmp_path / ".crossby.yml").write_text(yaml.dump(config), encoding="utf-8")

    def test_profile_approvals_reach_real_copilot_plain_launch(self, tmp_path: Path) -> None:
        self._write_config(tmp_path)
        assert isinstance(AbstractAITool.get("copilot"), CopilotAdapter)

        with (
            patch(
                "crossby.services.ai_resolution.confirm_ai_selection",
                side_effect=self._passthrough,
            ),
            patch("crossby.utils.process.run_with_transcript", return_value=0) as run,
        ):
            result = runner.invoke(app, ["launch", str(tmp_path), "--profile", "cop"])

        assert result.exit_code == 0, result.output
        assert self._allow_values(run.call_args.args[0]) == self._ALLOW_TOOLS

    def test_positional_profile_approvals_reach_real_copilot_launch(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._write_config(tmp_path)
        monkeypatch.chdir(tmp_path)

        with (
            patch(
                "crossby.services.ai_resolution.confirm_ai_selection",
                side_effect=self._passthrough,
            ),
            patch("crossby.utils.process.run_with_transcript", return_value=0) as run,
        ):
            result = runner.invoke(app, ["launch", "cop"])

        assert result.exit_code == 0, result.output
        assert self._allow_values(run.call_args.args[0]) == self._ALLOW_TOOLS

    def test_plain_and_noop_scene_launches_share_profile_approvals(self, tmp_path: Path) -> None:
        self._write_config(
            tmp_path,
            scenes={"noop": {"profile": "cop", "mcp": {"include": ["github"]}}},
        )

        with (
            patch("crossby.ai_tools.base.AbstractAITool.detect_installed", return_value=[]),
            patch(
                "crossby.services.ai_resolution.confirm_ai_selection",
                side_effect=self._passthrough,
            ),
            patch("crossby.utils.process.run_with_transcript", return_value=0) as run,
        ):
            plain = runner.invoke(app, ["launch", str(tmp_path), "--profile", "cop"])
            scene = runner.invoke(app, ["launch", str(tmp_path), "--scene", "noop"])

        assert plain.exit_code == 0, plain.output
        assert scene.exit_code == 0, scene.output
        plain_cmd, scene_cmd = [call.args[0] for call in run.call_args_list]
        assert self._allow_values(plain_cmd) == self._ALLOW_TOOLS
        assert self._allow_values(scene_cmd) == self._ALLOW_TOOLS

    def test_scene_filters_excluded_mcp_approvals_but_not_other_native_values(
        self, tmp_path: Path
    ) -> None:
        self._write_config(
            tmp_path,
            scenes={"narrow": {"mcp": {"include": ["linear"]}}},
        )
        (tmp_path / ".mcp.json").write_text(
            json.dumps({"mcpServers": {"github": {"command": "gh"}, "linear": {"command": "lin"}}}),
            encoding="utf-8",
        )
        # Add Copilot's alternate MCP spelling too; all github variants must go.
        config = yaml.safe_load((tmp_path / ".crossby.yml").read_text(encoding="utf-8"))
        config["profiles"]["cop"]["allow_tools"].insert(2, "github__create_issue")
        (tmp_path / ".crossby.yml").write_text(yaml.safe_dump(config), encoding="utf-8")

        with (
            patch("crossby.ai_tools.base.AbstractAITool.detect_installed", return_value=[]),
            patch(
                "crossby.services.ai_resolution.confirm_ai_selection",
                side_effect=self._passthrough,
            ),
            patch("crossby.utils.process.run_with_transcript", return_value=0) as run,
        ):
            result = runner.invoke(
                app, ["launch", str(tmp_path), "--profile", "cop", "--scene", "narrow"]
            )

        assert result.exit_code == 0, result.output
        cmd = run.call_args.args[0]
        disable_index = cmd.index("--disable-mcp-server")
        assert cmd[disable_index : disable_index + 2] == ["--disable-mcp-server", "github"]
        assert self._allow_values(cmd) == ["shell(git:*)"]

    def test_non_copilot_adapter_ignores_profile_native_approvals(self, tmp_path: Path) -> None:
        self._write_config(tmp_path, tool="claude")
        assert isinstance(AbstractAITool.get("claude"), ClaudeAdapter)

        with (
            patch(
                "crossby.services.ai_resolution.confirm_ai_selection",
                side_effect=self._passthrough,
            ),
            patch("crossby.utils.process.run_with_transcript", return_value=0) as run,
        ):
            result = runner.invoke(app, ["launch", str(tmp_path), "--profile", "cop"])

        assert result.exit_code == 0, result.output
        assert "--allow-tool" not in run.call_args.args[0]


class TestPlanFlag:
    """`--plan` forwards plan_mode=True to the adapter when supported."""

    def _launch_with_plan(
        self,
        tmp_path: Path,
        tool: str,
        *,
        supports_plan_mode: bool,
    ) -> tuple[MagicMock, Any]:
        (tmp_path / ".crossby.yml").write_text(f"version: 1\nai:\n  default_tool: {tool}\n")
        adapter = MagicMock()
        adapter.launch.return_value = 0
        adapter.capabilities.return_value = MagicMock(
            display_name=tool.title(),
            supports_initial_message=True,
            supports_trusted_dirs=False,
            supports_plan_mode=supports_plan_mode,
        )
        if not supports_plan_mode:
            capability = PlanModeCapability(
                activation=PlanModeActivation.UNSUPPORTED,
                activation_detail="No native selector is available.",
                version_requirement="A CLI release exposing a native selector.",
                initial_prompt_after_activation=False,
                artifact_location=PlanArtifactLocation.UNAVAILABLE,
                artifact_location_detail="Native plan artifacts are unavailable.",
                remediation="Use a supported planning harness.",
            )
            adapter.validate_plan_mode_request.side_effect = PlanModeUnsupportedError.for_tool(
                tool_id=AIToolID(tool),
                display_name=tool.title(),
                capability=capability,
            )
        adapter.parse_transcript.return_value = MagicMock(total_tokens=None, session_id=None)

        with (
            patch("crossby.ai_tools.base.AbstractAITool.get", return_value=adapter),
            patch(
                "crossby.services.ai_resolution.confirm_ai_selection",
                return_value=(tool, None, None, False, False, False),
            ),
        ):
            result = runner.invoke(app, ["launch", str(tmp_path), "--tool", tool, "--plan"])
        return adapter, result

    def test_plan_flag_forwards_to_copilot(self, tmp_path: Path) -> None:
        adapter, result = self._launch_with_plan(tmp_path, "copilot", supports_plan_mode=True)
        assert result.exit_code == 0, result.output
        _, kwargs = adapter.launch.call_args
        assert kwargs.get("plan_mode") is True

    def test_plan_flag_forwards_to_claude(self, tmp_path: Path) -> None:
        adapter, result = self._launch_with_plan(tmp_path, "claude", supports_plan_mode=True)
        assert result.exit_code == 0, result.output
        _, kwargs = adapter.launch.call_args
        assert kwargs.get("plan_mode") is True

    def test_plan_flag_forwards_to_antigravity_cli(self, tmp_path: Path) -> None:
        adapter, result = self._launch_with_plan(
            tmp_path, "antigravity-cli", supports_plan_mode=True
        )
        assert result.exit_code == 0, result.output
        _, kwargs = adapter.launch.call_args
        assert kwargs.get("plan_mode") is True

    def test_plan_flag_rejected_when_unsupported(self, tmp_path: Path) -> None:
        adapter, result = self._launch_with_plan(tmp_path, "codex", supports_plan_mode=False)
        assert result.exit_code == 1, result.output
        adapter.launch.assert_not_called()

    def test_no_plan_flag_forwards_false(self, tmp_path: Path) -> None:
        (tmp_path / ".crossby.yml").write_text("version: 1\nai:\n  default_tool: claude\n")
        adapter = _mock_adapter()
        adapter.capabilities.return_value = MagicMock(
            display_name="Claude",
            supports_initial_message=True,
            supports_trusted_dirs=False,
            supports_plan_mode=True,
        )
        with (
            patch("crossby.ai_tools.base.AbstractAITool.get", return_value=adapter),
            patch(
                "crossby.services.ai_resolution.confirm_ai_selection",
                return_value=("claude", None, None, False, False, False),
            ),
        ):
            result = runner.invoke(app, ["launch", str(tmp_path), "--tool", "claude"])

        assert result.exit_code == 0, result.output
        _, kwargs = adapter.launch.call_args
        assert kwargs.get("plan_mode") is False


class TestNativePlanContractCLI:
    @pytest.mark.parametrize("tool", ["vscode", "antigravity"])
    def test_unsupported_tools_fail_before_launch(self, tmp_path: Path, tool: str) -> None:
        (tmp_path / ".crossby.yml").write_text(f"version: 1\nai:\n  default_tool: {tool}\n")
        with (
            patch("crossby.utils.process.run_with_transcript") as base_run,
            patch("crossby.ai_tools.vscode.run_with_transcript") as vscode_run,
            patch("crossby.ai_tools.antigravity.run_with_transcript") as antigravity_run,
        ):
            result = runner.invoke(
                app,
                ["launch", str(tmp_path), "--tool", tool, "--plan", "--prompt", "Plan this"],
            )
        assert result.exit_code == 1, result.output
        assert "cannot guarantee native plan mode" in result.output
        assert "Remediation:" in result.output
        base_run.assert_not_called()
        vscode_run.assert_not_called()
        antigravity_run.assert_not_called()

    def test_unverified_installed_version_fails_before_launch(self, tmp_path: Path) -> None:
        (tmp_path / ".crossby.yml").write_text("version: 1\nai:\n  default_tool: opencode\n")
        with (
            patch("crossby.utils.versioning.detect_binary_version", return_value=(1, 17, 0)),
            patch("crossby.utils.process.run_with_transcript") as run,
        ):
            result = runner.invoke(
                app,
                ["launch", str(tmp_path), "--tool", "opencode", "--plan"],
            )
        assert result.exit_code == 1, result.output
        assert "oldest release verified by this adapter is 1.18.29" in result.output
        run.assert_not_called()

    @pytest.mark.parametrize("flag", ["--accept-edits"])
    def test_plan_conflicts_are_rejected_before_launch(self, tmp_path: Path, flag: str) -> None:
        (tmp_path / ".crossby.yml").write_text("version: 1\nai:\n  default_tool: claude\n")
        with patch("crossby.utils.process.run_with_transcript") as run:
            result = runner.invoke(
                app,
                ["launch", str(tmp_path), "--tool", "claude", "--plan", flag],
            )
        assert result.exit_code == 1, result.output
        assert "cannot be combined" in result.output
        run.assert_not_called()

    @pytest.mark.parametrize("tool", ["claude", "cursor", "copilot", "opencode", "antigravity-cli"])
    def test_plan_and_yolo_are_both_displayed_and_launched(self, tmp_path: Path, tool: str) -> None:
        (tmp_path / ".crossby.yml").write_text(f"version: 1\nai:\n  default_tool: {tool}\n")
        with (
            patch("crossby.utils.versioning.detect_binary_version", return_value=(9999, 0, 0)),
            patch("crossby.utils.process.run_with_transcript", return_value=0) as run,
        ):
            result = runner.invoke(
                app, ["launch", str(tmp_path), "--tool", tool, "--plan", "--yolo"]
            )
        assert result.exit_code == 0, result.output
        assert "Plan mode" in result.output
        assert "YOLO mode" in result.output
        argv = run.call_args.args[0]
        assert "plan" in argv or "--plan" in argv

    def test_unsupported_plan_auto_is_not_silently_downgraded(self, tmp_path: Path) -> None:
        (tmp_path / ".crossby.yml").write_text("version: 1\nai:\n  default_tool: opencode\n")
        with patch("crossby.utils.process.run_with_transcript") as run:
            result = runner.invoke(
                app, ["launch", str(tmp_path), "--tool", "opencode", "--plan", "--auto"]
            )
        assert result.exit_code == 1
        assert "cannot be combined" in result.output
        run.assert_not_called()

    def test_opencode_summary_and_process_command_report_native_plan(self, tmp_path: Path) -> None:
        (tmp_path / ".crossby.yml").write_text("version: 1\nai:\n  default_tool: opencode\n")
        with (
            patch("crossby.utils.versioning.detect_binary_version", return_value=(1, 18, 29)),
            patch("crossby.utils.process.run_with_transcript", return_value=0) as run,
        ):
            result = runner.invoke(
                app,
                [
                    "launch",
                    str(tmp_path),
                    "--tool",
                    "opencode",
                    "--plan",
                    "--prompt",
                    "Plan this",
                ],
            )
        assert result.exit_code == 0, result.output
        assert "Plan mode" in result.output
        assert "on" in result.output
        cmd = run.call_args.args[0]
        assert cmd[:5] == ["opencode", "--prompt", "Plan this", "--agent", "plan"]

    def test_antigravity_workspace_output_request_fails_before_launch(self, tmp_path: Path) -> None:
        (tmp_path / ".crossby.yml").write_text("version: 1\nai:\n  default_tool: antigravity-cli\n")
        with patch("crossby.utils.process.run_with_transcript") as run:
            result = runner.invoke(
                app,
                [
                    "launch",
                    str(tmp_path),
                    "--tool",
                    "antigravity-cli",
                    "--plan",
                    "--plan-output-dir",
                    "plans",
                ],
            )
        assert result.exit_code == 1, result.output
        assert "structured_output" in result.output
        run.assert_not_called()


class TestAcceptEditsAutoFlags:
    """`--accept-edits` / `--auto` resolve and forward to the adapter."""

    @staticmethod
    def _passthrough(tool: Any, model: Any, **kw: Any) -> tuple[Any, ...]:
        """Behave like confirm_ai_selection's non-TTY fast path (identity)."""
        return (
            tool,
            model,
            kw.get("resolved_effort"),
            kw.get("resolved_accept_edits", False),
            kw.get("resolved_auto", False),
            kw.get("resolved_yolo", False),
        )

    def _run(self, tmp_path: Path, *flags: str) -> tuple[MagicMock, Any]:
        (tmp_path / ".crossby.yml").write_text("version: 1\nai:\n  default_tool: claude\n")
        adapter = _mock_adapter()
        adapter.capabilities.return_value = MagicMock(
            display_name="Claude Code",
            supports_initial_message=True,
            supports_trusted_dirs=False,
            supports_plan_mode=True,
        )
        with (
            patch("crossby.ai_tools.base.AbstractAITool.get", return_value=adapter),
            patch(
                "crossby.services.ai_resolution.confirm_ai_selection",
                side_effect=self._passthrough,
            ),
        ):
            result = runner.invoke(app, ["launch", str(tmp_path), "--tool", "claude", *flags])
        return adapter, result

    def test_accept_edits_forwards_true(self, tmp_path: Path) -> None:
        adapter, result = self._run(tmp_path, "--accept-edits")
        assert result.exit_code == 0, result.output
        _, kwargs = adapter.launch.call_args
        assert kwargs.get("accept_edits") is True
        assert kwargs.get("auto") is False

    def test_auto_forwards_true(self, tmp_path: Path) -> None:
        adapter, result = self._run(tmp_path, "--auto")
        assert result.exit_code == 0, result.output
        _, kwargs = adapter.launch.call_args
        assert kwargs.get("auto") is True
        assert kwargs.get("accept_edits") is False

    def test_neither_flag_forwards_false(self, tmp_path: Path) -> None:
        adapter, result = self._run(tmp_path)
        assert result.exit_code == 0, result.output
        _, kwargs = adapter.launch.call_args
        assert kwargs.get("accept_edits") is False
        assert kwargs.get("auto") is False

    def test_superseded_tier_shown_as_superseded_not_on(self, tmp_path: Path) -> None:
        # --yolo wins the ladder; the also-requested accept-edits is superseded
        # at launch and must not be summarized as "on".
        adapter, result = self._run(tmp_path, "--yolo", "--accept-edits")
        assert result.exit_code == 0, result.output
        assert "YOLO mode" in result.output
        assert "Accept-edits mode" in result.output
        assert "superseded" in result.output
        assert result.output.count("superseded") == 1
        # Both flags still forwarded to the builder, which resolves precedence.
        _, kwargs = adapter.launch.call_args
        assert kwargs.get("yolo") is True
        assert kwargs.get("accept_edits") is True

    def _run_unsupported(self, tmp_path: Path, *flags: str) -> tuple[MagicMock, Any]:
        """Launch a tool that supports neither accept-edits nor auto (e.g. a GUI)."""
        (tmp_path / ".crossby.yml").write_text("version: 1\nai:\n  default_tool: vscode\n")
        adapter = _mock_adapter()
        adapter.capabilities.return_value = MagicMock(
            display_name="VS Code",
            supports_initial_message=False,
            supports_trusted_dirs=False,
            supports_plan_mode=False,
            supports_accept_edits=False,
            supports_auto=False,
        )
        with (
            patch("crossby.ai_tools.base.AbstractAITool.get", return_value=adapter),
            patch(
                "crossby.services.ai_resolution.confirm_ai_selection",
                side_effect=self._passthrough,
            ),
        ):
            result = runner.invoke(app, ["launch", str(tmp_path), "--tool", "vscode", *flags])
        return adapter, result

    def test_accept_edits_unsupported_warns_and_not_shown_on(self, tmp_path: Path) -> None:
        # GUI adapters never reach build_launch_command(); the CLI must surface
        # the downgrade and never claim the mode is "on".
        adapter, result = self._run_unsupported(tmp_path, "--accept-edits")
        assert result.exit_code == 0, result.output
        assert "does not support --accept-edits" in result.output
        assert "Accept-edits mode" not in result.output
        _, kwargs = adapter.launch.call_args
        assert kwargs.get("accept_edits") is False

    def test_auto_unsupported_downgrades_to_default_prompting(self, tmp_path: Path) -> None:
        adapter, result = self._run_unsupported(tmp_path, "--auto")
        assert result.exit_code == 0, result.output
        assert "does not support --auto" in result.output
        assert "Auto mode" not in result.output
        _, kwargs = adapter.launch.call_args
        assert kwargs.get("auto") is False
        assert kwargs.get("accept_edits") is False

    def test_accept_edits_from_config(self, tmp_path: Path) -> None:
        (tmp_path / ".crossby.yml").write_text(
            "version: 1\nai:\n  default_tool: claude\n  accept_edits: true\n"
        )
        adapter = _mock_adapter()
        adapter.capabilities.return_value = MagicMock(
            display_name="Claude Code",
            supports_initial_message=True,
            supports_trusted_dirs=False,
            supports_plan_mode=True,
        )
        with (
            patch("crossby.ai_tools.base.AbstractAITool.get", return_value=adapter),
            patch(
                "crossby.services.ai_resolution.confirm_ai_selection",
                side_effect=self._passthrough,
            ),
        ):
            result = runner.invoke(app, ["launch", str(tmp_path), "--tool", "claude"])
        assert result.exit_code == 0, result.output
        _, kwargs = adapter.launch.call_args
        assert kwargs.get("accept_edits") is True

    def test_profile_persists_accept_edits_and_auto(self, tmp_path: Path) -> None:
        config = {
            "version": 1,
            "profiles": {"guarded": {"tool": "claude", "accept_edits": True, "auto": True}},
        }
        (tmp_path / ".crossby.yml").write_text(yaml.dump(config))
        adapter = _mock_adapter()
        adapter.capabilities.return_value = MagicMock(
            display_name="Claude Code",
            supports_initial_message=True,
            supports_trusted_dirs=False,
            supports_plan_mode=True,
        )
        with (
            patch("crossby.ai_tools.base.AbstractAITool.get", return_value=adapter),
            patch(
                "crossby.services.ai_resolution.confirm_ai_selection",
                side_effect=self._passthrough,
            ),
        ):
            result = runner.invoke(app, ["launch", str(tmp_path), "--profile", "guarded"])
        assert result.exit_code == 0, result.output
        _, kwargs = adapter.launch.call_args
        assert kwargs.get("accept_edits") is True
        assert kwargs.get("auto") is True


class TestComplexityEffort:
    """`--complexity <tier>` honours the configured per-tier effort end-to-end.

    Guards #88 §4 — both breaks at once: the loader must parse ``*_effort`` keys
    AND ``cli/launch.py`` must forward ``complexity`` to ``resolve_effort``.
    Exercises the loader path (a real ``.crossby.yml``), not a hand-built mapping.
    """

    @staticmethod
    def _passthrough(tool: Any, model: Any, **kw: Any) -> tuple[Any, ...]:
        return (
            tool,
            model,
            kw.get("resolved_effort"),
            kw.get("resolved_accept_edits", False),
            kw.get("resolved_auto", False),
            kw.get("resolved_yolo", False),
        )

    def _run(self, tmp_path: Path, config_yaml: str, *flags: str) -> Any:
        (tmp_path / ".crossby.yml").write_text(config_yaml)
        adapter = _mock_adapter()
        adapter.capabilities.return_value = MagicMock(
            display_name="Claude Code",
            supports_initial_message=True,
            supports_trusted_dirs=False,
            supports_plan_mode=True,
            supports_effort=True,
        )
        with (
            patch("crossby.ai_tools.base.AbstractAITool.get", return_value=adapter),
            patch(
                "crossby.services.ai_resolution.confirm_ai_selection",
                side_effect=self._passthrough,
            ),
        ):
            return runner.invoke(app, ["launch", str(tmp_path), "--tool", "claude", *flags])

    _CONFIG = "version: 1\nmodels:\n  claude:\n    complex_effort: high\n"

    def test_per_tier_effort_applied_with_complexity(self, tmp_path: Path) -> None:
        result = self._run(tmp_path, self._CONFIG, "--complexity", "complex")
        assert result.exit_code == 0, result.output
        assert "Effort" in result.output
        assert "high" in result.output

    def test_no_effort_without_complexity(self, tmp_path: Path) -> None:
        # Step 4 is gated on complexity — omitting it leaves effort unresolved.
        result = self._run(tmp_path, self._CONFIG)
        assert result.exit_code == 0, result.output
        assert "Effort" not in result.output


class TestLaunchedModelSummary:
    """The post-confirmation summary shows the model the tool actually receives.

    Cursor and Antigravity CLI bake effort into the model ID, so the adapter may
    swap in a sibling ID at launch; the summary must show that ID rather than
    the one the user typed. Real adapters are used; only the process launch is
    stubbed.
    """

    @staticmethod
    def _passthrough(tool: Any, model: Any, **kw: Any) -> tuple[Any, ...]:
        return (
            tool,
            model,
            kw.get("resolved_effort"),
            kw.get("resolved_accept_edits", False),
            kw.get("resolved_auto", False),
            kw.get("resolved_yolo", False),
        )

    def _summary(self, tmp_path: Path, tool: str, *flags: str) -> str:
        adapter = AbstractAITool.get(tool)
        with (
            patch.object(type(adapter), "launch", return_value=0),
            patch(
                "crossby.services.ai_resolution.confirm_ai_selection",
                side_effect=self._passthrough,
            ),
        ):
            result = runner.invoke(app, ["launch", str(tmp_path), "--tool", tool, *flags])
        assert result.exit_code == 0, result.output
        # Rich wraps long lines at the test console width; compare word-joined.
        return " ".join(result.output.split())

    def test_cursor_effort_shows_the_swapped_model(self, tmp_path: Path) -> None:
        summary = self._summary(
            tmp_path, "cursor", "--model", "claude-opus-5-5-medium", "--effort", "high"
        )
        assert "claude-opus-5-5-high (from claude-opus-5-5-medium at high effort)" in summary

    def test_antigravity_default_effort_is_shown(self, tmp_path: Path) -> None:
        summary = self._summary(tmp_path, "antigravity-cli", "--model", "gemini-3.8-flash")
        assert "gemini-3.8-flash-medium (from gemini-3.8-flash at its default effort)" in summary

    def test_unchanged_model_is_shown_as_given(self, tmp_path: Path) -> None:
        summary = self._summary(
            tmp_path, "cursor", "--model", "claude-opus-5-5-high", "--effort", "high"
        )
        assert "Model claude-opus-5-5-high" in summary
        assert "(from" not in summary

    def test_bracket_overrides_are_not_swallowed_as_markup(self, tmp_path: Path) -> None:
        # Rich would otherwise read "[effort=high]" as a style tag and drop it.
        summary = self._summary(
            tmp_path, "cursor", "--model", "claude-opus-4-8[effort=high]", "--effort", "high"
        )
        assert "Model claude-opus-4-8[effort=high]" in summary
