"""Native plan and accounting must come from one successful, read-only print run."""

from __future__ import annotations

import json
import subprocess
from copy import deepcopy
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest

from crossby.ai_tools import (
    AbstractAITool,
    PlanArtifactAmbiguousError,
    PlanArtifactMalformedError,
    PlanArtifactMissingError,
    PlanBindingMismatchError,
    PlanInteractionRequiredError,
    PlanSessionRequest,
    PlanSessionUnsupportedError,
    PlanTransportError,
)
from crossby.ai_tools.plan_process import CapturedProcess
from crossby.models.ai import (
    EffortLevel,
    PlanInteractionSupport,
    PlanSessionTransport,
)
from crossby.utils.versioning import BinaryVersion

VERSION = "2026.11.22-e9042b2"


@pytest.fixture(autouse=True)
def version(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "crossby.utils.versioning.detect_binary_version_info",
        lambda *_args, **_kwargs: BinaryVersion(text=VERSION, normalized=(2026, 11, 22)),
    )


def request(tmp_path: Path, **changes: Any) -> PlanSessionRequest:
    return PlanSessionRequest(
        **{
            "prompt": "Create a native plan without implementing.",
            "working_dir": tmp_path,
            "model": "composer-2.5",
            "transport": PlanSessionTransport.HEADLESS_CLI,
            **changes,
        }
    )


def frames(tmp_path: Path) -> list[dict[str, Any]]:
    fixture = Path(__file__).parents[2] / "fixtures/plan_sessions/cursor_print_plan_success.jsonl"
    data = [json.loads(line) for line in fixture.read_text().splitlines()]
    data[0]["cwd"] = str(tmp_path)
    return data


def capture(monkeypatch: pytest.MonkeyPatch, data: list[dict[str, Any]]) -> Mock:
    run = Mock(return_value=CapturedProcess(0, "\n".join(map(json.dumps, data)), ""))
    monkeypatch.setattr("crossby.ai_tools.plan_process.run_captured", run)
    return run


def test_native_plan_usage_and_closed_tool_set(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = frames(tmp_path)
    # Per-model usage is a snapshot; only the terminal envelope accounts for the run.
    data.insert(1, {"type": "usage", "session_id": "fresh", "usage": {"inputTokens": 999}})
    run = capture(monkeypatch, data)
    cursor = str(tmp_path / "legacy" / "cursor-agent")
    monkeypatch.setattr("crossby.ai_tools.cursor_family.find_binary", lambda _tool: cursor)
    result = AbstractAITool.get("cursor").run_plan_session(request(tmp_path))
    assert result.plan == "# Native plan"
    assert result.artifact_id == "native-plan"
    assert result.session_id == "fresh"
    assert result.usage is not None
    assert result.usage.session_id == "fresh"
    assert result.usage.input_tokens == 9072
    assert result.usage.output_tokens == 567
    assert result.usage.cached_tokens == 15104
    assert result.usage.total_tokens is None
    command = run.call_args.args[0]
    assert command[0] == cursor
    assert command[command.index("--mode") + 1] == "plan"
    assert command[command.index("--model") + 1] == "composer-2.5"
    allowed = set(command[command.index("--allowed-tools") + 1].split(","))
    assert "create_plan_tool_call" in allowed
    assert not allowed.intersection(
        {
            "shell_tool_call",
            "edit_tool_call",
            "mcp_tool_call",
            "task_tool_call",
            "switch_mode_tool_call",
        }
    )
    assert "--force" not in command and "--yolo" not in command
    assert request(tmp_path).prompt not in command
    assert run.call_args.kwargs["input_text"] == request(tmp_path).prompt


def test_preflight_describes_selected_transport(tmp_path: Path) -> None:
    adapter = AbstractAITool.get("cursor")
    assert adapter.capabilities().plan_mode.transport is PlanSessionTransport.ACP
    assert (
        PlanSessionTransport.HEADLESS_CLI in adapter.capabilities().plan_mode.additional_transports
    )
    selected = adapter.preflight_plan_session(request(tmp_path)).capability
    assert selected.transport is PlanSessionTransport.HEADLESS_CLI
    assert selected.interaction is PlanInteractionSupport.NONE
    assert selected.collector_verified_version == VERSION


def test_headless_version_floor_is_checked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "crossby.utils.versioning.detect_binary_version_info",
        lambda *_args, **_kwargs: BinaryVersion(
            text="2026.11.05-86047df", normalized=(2026, 11, 5)
        ),
    )
    run = capture(monkeypatch, frames(tmp_path))
    with pytest.raises(PlanSessionUnsupportedError, match=VERSION):
        AbstractAITool.get("cursor").run_plan_session(request(tmp_path))
    run.assert_not_called()


@pytest.mark.parametrize("tool", ["claude", "codex", "opencode"])
def test_unsupported_transport_is_rejected(tmp_path: Path, tool: str) -> None:
    with pytest.raises(PlanSessionUnsupportedError, match="transport"):
        AbstractAITool.get(tool).preflight_plan_session(request(tmp_path))


def test_headless_rejects_callbacks_before_launch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = capture(monkeypatch, frames(tmp_path))
    with pytest.raises(PlanSessionUnsupportedError, match="callback"):
        AbstractAITool.get("cursor").run_plan_session(request(tmp_path), Mock())
    run.assert_not_called()


def test_explicit_effort_cannot_silently_fall_back(tmp_path: Path) -> None:
    with pytest.raises(PlanSessionUnsupportedError, match="cannot preserve effort"):
        AbstractAITool.get("cursor").preflight_plan_session(
            request(tmp_path, effort=EffortLevel.HIGH)
        )


@pytest.mark.parametrize("usage", [None, {}, {"inputTokens": 0}, {"cacheReadTokens": 0}])
def test_absent_accounting_and_reported_zeros(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, usage: Any
) -> None:
    data = frames(tmp_path)
    data[-1]["usage"] = usage
    capture(monkeypatch, data)
    result = AbstractAITool.get("cursor").run_plan_session(request(tmp_path))
    if not usage:
        assert result.usage is None
    else:
        assert result.usage is not None
        assert result.usage.input_tokens == usage.get("inputTokens")
        assert result.usage.cached_tokens == usage.get("cacheReadTokens")


@pytest.mark.parametrize(
    "change,error",
    [
        ("foreign_session", PlanBindingMismatchError),
        ("missing_session", PlanBindingMismatchError),
        ("wrong_cwd", PlanBindingMismatchError),
        ("missing_init", PlanBindingMismatchError),
        ("duplicate_init", PlanBindingMismatchError),
        ("missing_terminal", PlanTransportError),
        ("failed_terminal", PlanTransportError),
        ("after_terminal", PlanArtifactMalformedError),
        ("missing_plan", PlanArtifactMissingError),
        ("multiple_plans", PlanArtifactAmbiguousError),
        ("blank_plan", PlanArtifactMalformedError),
        ("failed_plan", PlanArtifactMalformedError),
        ("wrong_call_id", PlanArtifactMalformedError),
        ("edit_tool", PlanTransportError),
        ("question", PlanInteractionRequiredError),
    ],
)
def test_incomplete_or_unbound_stream_is_not_a_collected_plan(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
    error: type[Exception],
) -> None:
    data = frames(tmp_path)
    if change == "foreign_session":
        data[1]["session_id"] = "foreign"
    elif change == "missing_session":
        del data[1]["session_id"]
    elif change == "wrong_cwd":
        data[0]["cwd"] = "/other"
    elif change == "missing_init":
        del data[0]
    elif change == "duplicate_init":
        data.insert(1, deepcopy(data[0]))
    elif change == "missing_terminal":
        data.pop()
    elif change == "failed_terminal":
        data[-1]["is_error"] = True
    elif change == "after_terminal":
        data.append(deepcopy(data[-1]))
    elif change == "missing_plan":
        data.pop(1)
    elif change == "multiple_plans":
        data.insert(1, deepcopy(data[1]))
    elif change == "blank_plan":
        data[1]["tool_call"]["createPlanToolCall"]["args"]["plan"] = " "
    elif change == "failed_plan":
        data[1]["tool_call"]["createPlanToolCall"]["result"] = {"error": {}}
    elif change == "wrong_call_id":
        data[1]["call_id"] = "other"
    elif change == "edit_tool":
        data[1]["tool_call"] = {"editToolCall": {}}
    elif change == "question":
        data.insert(
            1,
            {
                "type": "interaction_query",
                "query_type": "askQuestionInteractionQuery",
                "session_id": "fresh",
            },
        )
    capture(monkeypatch, data)
    with pytest.raises(error):
        AbstractAITool.get("cursor").run_plan_session(request(tmp_path))


def test_timeout_omits_prompt_from_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    run = capture(monkeypatch, frames(tmp_path))
    run.side_effect = subprocess.TimeoutExpired(["agent", "private prompt"], 1)
    with pytest.raises(PlanTransportError) as exc:
        AbstractAITool.get("cursor").run_plan_session(request(tmp_path))
    assert "private prompt" not in str(exc.value)
