"""CLI tests for ``crossby ask`` and ``crossby converse``.

The headless runner and the summarizer are replaced with fakes, so no native
CLI or model is ever started. Every consultation here resumes both sessions
unless a test says otherwise.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from typer.testing import CliRunner

from crossby.ai_tools.base import AbstractAITool
from crossby.ai_tools.headless import HeadlessRequirementError
from crossby.cli.main import app
from crossby.models.ai import AIToolID, HeadlessTerminalStatus, RestrictionChannel
from crossby.services import ask as ask_service
from crossby.services import converse
from crossby.services.converse import DEPTH_ENV
from tests.unit.test_services.test_converse import FakeRunner

runner = CliRunner()


@pytest.fixture(autouse=True)
def _no_inherited_depth(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(DEPTH_ENV, raising=False)


def _use_runner(monkeypatch: pytest.MonkeyPatch, fake: FakeRunner) -> FakeRunner:
    monkeypatch.setattr(converse, "HeadlessTurnRunner", lambda: fake)
    return fake


def _fake_summary(
    monkeypatch: pytest.MonkeyPatch,
    body: str = "## Outcome\nThe responder knows the mechanism.",
    error: BaseException | None = None,
) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    def fake(result: Any, **kwargs: Any) -> str:
        calls.append({"result": result, **kwargs})
        if error is not None:
            raise error
        return body

    monkeypatch.setattr(converse, "summarize_conversation", fake)
    return calls


CONSULTING = [
    "What is a patent foramen ovale?\nNEXT: ASK",
    "A flap-like opening between the atria.",
    "Verdict: it knows the anatomy.\nNEXT: DONE",
]


def _invoke(tmp_path: Path, *args: str, input: str | None = None) -> Any:
    return runner.invoke(app, [*args, "--path", str(tmp_path)], input=input)


# ---------------------------------------------------------------------------
# converse
# ---------------------------------------------------------------------------


def test_converse_prints_the_final_answer_and_writes_the_transcript(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake = _use_runner(monkeypatch, FakeRunner(CONSULTING))
    summaries = _fake_summary(monkeypatch)

    result = _invoke(tmp_path, "converse", "claude", "codex", "--goal", "Check the PFO answer")

    assert result.exit_code == 0, result.output
    assert result.stdout.strip() == "Verdict: it knows the anatomy."
    assert "asker (claude) is writing" in result.stderr
    assert "responder (codex) is writing" in result.stderr
    assert "A flap-like opening between the atria." in result.stderr
    assert "NEXT: ASK" in result.stderr
    assert "answered: the asker gave its final answer after 1 question" in result.stderr
    assert summaries == []  # the summary is opt-in

    (run_dir,) = (tmp_path / ".crossby" / "conversations").iterdir()
    transcript = (run_dir / "transcript.md").read_text(encoding="utf-8")
    assert "## Goal (sent only to the asker)\n\n```text\nCheck the PFO answer\n```" in transcript
    assert "## Turn 3 · final answer (claude)\n\nVerdict: it knows the anatomy." in transcript
    assert not (run_dir / "summary.md").exists()
    assert [tool for tool, _req in fake.calls] == [
        AIToolID.CLAUDE,
        AIToolID.CODEX,
        AIToolID.CLAUDE,
    ]
    assert fake.calls[2][1].resume_id == "session-1"


def test_converse_opens_with_who_consults_whom_and_where_the_transcript_goes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _use_runner(monkeypatch, FakeRunner(CONSULTING))
    result = _invoke(tmp_path, "converse", "claude", "codex", "--goal", "g", "--max-rounds", "3")
    assert result.exit_code == 0, result.output
    notice, *head = result.stderr.splitlines()[:4]
    assert "`crossby converse` is deprecated" in notice
    assert "claude asks codex (read-only, in the asker's folder)" in head[0]
    assert "limits: up to 3 questions, 30m in all, 10m per turn" in head[1]
    assert "transcript: " in head[2] and head[2].endswith("transcript.md")


def test_quiet_converse_prints_no_opening(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _use_runner(monkeypatch, FakeRunner(CONSULTING))
    result = _invoke(tmp_path, "converse", "claude", "codex", "--goal", "g", "-q")
    assert result.exit_code == 0, result.output
    assert "asks codex" not in result.stderr
    assert result.stdout.strip() == "Verdict: it knows the anatomy."


def test_the_final_answer_is_not_repeated_where_it_was_just_shown(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    from crossby.cli import converse as cli

    finished = converse.ConversationResult(
        goal="g",
        asker=converse.Participant(AIToolID.CLAUDE, converse.Role.ASKER),
        responder=converse.Participant(AIToolID.CODEX, converse.Role.RESPONDER),
        max_rounds=5,
        started_at=converse.datetime(2026, 11, 10, tzinfo=converse.UTC),
        finished_at=converse.datetime(2026, 11, 10, tzinfo=converse.UTC),
        stop_reason=converse.StopReason.ANSWERED,
        turns=[
            converse.ConverseTurn(
                1, converse.Role.ASKER, AIToolID.CLAUDE, "Final.", converse.Next.DONE, 1.0
            )
        ],
    )
    common = {
        "transcript_path": tmp_path / "t.md",
        "summary_path": None,
        "summary_body": None,
        "summary_error": None,
        "as_json": False,
    }
    cli._report(finished, answer_shown=True, **common)
    assert capsys.readouterr().out == ""
    cli._report(finished, answer_shown=False, **common)
    assert capsys.readouterr().out == "Final.\n"


@pytest.mark.parametrize(
    ("seconds", "text"),
    [(0, "0s"), (42.9, "42s"), (60, "1m"), (185, "3m 05s"), (1800, "30m"), (3720, "1h 02m")],
)
def test_durations_read_naturally(seconds: float, text: str) -> None:
    from crossby.cli import converse as cli

    assert cli._duration(seconds) == text


def test_the_live_wait_line_is_a_no_op_off_a_terminal(capsys: pytest.CaptureFixture[str]) -> None:
    from crossby.cli import converse as cli

    with cli._waiting("Asking codex…"):
        pass
    wait = cli._TurnWait()
    wait.stop()  # stopping before or twice is safe
    wait.stop()
    assert capsys.readouterr().err == ""


def test_converse_summary_is_opt_in(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _use_runner(monkeypatch, FakeRunner(CONSULTING))
    summaries = _fake_summary(monkeypatch)

    result = _invoke(tmp_path, "converse", "claude", "codex", "-g", "x", "-q", "--summary")

    assert result.exit_code == 0, result.output
    assert result.stdout.strip() == (
        "Verdict: it knows the anatomy.\n\n## Outcome\nThe responder knows the mechanism."
    )
    (call,) = summaries
    assert call["tool"] is AIToolID.CLAUDE
    (run_dir,) = (tmp_path / ".crossby" / "conversations").iterdir()
    assert (run_dir / "summary.md").read_text(encoding="utf-8").startswith("# Consultation summary")


def test_converse_round_limit_exits_2(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _use_runner(monkeypatch, FakeRunner(["q1\nNEXT: ASK", "a1", "q2\nNEXT: ASK"]))
    result = _invoke(tmp_path, "converse", "claude", "codex", "-g", "x", "--max-rounds", "1")
    assert result.exit_code == 2
    assert result.stdout.strip() == ""
    assert "question limit reached (1 question) and the asker gave no final answer" in result.stderr


def test_converse_marker_only_answer_is_not_reported_as_answered(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _use_runner(monkeypatch, FakeRunner(["q\nNEXT: ASK", "a", "NEXT: DONE"]))
    result = _invoke(tmp_path, "converse", "claude", "codex", "-g", "x", "-q")
    assert result.exit_code == 1
    assert result.stdout.strip() == ""
    assert "sent only the NEXT marker, with no final answer" in result.stderr


def test_converse_json_output(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _use_runner(monkeypatch, FakeRunner(CONSULTING))
    out_dir = tmp_path / "out"

    result = _invoke(
        tmp_path,
        "converse",
        "claude",
        "codex",
        "-g",
        "x",
        "--json",
        "--quiet",
        "--responder-model",
        "gpt-x",
        "--output-dir",
        str(out_dir),
    )

    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["status"] == "answered"
    assert payload["answered"] is True
    assert payload["final_answer"] == "Verdict: it knows the anatomy."
    assert payload["rounds"] == 1
    assert payload["turns"] == 3
    assert payload["asker"] == {
        "tool": "claude",
        "model": None,
        "effort": None,
        "session_id": "session-1",
        "denials": [],
    }
    assert payload["responder"] == {
        "tool": "codex",
        "model": "gpt-x",
        "effort": None,
        "session_id": "session-2",
        "denials": [],
    }
    assert payload["transcript_path"] == str(out_dir.resolve() / "transcript.md")
    assert payload["summary_path"] is None
    (notice,) = result.stderr.splitlines()
    assert notice.endswith(
        "`crossby converse` is deprecated and will be removed in a later release. "
        "Run `comitia converse` with the same flags."
    )


def test_converse_summary_failure_is_a_warning_not_a_failure(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _use_runner(monkeypatch, FakeRunner(CONSULTING))
    _fake_summary(monkeypatch, error=converse.ConverseSummaryError("tool exited 1"))

    result = _invoke(
        tmp_path, "converse", "claude", "codex", "-g", "x", "-q", "--json", "--summary"
    )

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["summary"] is None
    assert payload["summary_error"] == "tool exited 1"
    assert "Summary failed: tool exited 1" in result.stderr


def test_converse_failure_exits_1_and_keeps_the_transcript(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _use_runner(monkeypatch, FakeRunner(["q\nNEXT: ASK", HeadlessTerminalStatus.FAILED]))
    result = _invoke(tmp_path, "converse", "claude", "codex", "-g", "x", "-q")
    assert result.exit_code == 1
    assert "responder (codex) turn 2 ended with status failed" in result.stderr
    (run_dir,) = (tmp_path / ".crossby" / "conversations").iterdir()
    transcript = (run_dir / "transcript.md").read_text(encoding="utf-8")
    assert "## Turn 1 · asker (claude) → responder" in transcript


def test_converse_persists_each_turn_before_the_next_starts(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    out_dir = tmp_path / "out"
    seen: list[str] = []

    class Peeking(FakeRunner):
        def run(self, tool, request, cancel_event, on_event=None):  # type: ignore[no-untyped-def]
            transcript = out_dir / "transcript.md"
            seen.append(transcript.read_text(encoding="utf-8") if transcript.exists() else "")
            return super().run(tool, request, cancel_event)

    _use_runner(monkeypatch, Peeking(CONSULTING))
    result = _invoke(
        tmp_path, "converse", "claude", "codex", "-g", "x", "-q", "--output-dir", str(out_dir)
    )

    assert result.exit_code == 0, result.output
    assert seen[0] == ""
    assert "## Turn 1 · asker (claude) → responder\n\nWhat is a patent foramen ovale?" in seen[1]
    assert "- Outcome: in progress: 1 turn completed" in seen[1]
    assert "## Turn 2 · responder (codex) → asker" in seen[2]
    final = (out_dir / "transcript.md").read_text(encoding="utf-8")
    assert "- Outcome: answered" in final


def test_failed_transcript_update_keeps_the_previous_transcript(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from crossby.cli import converse as cli
    from crossby.config import json_utils

    path = tmp_path / "run" / "transcript.md"
    cli._write(path, "turn 1 saved\n")

    def failing_replace(_src: object, _dst: object) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(json_utils.os, "replace", failing_replace)
    with pytest.raises(OSError, match="No space left"):
        cli._write(path, "turn 1 saved\nturn 2 half-writ")

    assert path.read_text(encoding="utf-8") == "turn 1 saved\n"
    assert [p.name for p in path.parent.iterdir()] == ["transcript.md"]


def test_write_that_fails_part_way_keeps_the_previous_transcript(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import os

    from crossby.cli import converse as cli
    from crossby.config import json_utils

    path = tmp_path / "transcript.md"
    cli._write(path, "turn 1 saved\n")
    real_fdopen = os.fdopen

    class HalfWritten:
        def __init__(self, handle: Any) -> None:
            self.handle = handle

        def __enter__(self) -> HalfWritten:
            return self

        def __exit__(self, *exc: object) -> None:
            self.handle.close()

        def write(self, text: str) -> int:
            self.handle.write(text[: len(text) // 2])
            raise OSError(5, "Input/output error")

    monkeypatch.setattr(
        json_utils.os, "fdopen", lambda fd, *a, **k: HalfWritten(real_fdopen(fd, *a, **k))
    )
    with pytest.raises(OSError, match="Input/output error"):
        cli._write(path, "turn 1 saved\nturn 2 saved\n")

    assert path.read_text(encoding="utf-8") == "turn 1 saved\n"
    assert [p.name for p in tmp_path.iterdir()] == ["transcript.md"]


def test_transcript_write_replaces_unencodable_characters(tmp_path: Path) -> None:
    # On POSIX, invalid bytes in argv (e.g. --goal) arrive as lone surrogates.
    from crossby.cli import converse as cli

    path = tmp_path / "transcript.md"
    cli._write(path, "**Goal:** fix caf\udce9 bug\n")
    assert path.read_text(encoding="utf-8") == "**Goal:** fix caf? bug\n"


def test_failed_per_turn_save_warns_and_the_consultation_continues(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from crossby.cli import converse as cli

    _use_runner(monkeypatch, FakeRunner(CONSULTING))
    real_write = cli._write
    calls = {"n": 0}

    def flaky_write(path: Path, text: str) -> None:
        calls["n"] += 1
        if calls["n"] == 2:  # the save after turn 2
            raise OSError(28, "No space left on device")
        real_write(path, text)

    monkeypatch.setattr(cli, "_write", flaky_write)
    result = _invoke(tmp_path, "converse", "claude", "codex", "-g", "x", "-q")

    assert result.exit_code == 0, result.output
    assert "Could not save the transcript after turn 2" in result.stderr
    (run_dir,) = (tmp_path / ".crossby" / "conversations").iterdir()
    final = (run_dir / "transcript.md").read_text(encoding="utf-8")
    assert "## Turn 3 · final answer (claude)" in final


def test_converse_ctrl_c_while_printing_keeps_the_transcript(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from crossby.cli import converse as cli

    _use_runner(monkeypatch, FakeRunner(CONSULTING))

    def interrupted_print(turn: Any, **_kwargs: Any) -> None:
        if turn.number == 2:
            raise KeyboardInterrupt

    monkeypatch.setattr(cli, "_show_turn", interrupted_print)
    result = _invoke(tmp_path, "converse", "claude", "codex", "-g", "x")

    assert result.exit_code == 130
    (run_dir,) = (tmp_path / ".crossby" / "conversations").iterdir()
    transcript = (run_dir / "transcript.md").read_text(encoding="utf-8")
    assert "## Turn 2 · responder (codex) → asker\n\nA flap-like opening" in transcript
    assert "- Outcome: interrupted by the user after 1 question" in transcript


def test_converse_ctrl_c_during_summary_exits_130_with_transcript(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _use_runner(monkeypatch, FakeRunner(CONSULTING))
    _fake_summary(monkeypatch, error=KeyboardInterrupt())

    result = _invoke(
        tmp_path, "converse", "claude", "codex", "-g", "x", "-q", "--json", "--summary"
    )

    assert result.exit_code == 130
    payload = json.loads(result.stdout)
    assert payload["status"] == "answered"
    assert payload["summary_error"] == "interrupted"
    (run_dir,) = (tmp_path / ".crossby" / "conversations").iterdir()
    assert (run_dir / "transcript.md").exists()
    assert not (run_dir / "summary.md").exists()


def test_converse_runs_the_responder_in_its_own_folder(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake = _use_runner(monkeypatch, FakeRunner(CONSULTING))
    elsewhere = tmp_path / "other-project"
    elsewhere.mkdir()
    result = _invoke(
        tmp_path,
        "converse",
        "claude",
        "codex",
        "-g",
        "x",
        "-q",
        "--responder-path",
        str(elsewhere),
    )
    assert result.exit_code == 0, result.output
    assert [req.working_dir for _tool, req in fake.calls] == [
        tmp_path.resolve(),
        elsewhere.resolve(),
        tmp_path.resolve(),
    ]
    # The transcript stays with the asker's project.
    assert (tmp_path / ".crossby" / "conversations").is_dir()
    assert not (elsewhere / ".crossby").exists()


def test_converse_rejects_a_missing_responder_path(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake = _use_runner(monkeypatch, FakeRunner(CONSULTING))
    result = _invoke(
        tmp_path,
        "converse",
        "claude",
        "codex",
        "-g",
        "x",
        "--responder-path",
        str(tmp_path / "nope"),
    )
    assert result.exit_code == 1
    assert "--responder-path is not a directory" in result.stderr
    assert fake.calls == []


def test_converse_reads_goal_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    fake = _use_runner(monkeypatch, FakeRunner(CONSULTING))
    goal_file = tmp_path / "goal.md"
    goal_file.write_text("Decide whether the PFO diagnosis is sound\n", encoding="utf-8")

    result = _invoke(tmp_path, "converse", "claude", "codex", "--goal-file", str(goal_file), "-q")

    assert result.exit_code == 0, result.output
    assert "Goal: Decide whether the PFO diagnosis is sound" in fake.calls[0][1].prompt
    assert "Decide whether" not in fake.calls[1][1].prompt


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["converse", "claude", "codex"], "A goal is required"),
        (["converse", "claude", "codex", "-g", "   "], "The goal is empty"),
        (["converse", "nope", "codex", "-g", "x"], "Unknown tool 'nope' for ASKER"),
        (
            ["converse", "claude", "vscode", "-g", "x"],
            "vscode can't run headless sessions, so it can't be the RESPONDER",
        ),
        (["converse", "claude", "codex", "-g", "x", "--max-rounds", "0"], "at least 1"),
        (
            ["converse", "claude", "codex", "-g", "x", "--summary", "--summarizer-tool", "nope"],
            "Unknown tool 'nope' for --summarizer-tool",
        ),
    ],
)
def test_converse_rejects_bad_input_without_starting_agents(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, args: list[str], message: str
) -> None:
    fake = _use_runner(monkeypatch, FakeRunner([]))
    result = _invoke(tmp_path, *args)
    assert result.exit_code == 1
    assert message in result.stderr
    assert fake.calls == []


def test_converse_refuses_to_nest(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    fake = _use_runner(monkeypatch, FakeRunner(CONSULTING))
    monkeypatch.setenv(DEPTH_ENV, "1")
    result = _invoke(tmp_path, "converse", "claude", "codex", "-g", "x")
    assert result.exit_code == 1
    assert "Nested consultations are disabled" in result.stderr
    assert fake.calls == []


# ---------------------------------------------------------------------------
# ask
# ---------------------------------------------------------------------------


class _AskBridge:
    """Runs ``crossby ask`` sessions through a scripted FakeRunner."""

    def __init__(self, fake: FakeRunner) -> None:
        self.fake = fake

    def preflight(self, *_args: Any) -> Any:  # pragma: no cover - not used by ask
        raise AssertionError("ask does not preflight separately")

    def run(self, tool: AIToolID, request: Any, cancel: threading.Event | None) -> Any:
        return self.fake.run(tool, request, cancel or threading.Event())

    def restrictions(self, tool: AIToolID, request: Any, version: str | None) -> Any:
        return AbstractAITool.get(tool).headless_restrictions(request, version)


def _use_ask_runner(monkeypatch: pytest.MonkeyPatch, fake: FakeRunner) -> FakeRunner:
    monkeypatch.setattr(ask_service, "AdapterRunner", lambda: _AskBridge(fake))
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
    from crossby.models.ai import HeadlessEvent, HeadlessEventKind, HeadlessFailureReason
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


# ---------------------------------------------------------------------------
# Journal and --continue
# ---------------------------------------------------------------------------


def test_converse_writes_its_event_journal(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from crossby.services.journal import read_journal

    _use_runner(monkeypatch, FakeRunner(CONSULTING))
    out = tmp_path / "out"
    result = _invoke(
        tmp_path, "converse", "claude", "codex", "-g", "x", "--output-dir", str(out), "--json"
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["events_path"] == str(out / "events.jsonl")
    events = read_journal(out / "events.jsonl")
    assert {event.run_id for event in events} == {payload["run_id"]}
    assert events[-1].data["stop_reason"] == "answered"


def test_converse_continue_picks_up_where_it_stopped(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from crossby.services.journal import read_journal

    out = tmp_path / "out"
    _use_runner(monkeypatch, FakeRunner(["q1\nNEXT: ASK", "a1", "q2\nNEXT: ASK"]))
    first = _invoke(
        tmp_path,
        "converse",
        "claude",
        "codex",
        "-g",
        "x",
        "--max-rounds",
        "1",
        "--output-dir",
        str(out),
    )
    assert first.exit_code == 2  # round limit

    fake = _use_runner(monkeypatch, FakeRunner(["a2", "verdict\nNEXT: DONE"]))
    second = _invoke(tmp_path, "converse", "--continue", str(out), "--max-rounds", "2", "--json")
    assert second.exit_code == 0, second.output
    payload = json.loads(second.stdout)
    assert payload["final_answer"] == "verdict"
    assert [call[1].prompt for call in fake.calls] == ["q2", "a2"]
    events = read_journal(out / "events.jsonl")
    assert [event.seq for event in events] == list(range(1, len(events) + 1))
    transcript = (out / "transcript.md").read_text()
    assert "q1" in transcript and "verdict" in transcript


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["claude"], "drop ASKER"),
        (["--goal", "y"], "drop --goal"),
        (["--responder-model", "m"], "drop --responder-model"),
    ],
)
def test_continue_takes_its_setup_from_the_journal(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, args: list[str], message: str
) -> None:
    out = tmp_path / "out"
    _use_runner(monkeypatch, FakeRunner(["q1\nNEXT: ASK", "a1", "q2\nNEXT: ASK"]))
    _invoke(
        tmp_path,
        "converse",
        "claude",
        "codex",
        "-g",
        "x",
        "--max-rounds",
        "1",
        "--output-dir",
        str(out),
    )
    fake = _use_runner(monkeypatch, FakeRunner([]))
    if args[0] == "claude":
        result = _invoke(tmp_path, "converse", "claude", "--continue", str(out))
    else:
        result = _invoke(tmp_path, "converse", "--continue", str(out), *args)
    assert result.exit_code == 1
    assert message in " ".join(result.stderr.split())
    assert fake.calls == []


def test_continue_refuses_a_missing_or_answered_journal(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    missing = _invoke(tmp_path, "converse", "--continue", str(tmp_path))
    assert missing.exit_code == 1
    assert "has no events.jsonl" in " ".join(missing.stderr.split())
    out = tmp_path / "out"
    _use_runner(monkeypatch, FakeRunner(CONSULTING))
    _invoke(tmp_path, "converse", "claude", "codex", "-g", "x", "--output-dir", str(out))
    answered = _invoke(tmp_path, "converse", "--continue", str(out))
    assert answered.exit_code == 1
    assert "already has its final answer" in " ".join(answered.stderr.split())


def test_converse_needs_its_tools_without_continue(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _use_runner(monkeypatch, FakeRunner([]))
    result = _invoke(tmp_path, "converse", "-g", "x")
    assert result.exit_code == 1
    assert "Name the ASKER and RESPONDER tools" in result.stderr


def test_a_fresh_consultation_never_appends_to_an_existing_journal(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    out = tmp_path / "out"
    _use_runner(monkeypatch, FakeRunner(CONSULTING))
    first = _invoke(tmp_path, "converse", "claude", "codex", "-g", "x", "--output-dir", str(out))
    assert first.exit_code == 0, first.output
    before = (out / "events.jsonl").read_text()
    fake = _use_runner(monkeypatch, FakeRunner(CONSULTING))
    second = _invoke(tmp_path, "converse", "claude", "codex", "-g", "y", "--output-dir", str(out))
    assert second.exit_code == 1
    assert "already holds a consultation" in " ".join(second.stderr.split())
    assert fake.calls == []
    assert (out / "events.jsonl").read_text() == before


@pytest.mark.parametrize(
    "args",
    [["--max-rounds", "0"], ["--summary", "--summarizer-tool", "vscode"], ["--timeout", "0"]],
)
def test_a_refused_start_leaves_no_journal_behind(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, args: list[str]
) -> None:
    out = tmp_path / "out"
    _use_runner(monkeypatch, FakeRunner([]))
    refused = _invoke(
        tmp_path, "converse", "claude", "codex", "-g", "x", "--output-dir", str(out), *args
    )
    assert refused.exit_code == 1
    assert not (out / "events.jsonl").exists()
    # The same folder can be used once the call is fixed.
    _use_runner(monkeypatch, FakeRunner(CONSULTING))
    fixed = _invoke(tmp_path, "converse", "claude", "codex", "-g", "x", "--output-dir", str(out))
    assert fixed.exit_code == 0, fixed.output


def test_continue_refuses_a_consultation_still_being_written(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from crossby.services.journal import Journal

    out = tmp_path / "out"
    _use_runner(monkeypatch, FakeRunner(["q1\nNEXT: ASK", "a1", "q2\nNEXT: ASK"]))
    first = _invoke(
        tmp_path,
        "converse",
        "claude",
        "codex",
        "-g",
        "x",
        "--max-rounds",
        "1",
        "--output-dir",
        str(out),
    )
    assert first.exit_code == 2
    before = (out / "events.jsonl").read_text()
    held, _ = Journal.reopen(out / "events.jsonl")  # another run is continuing it
    try:
        fake = _use_runner(monkeypatch, FakeRunner(["a2", "verdict\nNEXT: DONE"]))
        second = _invoke(tmp_path, "converse", "--continue", str(out))
    finally:
        held.close()
    assert second.exit_code == 1
    assert "Another process is writing" in " ".join(second.stderr.split())
    assert fake.calls == []
    assert (out / "events.jsonl").read_text() == before


# ---------------------------------------------------------------------------
# What a stopped consultation says, and what the opening shows
# ---------------------------------------------------------------------------


def _round_limited(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *extra: str, name: str = "out dir"
) -> Any:
    _use_runner(monkeypatch, FakeRunner(["q1\nNEXT: ASK", "a1", "q2\nNEXT: ASK"]))
    out = tmp_path / name
    return out, _invoke(
        tmp_path,
        "converse",
        "claude",
        "codex",
        "-g",
        "x",
        "--max-rounds",
        "1",
        "--output-dir",
        str(out),
        *extra,
    )


def test_a_stopped_consultation_says_how_to_continue_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import shlex

    out, result = _round_limited(monkeypatch, tmp_path)
    assert result.exit_code == 2
    command = f"crossby converse --continue {shlex.quote(str(out))}"
    # On one line, whatever the width, so it can be copied.
    assert any(line.rstrip().endswith(command) for line in result.stderr.splitlines())
    _out, as_json = _round_limited(monkeypatch, tmp_path, "--json", name="as json")
    assert json.loads(as_json.stdout)["continuable"] is True


def test_an_answered_consultation_offers_no_continuation(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _use_runner(monkeypatch, FakeRunner(CONSULTING))
    result = _invoke(tmp_path, "converse", "claude", "codex", "-g", "x")
    assert result.exit_code == 0
    assert "--continue" not in result.stderr
    _use_runner(monkeypatch, FakeRunner(CONSULTING))
    as_json = _invoke(tmp_path, "converse", "claude", "codex", "-g", "x", "--json")
    assert json.loads(as_json.stdout)["continuable"] is False


def test_the_opening_names_the_events_file_and_the_tools(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    out = tmp_path / "out"
    _use_runner(monkeypatch, FakeRunner(CONSULTING))
    result = _invoke(tmp_path, "converse", "claude", "codex", "-g", "x", "--output-dir", str(out))
    lines = [" ".join(line.split()) for line in result.stderr.splitlines()]
    assert f"events: {out / 'events.jsonl'}" in lines
    tools = lines.index("tools: claude · codex")
    assert tools < next(i for i, line in enumerate(lines) if "is writing" in line)


def test_a_continuation_says_where_it_picks_up(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    out, first = _round_limited(monkeypatch, tmp_path)
    assert first.exit_code == 2
    _use_runner(monkeypatch, FakeRunner(["a2", "verdict\nNEXT: DONE"]))
    again = _invoke(tmp_path, "converse", "--continue", str(out), "--max-rounds", "2")
    assert again.exit_code == 0, again.output
    shown = " ".join(again.stderr.split())
    assert "continuing after 3 messages; it had reached its question limit" in shown
    assert "limits: up to 2 more questions" in shown


def test_a_final_answer_committed_before_ctrl_c_is_not_offered_to_continue(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from crossby.cli import converse as cli

    _use_runner(monkeypatch, FakeRunner(CONSULTING))

    def interrupted_print(turn: Any, **_kwargs: Any) -> None:
        if turn.is_final_answer:
            raise KeyboardInterrupt  # while the final answer is being shown

    monkeypatch.setattr(cli, "_show_turn", interrupted_print)
    result = _invoke(tmp_path, "converse", "claude", "codex", "-g", "x", "--json")
    assert result.exit_code == 130
    assert json.loads(result.stdout)["continuable"] is False
    (run_dir,) = (tmp_path / ".crossby" / "conversations").iterdir()
    # --continue agrees: the journal holds the answer.
    again = _invoke(tmp_path, "converse", "--continue", str(run_dir))
    assert "already has its final answer" in " ".join(again.stderr.split())


# ---------------------------------------------------------------------------
# Effort
# ---------------------------------------------------------------------------


def test_each_side_runs_with_its_own_effort(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from crossby.models.ai import EffortLevel
    from crossby.services.journal import read_journal

    fake = _use_runner(monkeypatch, FakeRunner(CONSULTING))
    out = tmp_path / "out"
    result = _invoke(
        tmp_path,
        "converse",
        "claude",
        "codex",
        "-g",
        "x",
        "--asker-model",
        "claude-opus-5-5",
        "--asker-effort",
        "high",
        "--responder-effort",
        "low",
        "--output-dir",
        str(out),
        "--json",
    )
    assert result.exit_code == 0, result.output
    by_tool = {tool: request.effort for tool, request in fake.calls}
    assert by_tool == {AIToolID.CLAUDE: EffortLevel.HIGH, AIToolID.CODEX: EffortLevel.LOW}
    # Preflight checks the same effort, so a tool that cannot honour it is refused first.
    assert {r.effort for r in fake.preflight_requests} == {EffortLevel.HIGH, EffortLevel.LOW}
    payload = json.loads(result.stdout)
    assert payload["asker"]["effort"] == "high"
    assert payload["responder"]["effort"] == "low"
    started = read_journal(out / "events.jsonl")[0]
    assert [side["effort"] for side in started.data["participants"]] == ["high", "low"]
    assert "claude (claude-opus-5-5, high effort)" in " ".join(result.stderr.split())
    transcript = (out / "transcript.md").read_text()
    assert "- Asker: claude (claude-opus-5-5, high effort)" in transcript


def test_continue_keeps_each_sides_effort(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from crossby.models.ai import EffortLevel

    out = tmp_path / "out"
    _use_runner(monkeypatch, FakeRunner(["q1\nNEXT: ASK", "a1", "q2\nNEXT: ASK"]))
    first = _invoke(
        tmp_path,
        "converse",
        "claude",
        "codex",
        "-g",
        "x",
        "--max-rounds",
        "1",
        "--asker-effort",
        "high",
        "--output-dir",
        str(out),
    )
    assert first.exit_code == 2
    refused = _invoke(tmp_path, "converse", "--continue", str(out), "--asker-effort", "low")
    assert refused.exit_code == 1
    assert "drop --asker-effort" in " ".join(refused.stderr.split())
    fake = _use_runner(monkeypatch, FakeRunner(["a2", "verdict\nNEXT: DONE"]))
    again = _invoke(tmp_path, "converse", "--continue", str(out))
    assert again.exit_code == 0, again.output
    by_tool = {tool: request.effort for tool, request in fake.calls}
    assert by_tool == {AIToolID.CLAUDE: EffortLevel.HIGH, AIToolID.CODEX: None}


@pytest.mark.parametrize(
    ("extra", "model", "effort"),
    [
        ([], "claude-opus-5-5", "high"),  # the asker's own tool: its settings carry over
        (["--summarizer-effort", "low"], "claude-opus-5-5", "low"),
        (["--summarizer-tool", "codex"], None, None),  # another tool: its own defaults
        (["--summarizer-tool", "codex", "--summarizer-model", "gpt-x"], "gpt-x", None),
    ],
)
def test_the_summary_uses_the_askers_settings_on_its_tool(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    extra: list[str],
    model: str | None,
    effort: str | None,
) -> None:
    _use_runner(monkeypatch, FakeRunner(CONSULTING))
    calls = _fake_summary(monkeypatch)
    result = _invoke(
        tmp_path,
        "converse",
        "claude",
        "codex",
        "-g",
        "x",
        "--asker-model",
        "claude-opus-5-5",
        "--asker-effort",
        "high",
        "--summary",
        *extra,
    )
    assert result.exit_code == 0, result.output
    (call,) = calls
    assert call["model"] == model
    assert (call["effort"].value if call["effort"] else None) == effort


def test_an_unknown_effort_names_its_flag_and_starts_nothing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake = _use_runner(monkeypatch, FakeRunner(CONSULTING))
    result = _invoke(
        tmp_path, "converse", "claude", "codex", "-g", "x", "--responder-effort", "extreme"
    )
    assert result.exit_code == 1
    assert "Unknown --responder-effort 'extreme'" in " ".join(result.stderr.split())
    assert fake.calls == [] and fake.preflights == []


# ---------------------------------------------------------------------------
# A folder's own hooks are said out loud, on stderr
# ---------------------------------------------------------------------------

HOOK_WARNING = (
    "Cursor will run this folder's own hooks (.cursor/hooks.json) during this "
    "read-only session, and a hook can change files."
)


class _WarnedSessions(FakeRunner):
    """Every session result, and every preflight, carries the hooks warning."""

    def run(self, tool: Any, request: Any, cancel_event: Any, on_event: Any = None) -> Any:
        result = super().run(tool, request, cancel_event, on_event)
        return result.model_copy(update={"warnings": (HOOK_WARNING,)})

    def preflight(self, tool: Any, request: Any) -> Any:
        super().preflight(tool, request)
        return SimpleNamespace(detected_version="1.0.0", restrictions=(), warnings=(HOOK_WARNING,))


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


def test_converse_says_the_hooks_once_next_to_the_tools_and_journals_them(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    out = tmp_path / "out"
    _use_runner(monkeypatch, _WarnedSessions(CONSULTING))
    result = _invoke(tmp_path, "converse", "claude", "codex", "-g", "x", "--output-dir", str(out))
    assert result.exit_code == 0, result.output
    flat = " ".join(result.stderr.split())
    # Both sides warn with the same text; it is said once.
    assert flat.count("own hooks (.cursor/hooks.json)") == 1
    ready = [
        json.loads(line)["data"]
        for line in (out / "events.jsonl").read_text().splitlines()
        if json.loads(line)["type"] == "participant.ready"
    ]
    assert ready and all(item["warnings"] == [HOOK_WARNING] for item in ready)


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
