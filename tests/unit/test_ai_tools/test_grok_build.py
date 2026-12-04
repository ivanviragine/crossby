import signal
from pathlib import Path
from unittest.mock import MagicMock, Mock, call

import pytest

from crossby.ai_tools import AbstractAITool, HeadlessSessionRequest, PlanSessionRequest
from crossby.ai_tools.cursor import CursorAdapter
from crossby.ai_tools.grok_build import GrokBuildAdapter, grok_build_binary
from crossby.ai_tools.plan_mode import (
    PlanArtifactAmbiguousError,
    PlanArtifactMissingError,
    PlanSessionUnsupportedError,
    PlanTransportError,
)
from crossby.models.ai import EffortLevel, HeadlessInteractionMode, PlanSessionTransport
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
    grok_home = tmp_path / ".grok"
    backend = grok_home / "bin" / "agent-host"
    backend.parent.mkdir(parents=True)
    backend.touch()
    monkeypatch.setenv("GROK_HOME", str(grok_home))
    binary = tmp_path / "agent"
    binary.symlink_to(backend)
    monkeypatch.setattr("shutil.which", lambda name: str(binary) if name == "agent" else None)
    monkeypatch.setattr("crossby.ai_tools.grok_build._installed_version", lambda *_: version)
    assert grok_build_binary() == expected


def test_detection_does_not_run_an_unrelated_agent_executable(tmp_path, monkeypatch):
    binary = tmp_path / "agent"
    binary.touch()
    probe = Mock()
    monkeypatch.setattr("shutil.which", lambda name: str(binary) if name == "agent" else None)
    monkeypatch.setattr("crossby.ai_tools.grok_build._installed_version", probe)
    assert grok_build_binary() is None
    probe.assert_not_called()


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
    rpc.process.forced_close = True

    assert adapter._close_acp_session(rpc, "session-id", 8) is None
    rpc.request.assert_called_once_with(8, "session/close", {"sessionId": "session-id"})
    rpc.close_cleanly.assert_called_once_with()


def test_legacy_bracket_effort_uses_grok_setting_name():
    adapter = GrokBuildAdapter("agent")
    assert adapter.resolve_effort_model("grok-4.7[effort=medium]", None) == (
        "grok-4.7[reasoning_effort=medium]"
    )


def test_brokered_native_model_ids_do_not_use_cursor_variant_suffixes(tmp_path):
    request = HeadlessSessionRequest(
        prompt="Hello",
        working_dir=tmp_path,
        model="grok-4-1-fast",
        interaction_mode=HeadlessInteractionMode.BROKERED,
    )
    assert GrokBuildAdapter("agent")._brokered_model_settings(request) == (
        "grok-4-1-fast",
        None,
        (),
    )


@pytest.mark.parametrize(
    ("scenario", "error"),
    [
        ("collected", None),
        ("collected-bridge-killed", None),
        ("unexpected-bridge-exit", PlanTransportError),
        ("continued", PlanTransportError),
        ("no-artifact", PlanArtifactMissingError),
        ("duplicate", PlanArtifactAmbiguousError),
        ("wrong-session", PlanTransportError),
    ],
)
def test_collected_plan_requires_a_bound_artifact_and_cancellation(
    tmp_path, monkeypatch, scenario, error
):
    rpc = MagicMock()
    rpc.__enter__.return_value = rpc
    forced_close = scenario == "collected-bridge-killed"
    rpc.forced_close = forced_close
    rpc.close.return_value = (
        -getattr(signal, "SIGKILL", 9)
        if forced_close or scenario == "unexpected-bridge-exit"
        else 0
    )
    monkeypatch.setattr("crossby.ai_tools.grok_build.JsonRpcProcess", lambda *a, **kw: rpc)
    session_id = "planning-session"
    review = {
        "id": "plan-review",
        "method": "_x.ai/exit_plan_mode",
        "params": {"sessionId": session_id, "toolCallId": "plan-tool", "planContent": "# Plan"},
    }
    permission = {
        "id": "after-plan",
        "method": "session/request_permission",
        "params": {
            "sessionId": session_id,
            "toolCall": {"toolCallId": "edit", "title": "Edit file", "kind": "edit"},
            "options": [
                {"optionId": "allow", "name": "Allow", "kind": "allow_once"},
                {"optionId": "deny", "name": "Deny", "kind": "reject_once"},
            ],
        },
    }
    events = [] if scenario == "no-artifact" else [review, permission]
    if scenario == "duplicate":
        events.append({**review, "id": "second-plan"})
    rpc.read.side_effect = [
        {"id": 1, "result": {"authMethods": [{"id": "browser"}, {"id": "cached_token"}]}},
        {"id": 2, "result": {}},
        {"id": 3, "result": {"sessionId": session_id}},
        {"id": 5, "result": {}},
        *events,
        {
            "id": 6,
            "result": {
                "stopReason": "end_turn"
                if scenario in {"continued", "no-artifact"}
                else "cancelled",
                "_meta": {
                    "sessionId": "another-session" if scenario == "wrong-session" else session_id,
                    "usage": {"totalTokens": 10},
                },
            },
        },
    ]
    request = PlanSessionRequest(prompt="Create a plan", working_dir=tmp_path)
    adapter = GrokBuildAdapter("agent")
    if error is None:
        result = adapter._run_plan_session(request, "2.0.9", None)
        assert result.plan == "# Plan"
        assert result.artifact_id == "plan-tool"
        assert result.exit_code == 0
        assert result.usage is not None and result.usage.total_tokens == 10
    else:
        with pytest.raises(error):
            adapter._run_plan_session(request, "2.0.9", None)
    rpc.request.assert_any_call(
        2, "authenticate", {"methodId": "cached_token", "_meta": {"headless": True}}
    )
    if events:
        responses = [entry for entry in rpc.mock_calls if entry[0] in {"notify", "respond"}]
        assert responses == [
            call.notify("session/cancel", {"sessionId": session_id}),
            call.respond("plan-review", {"outcome": "cancelled"}),
            call.respond("after-plan", {"outcome": {"outcome": "selected", "optionId": "deny"}}),
        ]
