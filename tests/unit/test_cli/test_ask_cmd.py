"""CLI tests for ``crossby ask`` using a scripted native-session runner."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from crossby.ai_tools.base import AbstractAITool
from crossby.ai_tools.headless import HeadlessRequirementError
from crossby.cli.main import app
from crossby.models.ai import (
    AIToolID,
    HeadlessEvent,
    HeadlessEventKind,
    HeadlessSessionRequest,
    HeadlessSessionResult,
    HeadlessTerminalStatus,
    Restriction,
    RestrictionChannel,
)
from crossby.services import ask as ask_service
from crossby.services.depth import DEPTH_ENV

runner = CliRunner()


@pytest.fixture(autouse=True)
def _no_inherited_depth(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(DEPTH_ENV, raising=False)


def _invoke(tmp_path: Path, *args: str, input: str | None = None) -> Any:
    return runner.invoke(app, [*args, "--path", str(tmp_path)], input=input)


HOOK_WARNING = (
    "Cursor will run this folder's own hooks (.cursor/hooks.json) during this "
    "read-only session, and a hook can change files."
)


class FakeRunner:
    def __init__(self, replies: list[str | HeadlessTerminalStatus | BaseException]) -> None:
        self.replies = list(replies)
        self.calls: list[tuple[AIToolID, HeadlessSessionRequest]] = []
        self.depths: list[str | None] = []

    def preflight(self, *_args: Any) -> Any:  # pragma: no cover - not used by ask
        raise AssertionError("ask does not preflight separately")

    def run(
        self,
        tool: AIToolID,
        request: HeadlessSessionRequest,
        cancel_event: threading.Event | None,
    ) -> HeadlessSessionResult:
        self.calls.append((tool, request))
        self.depths.append(request.environment.get(DEPTH_ENV))
        reply = self.replies.pop(0)
        if isinstance(reply, BaseException):
            raise reply
        if isinstance(reply, HeadlessTerminalStatus):
            status, text = reply, None
        else:
            status, text = HeadlessTerminalStatus.SUCCEEDED, reply
        return HeadlessSessionResult(
            tool=tool,
            version="1.0.0",
            status=status,
            events=(
                HeadlessEvent(sequence=1, kind=HeadlessEventKind.TERMINAL, terminal_status=status),
            ),
            duration_seconds=1.0,
            final_text=text,
            session_id="session-1" if text is not None else None,
        )

    def restrictions(
        self, tool: AIToolID, request: HeadlessSessionRequest, version: str | None
    ) -> tuple[Restriction, ...]:
        return AbstractAITool.get(tool).headless_restrictions(request, version)


class _WarnedSessions(FakeRunner):
    def run(
        self,
        tool: AIToolID,
        request: HeadlessSessionRequest,
        cancel_event: threading.Event | None,
    ) -> HeadlessSessionResult:
        result = super().run(tool, request, cancel_event)
        return result.model_copy(update={"warnings": (HOOK_WARNING,)})


def _use_ask_runner(monkeypatch: pytest.MonkeyPatch, fake: FakeRunner) -> FakeRunner:
    monkeypatch.setattr(ask_service, "AdapterRunner", lambda: fake)
    return fake


def test_ask_prints_answer(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    fake = _use_ask_runner(monkeypatch, FakeRunner(["It is a race."]))
    result = _invoke(tmp_path, "ask", "codex", "Is there a race?")
    assert result.exit_code == 0, result.output
    assert result.stdout.strip() == "It is a race."
    assert "deprecated" not in result.stderr
    ((_tool, request),) = fake.calls
    assert request.prompt == "Is there a race?"
    assert request.read_only
    assert fake.depths == ["1"]


def test_ask_reads_stdin(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    fake = _use_ask_runner(monkeypatch, FakeRunner(["Looks fine."]))
    result = _invoke(tmp_path, "ask", "claude", "-", input="diff --git a b\n")
    assert result.exit_code == 0, result.output
    assert fake.calls[0][1].prompt == "diff --git a b"


def test_ask_json_and_failure(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _use_ask_runner(monkeypatch, FakeRunner([HeadlessTerminalStatus.TIMED_OUT]))
    result = _invoke(tmp_path, "ask", "codex", "q", "--json")
    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["status"] == "timed_out"
    assert payload["error"] == "codex session ended with status timed_out"


def test_ask_json_reports_the_run(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _use_ask_runner(monkeypatch, FakeRunner(["It is a race."]))
    result = _invoke(tmp_path, "ask", "codex", "q", "--json")
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    # The keys #221 printed are kept, first.
    assert list(payload)[:5] == ["tool", "status", "answer", "error", "duration_seconds"]
    assert payload["answer"] == "It is a race."
    assert payload["schema_version"] == 1
    assert payload["delivery"] == "prompt"
    assert payload["provenance"]["installed_version"] == "1.0.0"
    channels = {item["channel"]: item["state"] for item in payload["restrictions"]}
    assert channels["file_edits"] == "enforced"
    assert channels["hooks"] == "enforced"
    assert channels["mcp_tools"] == "unknown"


def test_ask_sends_instructions_in_the_envelope(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake = _use_ask_runner(monkeypatch, FakeRunner(["ok"]))
    persona = tmp_path / "persona.md"
    persona.write_text("You are a skeptical buyer.\n")
    result = _invoke(tmp_path, "ask", "codex", "q", "--instructions-file", str(persona))
    assert result.exit_code == 0, result.output
    assert fake.calls[0][1].prompt == (
        "<instructions>\nYou are a skeptical buyer.\n\n</instructions>\n\nq"
    )


def test_ask_refuses_an_unmet_requirement_before_starting(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake = _use_ask_runner(
        monkeypatch,
        FakeRunner(
            [
                HeadlessRequirementError(
                    "Cursor 2026.11.05-86047df cannot run this session with the required "
                    "channels blocked: hooks (not_enforced).",
                    tool_id=AIToolID.CURSOR,
                    capability=AbstractAITool.get(AIToolID.CURSOR).capabilities().headless,
                    unmet=(),
                    restrictions=(),
                )
            ]
        ),
    )
    result = _invoke(tmp_path, "ask", "cursor", "q", "--require-blocked", "hooks")
    assert result.exit_code == 1
    assert "hooks (not_enforced)" in result.stderr
    assert "Run without that --require-blocked" in result.stderr
    assert result.stdout == ""
    assert fake.calls[0][1].require_blocked == frozenset({RestrictionChannel.HOOKS})


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["--require-blocked", "telepathy"], "Unknown channel 'telepathy' for --require-blocked"),
        (["--effort", "extreme"], "Unknown --effort 'extreme'"),
        (["--instructions-file", "missing.md"], "Cannot read instructions file"),
        (["--timeout", "0"], "timeout_seconds must be positive and finite"),
    ],
)
def test_ask_rejects_bad_options_without_starting(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, args: list[str], message: str
) -> None:
    fake = _use_ask_runner(monkeypatch, FakeRunner([]))
    result = _invoke(tmp_path, "ask", "codex", "q", *args)
    assert result.exit_code == 1
    assert message in result.stderr
    assert fake.calls == []


def test_ask_requires_a_question(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _use_ask_runner(monkeypatch, FakeRunner([]))
    result = _invoke(tmp_path, "ask", "codex")
    assert result.exit_code == 1
    assert "A question is required" in result.stderr


def test_ask_refuses_to_nest(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    fake = _use_ask_runner(monkeypatch, FakeRunner(["x"]))
    monkeypatch.setenv(DEPTH_ENV, "1")
    result = _invoke(tmp_path, "ask", "codex", "q")
    assert result.exit_code == 1
    assert "Nested consultations are disabled" in result.stderr
    assert fake.calls == []


def test_ask_failure_shows_what_to_do(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from crossby.models.ai import HeadlessFailureReason
    from crossby.models.ai import HeadlessSessionResult as Result

    status = HeadlessTerminalStatus.FAILED
    failed = Result(
        tool=AIToolID.CODEX,
        version="0.166.0",
        status=status,
        events=(
            HeadlessEvent(sequence=1, kind=HeadlessEventKind.TERMINAL, terminal_status=status),
        ),
        duration_seconds=1.0,
        failure_reason=HeadlessFailureReason.NOT_SIGNED_IN,
    )

    class Fixed(FakeRunner):
        def run(self, tool: AIToolID, request: Any, cancel_event: threading.Event) -> Any:
            self.calls.append((tool, request))
            return failed

    _use_ask_runner(monkeypatch, Fixed([]))
    result = _invoke(tmp_path, "ask", "codex", "q")
    assert result.exit_code == 1
    assert "failed: not signed in" in result.stderr
    assert "codex login" in result.stderr
    # stdout carries only an answer, so it can be piped.
    assert result.stdout == ""


def test_ask_says_the_hooks_on_stderr_and_keeps_stdout_to_the_answer(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _use_ask_runner(monkeypatch, _WarnedSessions(["It is a race."]))
    result = _invoke(tmp_path, "ask", "cursor", "Is there a race?")
    assert result.exit_code == 0, result.output
    assert result.stdout.strip() == "It is a race."
    assert "own hooks (.cursor/hooks.json)" in " ".join(result.stderr.split())


def test_ask_json_carries_the_warning_once_and_prints_none_on_stderr(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _use_ask_runner(monkeypatch, _WarnedSessions(["It is a race."]))
    result = _invoke(tmp_path, "ask", "cursor", "Is there a race?", "--json")
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["warnings"] == [HOOK_WARNING]
    assert "own hooks" not in result.stderr


def test_ask_allow_unverified_build_reaches_the_request_and_is_off_by_default(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    on = _use_ask_runner(monkeypatch, FakeRunner(["ok"]))
    result = _invoke(tmp_path, "ask", "codex", "q", "--allow-unverified-build")
    assert result.exit_code == 0, result.output
    assert on.calls[0][1].allow_unverified_build
    off = _use_ask_runner(monkeypatch, FakeRunner(["ok"]))
    assert _invoke(tmp_path, "ask", "codex", "q").exit_code == 0
    assert not off.calls[0][1].allow_unverified_build


@pytest.mark.parametrize(
    ("seconds", "text"),
    [(0, "0s"), (42.9, "42s"), (60, "1m"), (185, "3m 05s"), (1800, "30m"), (3720, "1h 02m")],
)
def test_durations_read_naturally(seconds: float, text: str) -> None:
    from crossby.cli import ask as cli

    assert cli._duration(seconds) == text


def test_the_live_wait_line_is_a_no_op_off_a_terminal(capsys: pytest.CaptureFixture[str]) -> None:
    from crossby.cli import ask as cli

    with cli._waiting("Asking codex…"):
        pass
    wait = cli._TurnWait()
    wait.stop()  # stopping before or twice is safe
    wait.stop()
    assert capsys.readouterr().err == ""
