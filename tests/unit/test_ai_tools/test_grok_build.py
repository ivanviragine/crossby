import signal
from pathlib import Path
from unittest.mock import Mock

import pytest

from crossby.ai_tools import AbstractAITool, HeadlessSessionRequest, PlanSessionRequest
from crossby.ai_tools.cursor import CursorAdapter
from crossby.ai_tools.grok_build import GrokBuildAdapter, grok_build_binary
from crossby.ai_tools.plan_mode import PlanSessionUnsupportedError
from crossby.models.ai import EffortLevel, PlanSessionTransport
from crossby.utils.versioning import BinaryVersion


@pytest.mark.parametrize(
    ("version", "expected"),
    [
        (BinaryVersion((2, 0, 9), "grok 2.0.9 (build, public 1.0.100) [unified]"), "agent"),
        (BinaryVersion((2026, 11, 22), "2026.11.22-build"), None),
        (BinaryVersion((1, 0, 100), "grok 1.0.100"), None),
    ],
)
def test_detects_unified_agent(tmp_path, monkeypatch, version, expected):
    binary = tmp_path / "agent"
    binary.touch()
    monkeypatch.setattr("shutil.which", lambda name: str(binary) if name == "agent" else None)
    monkeypatch.setattr("crossby.ai_tools.grok_build._installed_version", lambda *_: version)
    assert grok_build_binary() == expected


def test_registry_keeps_cursor_id_and_selects_installed_backend(monkeypatch):
    assert type(AbstractAITool.get("cursor")) is CursorAdapter
    monkeypatch.setattr("crossby.ai_tools.grok_build.grok_build_binary", lambda: "grok")
    adapter = AbstractAITool.get("cursor")
    assert isinstance(adapter, GrokBuildAdapter)
    assert adapter.capabilities().binary == "grok"
    assert adapter.capabilities().headless.verified_version == "2.0.9"


def test_unified_read_only_uses_tool_filter_instead_of_cursor_permission_rules(tmp_path):
    adapter = GrokBuildAdapter("agent")
    request = HeadlessSessionRequest(
        prompt="check source",
        working_dir=tmp_path,
        read_only=True,
        model="grok-4.7[fast=false]",
        effort=EffortLevel.MEDIUM,
        resume_id="a-session",
    )
    command = adapter._headless_command(request)
    assert command[command.index("--tools") + 1] == "read_file,grep,glob"
    assert command[command.index("--deny") + 1] == "mcp__*"
    assert command[command.index("--model") + 1] == "grok-4.7[fast=false,reasoning_effort=medium]"
    assert "--allowed-tools" not in command
    assert "--reasoning-effort" not in command
    assert "--resume=a-session" in command
    assert request.prompt not in command


def test_launch_protects_positional_prompt_and_applies_native_options():
    adapter = GrokBuildAdapter("agent")
    command = adapter.build_launch_command(
        initial_message="update",
        model="grok-4.7",
        effort=EffortLevel.MEDIUM,
        plan_mode=True,
        _skip_plan_version_check=True,
    )
    assert command == [
        "agent",
        "--model",
        "grok-4.7[reasoning_effort=medium]",
        "--permission-mode",
        "plan",
        "--sandbox",
        "enabled",
        "--",
        "update",
    ]


def test_plan_preflight_rejects_the_legacy_print_transport(tmp_path: Path):
    with pytest.raises(PlanSessionUnsupportedError, match="headless_cli"):
        GrokBuildAdapter("agent").preflight_plan_session(
            PlanSessionRequest(
                prompt="plan the change",
                working_dir=tmp_path,
                transport=PlanSessionTransport.HEADLESS_CLI,
            )
        )


def test_brokered_close_uses_native_acknowledgment_before_bridge_cleanup():
    adapter = GrokBuildAdapter("agent")
    rpc = Mock()
    rpc.read.side_effect = [{"method": "session/update"}, {"id": 8, "result": {}}]
    rpc.close_cleanly.return_value = -getattr(signal, "SIGKILL", 9)

    assert adapter._close_acp_session(rpc, "session-id", 8) is None
    rpc.request.assert_called_once_with(8, "session/close", {"sessionId": "session-id"})
    rpc.close_cleanly.assert_called_once_with()


def test_legacy_bracket_effort_uses_grok_setting_name():
    adapter = GrokBuildAdapter("agent")
    assert adapter.resolve_effort_model("grok-4.7[effort=medium]", None) == (
        "grok-4.7[reasoning_effort=medium]"
    )
