import signal
from pathlib import Path
from unittest.mock import MagicMock, Mock, call

import pytest

from crossby.ai_tools import AbstractAITool, HeadlessSessionRequest, PlanSessionRequest
from crossby.ai_tools.cursor import CursorAdapter
from crossby.ai_tools.cursor_family import find_binary
from crossby.ai_tools.grok_build import GrokBuildAdapter
from crossby.ai_tools.plan_mode import (
    PlanArtifactAmbiguousError,
    PlanArtifactMissingError,
    PlanSessionUnsupportedError,
    PlanTransportError,
)
from crossby.models.ai import AIToolID, EffortLevel, HeadlessInteractionMode, PlanSessionTransport
from crossby.utils.versioning import BinaryVersion


@pytest.mark.parametrize(
    ("version", "installed"),
    [
        (BinaryVersion((2, 0, 9), "grok 2.0.9 (build, public 1.0.100) [unified]"), True),
        (BinaryVersion((2026, 11, 22), "2026.11.22-build"), False),
        (BinaryVersion((1, 0, 100), "grok 1.0.100"), False),
    ],
)
def test_detects_unified_agent(tmp_path, monkeypatch, version, installed):
    grok_home = tmp_path / ".grok"
    backend = grok_home / "bin" / "agent-host"
    backend.parent.mkdir(parents=True)
    backend.touch(mode=0o755)
    monkeypatch.setenv("GROK_HOME", str(grok_home))
    binary = tmp_path / "agent"
    binary.symlink_to(backend)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr("crossby.ai_tools.cursor_family._installed_version", lambda *_: version)
    assert find_binary(AIToolID.GROK) == (str(binary) if installed else None)


def test_detection_does_not_run_an_unrelated_agent_executable(tmp_path, monkeypatch):
    binary = tmp_path / "agent"
    binary.touch(mode=0o755)
    probe = Mock()
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr("crossby.ai_tools.cursor_family._installed_version", probe)
    assert find_binary(AIToolID.GROK) is None
    assert find_binary(AIToolID.CURSOR) is None
    probe.assert_not_called()


@pytest.mark.parametrize("legacy_installed", [False, True])
def test_registry_distinguishes_products_with_shadowed_aliases(
    tmp_path, monkeypatch, legacy_installed
):
    import os

    first, second = tmp_path / "first", tmp_path / "second"
    first.mkdir()
    second.mkdir()
    grok = first / "grok"
    grok.touch(mode=0o755)
    (first / "agent").symlink_to(grok)
    (first / "cursor-agent").symlink_to(grok)
    legacy = second / "cursor-agent"
    if legacy_installed:
        legacy.touch(mode=0o755)
    monkeypatch.setenv("PATH", os.pathsep.join((str(first), str(second))))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr("crossby.ai_tools.cursor_family.find_binary", find_binary)

    def version(path, *_):
        if Path(path).parent == first:
            return BinaryVersion((2, 0, 9), "grok 2.0.9 [unified]")
        return BinaryVersion((2026, 11, 22), "2026.11.22-build")

    monkeypatch.setattr("crossby.ai_tools.cursor_family._installed_version", version)
    cursor_adapter = AbstractAITool.get("cursor")
    grok_adapter = AbstractAITool.get("grok")
    assert type(cursor_adapter) is CursorAdapter
    assert type(grok_adapter) is GrokBuildAdapter
    assert cursor_adapter.capabilities().binary == (str(legacy) if legacy_installed else "")
    assert grok_adapter.capabilities().binary == str(first / "agent")
    if legacy_installed:
        request = HeadlessSessionRequest(prompt="read source", working_dir=tmp_path, read_only=True)
        assert cursor_adapter._headless_command(request)[0] == str(legacy)
        assert cursor_adapter._acp_command(sandbox=True)[0] == str(legacy)
    assert grok_adapter.capabilities().headless.verified_version == "2.0.9"
    installed = AbstractAITool.detect_installed()
    assert AIToolID.GROK in installed
    assert (AIToolID.CURSOR in installed) == legacy_installed


def test_cursor_detection_finds_standalone_install_after_alias_migration(tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    grok = bin_dir / "grok"
    grok.touch(mode=0o755)
    (bin_dir / "cursor-agent").symlink_to(grok)
    versions = tmp_path / ".local/share/cursor-agent/versions"
    legacy = versions / "2026.12.02-abc" / "cursor-agent"
    legacy.parent.mkdir(parents=True)
    legacy.touch(mode=0o755)
    newer_alias = versions / "2026.12.03-def" / "cursor-agent"
    newer_alias.parent.mkdir()
    newer_alias.symlink_to(grok)
    monkeypatch.setenv("PATH", str(bin_dir))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)

    def version(path, *_):
        if Path(path).resolve() == grok:
            return BinaryVersion((2, 0, 13), "grok 2.0.13 [unified]")
        return BinaryVersion((2026, 12, 2), "2026.12.02-abc")

    monkeypatch.setattr("crossby.ai_tools.cursor_family._installed_version", version)
    assert find_binary(AIToolID.CURSOR) == str(legacy)
    assert Path(find_binary(AIToolID.GROK)).resolve() == grok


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


def test_native_grok_hook_has_fail_closed_contract(tmp_path):
    import json

    from crossby.hooks import HookDecision, emit_decision
    from crossby.models.config import HookEntry
    from crossby.sync.base import SyncData
    from crossby.sync.hooks import GrokHooksWriter

    hook = HookEntry(
        event="pre_tool_use", tools=["Bash"], command="check-worktree", fail_closed=True
    )
    result = GrokHooksWriter().sync(SyncData(hooks=[hook]), tmp_path)
    assert result.file_path == tmp_path / ".grok/hooks/crossby.json"
    native = json.loads(result.file_path.read_text())
    assert native["hooks"]["PreToolUse"] == [
        {
            "matcher": "Bash",
            "hooks": [{"type": "command", "command": "check-worktree", "failClosed": True}],
        }
    ]
    caps = GrokBuildAdapter("grok").capabilities()
    denied = emit_decision(
        HookDecision(action="deny", reason="outside worktree"), caps.hook_output_dialect
    )
    assert denied.exit_code == 2


def test_acp_command_supports_explicit_sandbox_profile():
    adapter = GrokBuildAdapter("grok")
    assert adapter._acp_command(sandbox=True) == [
        "grok",
        "--no-auto-update",
        "--sandbox=enabled",
        "acp",
    ]
    assert adapter._acp_command(sandbox=False) == [
        "grok",
        "--no-auto-update",
        "--sandbox=disabled",
        "acp",
    ]
    assert adapter._acp_command(sandbox=True, sandbox_profile="off") == [
        "grok",
        "--no-auto-update",
        "--sandbox=off",
        "acp",
    ]


def test_read_session_passes_sandbox_profile_command_builder(tmp_path, monkeypatch):
    from crossby.handoff.models import ConversationTranscript, SessionRef

    adapter = GrokBuildAdapter("grok")
    ref = SessionRef(
        tool_id=AIToolID.GROK,
        session_id="5497110e-590f-4b29-a7ae-2b86f04dbc1d",
        path=tmp_path / "session.sqlite",
        cwd=tmp_path,
        started_at="2026-12-04T00:00:00Z",
    )
    captured = {}

    def fake_read_session(received_ref, command_builder, auth_fn):
        captured["ref"] = received_ref
        captured["default_cmd"] = command_builder(None)
        captured["off_cmd"] = command_builder("off")
        captured["auth_fn"] = auth_fn
        return ConversationTranscript(session_ref=received_ref, turns=[])

    monkeypatch.setattr("crossby.handoff.readers.grok_build.read_session", fake_read_session)
    transcript = adapter.read_session(ref)
    assert transcript.session_ref == ref
    assert captured["ref"] == ref
    assert captured["default_cmd"] == ["grok", "--no-auto-update", "--sandbox=enabled", "acp"]
    assert captured["off_cmd"] == ["grok", "--no-auto-update", "--sandbox=off", "acp"]
    assert captured["auth_fn"] == adapter._acp_authentication_params
