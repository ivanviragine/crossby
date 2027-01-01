"""The helpers that multi-turn callers build on are public API.

Programs that run their own discussion protocol use ``crossby.ai_tools``
sessions and public helpers from ``crossby.api``.
"""

from __future__ import annotations

import re
import threading
from pathlib import Path

import pytest

import crossby.ai_tools as ai_tools
import crossby.api as api
from crossby.models.ai import (
    AIToolID,
    HeadlessEvent,
    HeadlessEventKind,
    HeadlessFailureReason,
    HeadlessSessionRequest,
    HeadlessSessionResult,
    HeadlessTerminalStatus,
)
from crossby.models.ai import TokenUsage as ModelTokenUsage
from crossby.services import ask as ask_service

HELPERS = ("describe_session_status", "failure_hint", "read_grants", "run_cancellable")


@pytest.mark.parametrize("name", [*HELPERS, "Workspace"])
def test_the_helper_is_exported_from_crossby_api(name: str) -> None:
    assert name in api.__all__
    assert hasattr(api, name)


@pytest.mark.parametrize("tool", list(AIToolID))
def test_tool_display_name_uses_the_registered_adapter(tool: AIToolID) -> None:
    assert "tool_display_name" in api.__all__
    assert (
        api.tool_display_name(tool) == ai_tools.AbstractAITool.get(tool).capabilities().display_name
    )


def test_apps_can_serve_the_icons() -> None:
    """The names a page imports from this file are part of the contract, like its functions."""
    assert "icons_script" in api.__all__
    script = api.icons_script().decode()
    exported = re.findall(r"^export (?:function|const) (\w+)", script, re.MULTILINE)
    assert exported == ["toolIcon", "participantIcons", "participantIcon"]
    names = set(re.findall(r'^  "?([\w-]+)"?: "[Mm]', script, re.MULTILINE))
    # Renaming one would leave an app without a picture.
    assert names == {
        *("analyst", "architect", "buyer", "correctness", "cto", "delivery", "designer"),
        *("editor", "expert", "lead", "operations", "product", "reviewer", "security"),
        *("skeptic", "support", "synthesizer", "tester"),
        *("concurrency", "config-rollout", "data-contracts", "error-handling", "interfaces"),
        "performance",
    }


def test_token_usage_is_exported_from_ai_tools() -> None:
    assert "TokenUsage" in ai_tools.__all__
    assert ai_tools.TokenUsage is ModelTokenUsage


def _result(**updates: object) -> HeadlessSessionResult:
    """A valid result: a terminal one carries exactly one terminal event."""
    status = updates.pop("status", HeadlessTerminalStatus.SUCCEEDED)
    assert isinstance(status, HeadlessTerminalStatus)
    values: dict[str, object] = {
        "tool": AIToolID.CODEX,
        "version": "0.166.0",
        "status": status,
        "events": (
            HeadlessEvent(sequence=1, kind=HeadlessEventKind.TERMINAL, terminal_status=status),
        ),
        "duration_seconds": 0.0,
    }
    if status is HeadlessTerminalStatus.SUCCEEDED:
        values["final_text"] = "an answer"
    values.update(updates)
    return HeadlessSessionResult(**values)  # type: ignore[arg-type]


def test_read_grants_needs_no_folders_for_no_request() -> None:
    assert api.read_grants(AIToolID.CODEX, []) == ()


def test_read_grants_refuses_a_path_that_is_not_a_folder(tmp_path: Path) -> None:
    with pytest.raises(api.AskRequestError, match="not an existing folder"):
        api.read_grants(AIToolID.CLAUDE, [tmp_path / "missing"])


def test_failure_hint_says_what_to_do_about_a_recognized_failure() -> None:
    hint = api.failure_hint(AIToolID.CODEX, HeadlessFailureReason.NOT_SIGNED_IN)
    assert hint == "Sign in with `codex login`."
    assert api.failure_hint(AIToolID.CODEX, None) is None


def test_describe_session_status_names_the_reason_and_the_native_status() -> None:
    failed = _result(
        status=HeadlessTerminalStatus.FAILED,
        failure_reason=HeadlessFailureReason.NOT_SIGNED_IN,
        native_status="api_error",
    )
    assert api.describe_session_status(failed) == "failed: not signed in (native: api_error)"
    assert api.describe_session_status(_result()) == "succeeded"


def test_run_cancellable_returns_the_result_and_hands_the_session_its_cancel_event(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    expected = _result()
    seen: dict[str, object] = {}

    class FakeAdapter:
        def run_headless_session(
            self,
            request: HeadlessSessionRequest,
            event_handler: object = None,
            cancel_event: object = None,
        ) -> HeadlessSessionResult:
            seen["request"] = request
            seen["cancel"] = cancel_event
            return expected

    monkeypatch.setattr(ask_service, "_adapter", lambda _tool: FakeAdapter())
    request = HeadlessSessionRequest(prompt="q", working_dir=tmp_path)
    cancel = threading.Event()

    assert api.run_cancellable(AIToolID.CODEX, request, cancel) is expected
    assert seen == {"request": request, "cancel": cancel}


def test_run_cancellable_raises_what_the_session_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class FailingAdapter:  # any HeadlessSessionError subclass propagates the same way
        def run_headless_session(self, *_args: object, **_kwargs: object) -> HeadlessSessionResult:
            raise ai_tools.HeadlessSessionError("the session failed")

    monkeypatch.setattr(ask_service, "_adapter", lambda _tool: FailingAdapter())
    request = HeadlessSessionRequest(prompt="q", working_dir=tmp_path)

    with pytest.raises(ai_tools.HeadlessSessionError, match="the session failed"):
        api.run_cancellable(AIToolID.CODEX, request)
