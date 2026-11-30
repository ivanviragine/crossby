"""Panels: a lead consults several read-only members, by id."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

import pytest

from crossby.models.ai import (
    AIToolID,
    HeadlessEvent,
    HeadlessEventKind,
    HeadlessSessionRequest,
    HeadlessSessionResult,
    HeadlessTerminalStatus,
    RestrictionChannel,
)
from crossby.services.ask import CliBackend, ProjectWorkspace
from crossby.services.converse import StopReason
from crossby.services.depth import DEPTH_ENV
from crossby.services.journal import EventType, Journal, read_journal
from crossby.services.panel import (
    FINAL_NUDGE,
    LINE_REPAIR,
    Dispatch,
    Lead,
    Member,
    PanelSpec,
    ProtocolError,
    parse_dispatch,
    render_member_notice,
    render_notice,
    render_panel_transcript,
    run_panel,
)

IDS = ["cto", "founder", "buyer"]


def _first(spec: PanelSpec, member_id: str, body: str) -> str:
    """What an agent member's first message reads: its notice, then the lead's text."""
    member = next(item for item in spec.members if item.id == member_id)
    return f"{render_member_notice(spec, member)}\n\n{body}"


@pytest.fixture(autouse=True)
def _top_level(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(DEPTH_ENV, raising=False)


# ---------------------------------------------------------------------------
# Grammar
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "dispatch"),
    [
        ("Q?\nNEXT: ASK @founder @cto", Dispatch(False, ("cto", "founder"))),
        ("Q?\nNEXT: ASK @all", Dispatch(False, tuple(IDS))),
        ("Q?\n**NEXT: ASK @buyer**", Dispatch(False, ("buyer",))),
        ("Q?\nnext: ask @CTO, @buyer", Dispatch(False, ("cto", "buyer"))),
        ("Answer.\nNEXT: DONE", Dispatch(True)),
    ],
)
def test_the_lead_addresses_members_on_its_last_line(text: str, dispatch: Dispatch) -> None:
    body, parsed = parse_dispatch(text, IDS)
    assert parsed == dispatch
    assert body == text.splitlines()[0]


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("Q?\nNEXT: ASK @nobody", "no member is named @nobody"),
        ("Q?\nNEXT: ASK @cto @cto", "named twice"),
        ("Q?\nNEXT: ASK @all @cto", "cannot be combined"),
        ("Done.\nNEXT: DONE @cto", "takes no members"),
        ("Q?\nNEXT: ASK", "must name members"),
        ("Q?\nNEXT: ASK cto", "named as `@id`"),
        ("Just a question?", "last line is not"),
        ("", "empty"),
    ],
)
def test_an_invalid_last_line_is_a_protocol_error(text: str, message: str) -> None:
    with pytest.raises(ProtocolError, match=message):
        parse_dispatch(text, IDS)


def test_a_one_member_panel_reads_like_a_consultation() -> None:
    assert parse_dispatch("Q?\nNEXT: ASK", ["solo"]) == ("Q?", Dispatch(False, ("solo",)))
    assert parse_dispatch("No marker", ["solo"]) == ("No marker", Dispatch(False, ("solo",)))


# ---------------------------------------------------------------------------
# Engine
# ---------------------------------------------------------------------------


def _ok(tool: AIToolID, text: str, session: str) -> HeadlessSessionResult:
    status = HeadlessTerminalStatus.SUCCEEDED
    return HeadlessSessionResult(
        tool=tool,
        version="9.9.9",
        status=status,
        events=(
            HeadlessEvent(sequence=1, kind=HeadlessEventKind.TERMINAL, terminal_status=status),
        ),
        final_text=text,
        session_id=session,
        duration_seconds=0.1,
    )


def _failed(tool: AIToolID) -> HeadlessSessionResult:
    status = HeadlessTerminalStatus.FAILED
    return HeadlessSessionResult(
        tool=tool,
        version="9.9.9",
        status=status,
        events=(
            HeadlessEvent(sequence=1, kind=HeadlessEventKind.TERMINAL, terminal_status=status),
        ),
        duration_seconds=0.1,
    )


class PanelRunner:
    """Replies per participant folder; records every request and overlap."""

    def __init__(self, script: dict[str, list[str | None]], *, delay: float = 0.0) -> None:
        self.script = {key: list(value) for key, value in script.items()}
        self.requests: dict[str, list[HeadlessSessionRequest]] = {key: [] for key in script}
        self.delay = delay
        self.active = 0
        self.most_active = 0
        self.lock = threading.Lock()
        self.preflights: list[HeadlessSessionRequest] = []

    def preflight(self, tool: AIToolID, request: HeadlessSessionRequest) -> None:
        self.preflights.append(request)

    def run(
        self,
        tool: AIToolID,
        request: HeadlessSessionRequest,
        cancel_event: threading.Event,
        on_event: Any = None,
    ) -> HeadlessSessionResult:
        who = request.working_dir.name
        with self.lock:
            self.requests[who].append(request)
            self.active += 1
            self.most_active = max(self.most_active, self.active)
            reply = self.script[who].pop(0)
        try:
            time.sleep(self.delay)
        finally:
            with self.lock:
                self.active -= 1
        if reply is None:
            return _failed(tool)
        return _ok(tool, reply, request.resume_id or f"{who}-session")


def _spec(tmp_path: Path, **updates: Any) -> PanelSpec:
    folders = {}
    for name in ["lead", *IDS]:
        folders[name] = tmp_path / name
        folders[name].mkdir(exist_ok=True)
    values: dict[str, Any] = {
        "goal": "Would this pricing page convert?",
        "lead": Lead(backend=CliBackend(tool="claude"), folder=folders["lead"]),
        "members": tuple(
            Member(
                id=name,
                name=name.upper(),
                backend=CliBackend(tool="codex"),
                workspace=ProjectWorkspace(path=folders[name]),
            )
            for name in IDS
        ),
    }
    values.update(updates)
    return PanelSpec(**values)


def test_a_private_panel_relays_addressed_messages_in_roster_order(tmp_path: Path) -> None:
    runner = PanelRunner(
        {
            "lead": ["Price?\nNEXT: ASK @founder @cto", "Verdict: no.\nNEXT: DONE"],
            "cto": ["Too high."],
            "founder": ["Fine."],
            "buyer": [],
        }
    )
    spec = _spec(tmp_path)
    result = run_panel(spec, runner=runner)

    assert result.answered
    assert result.final_answer == "Verdict: no."
    assert [turn.sender for turn in result.turns] == ["lead", "cto", "founder", "lead"]
    # Members get the lead's message exactly, after their notice, read-only;
    # the buyer is not asked.
    assert [r.prompt for r in runner.requests["cto"]] == [_first(spec, "cto", "Price?")]
    assert all(r.read_only for r in runner.requests["cto"] + runner.requests["founder"])
    assert runner.requests["buyer"] == []
    lead_second = runner.requests["lead"][1]
    assert lead_second.prompt == "@cto:\nToo high.\n\n@founder:\nFine."
    assert lead_second.resume_id == "lead-session"
    assert not lead_second.read_only
    # The lead's opening names the roster and the limit.
    opening = runner.requests["lead"][0].prompt
    assert opening.startswith("Goal: Would this pricing page convert?")
    assert "@cto (CTO), @founder (FOUNDER), @buyer (BUYER)" in opening
    assert result.sessions["cto"] == "cto-session"


def test_members_resume_and_a_shared_panel_queues_missed_replies(tmp_path: Path) -> None:
    runner = PanelRunner(
        {
            "lead": [
                "First?\nNEXT: ASK @cto @founder",
                "And you, CTO?\nNEXT: ASK @cto",
                "Done.\nNEXT: DONE",
            ],
            "cto": ["A1", "A2"],
            "founder": ["B1"],
            "buyer": [],
        }
    )
    result = run_panel(_spec(tmp_path, visibility="shared"), runner=runner)

    assert result.answered
    second = runner.requests["cto"][1]
    assert second.resume_id == "cto-session"
    # The founder's reply, which the CTO had not seen, comes first, labeled.
    assert second.prompt == "@founder:\nB1\n\n@lead:\nAnd you, CTO?"


def test_a_private_member_sees_only_what_is_addressed_to_it(tmp_path: Path) -> None:
    runner = PanelRunner(
        {
            "lead": ["First?\nNEXT: ASK @all", "Again?\nNEXT: ASK @cto", "Done.\nNEXT: DONE"],
            "cto": ["A1", "A2"],
            "founder": ["B1"],
            "buyer": ["C1"],
        }
    )
    run_panel(_spec(tmp_path), runner=runner)
    assert runner.requests["cto"][1].prompt == "Again?"


def test_a_failed_member_is_a_note_and_all_failing_stops_the_panel(tmp_path: Path) -> None:
    runner = PanelRunner(
        {
            "lead": ["Q?\nNEXT: ASK @cto @founder", "Q2?\nNEXT: ASK @founder", "x\nNEXT: DONE"],
            "cto": ["Yes."],
            "founder": [None, None],
            "buyer": [],
        }
    )
    result = run_panel(_spec(tmp_path), runner=runner)

    note = runner.requests["lead"][1].prompt
    assert note.startswith(
        "@cto:\nYes.\n\n@founder (no answer: the session ended with status failed"
    )
    assert result.stop_reason is StopReason.FAILED
    assert "every member addressed in message 2 failed" in (result.error or "")
    assert [member for _dispatch, member, _reason in result.member_failures] == [
        "founder",
        "founder",
    ]


def test_a_protocol_error_twice_sends_nothing(tmp_path: Path) -> None:
    runner = PanelRunner(
        {"lead": ["Q?\nNEXT: ASK @ceo", "NEXT: ASK @ceo"], "cto": [], "founder": [], "buyer": []}
    )
    result = run_panel(_spec(tmp_path), runner=runner)
    assert result.stop_reason is StopReason.FAILED
    assert result.error == (
        "lead turn 1: no member is named @ceo; asked again in turn 2: no member is named "
        "@ceo; nothing was sent"
    )
    assert all(not runner.requests[name] for name in IDS)


def test_a_final_answer_without_its_last_line_is_mended_and_kept_as_written(
    tmp_path: Path,
) -> None:
    from crossby.services.panel import result_from_journal

    report = "# Final report\n\nShip it.\n\n- Questions for the founder"
    runner = PanelRunner(
        {
            "lead": [
                "Q?\nNEXT: ASK @cto",
                report,
                # Only the line is read, though the report is written out again.
                f"{report}\n\nNEXT: DONE",
            ],
            "cto": ["Yes."],
            "founder": [],
            "buyer": [],
        }
    )
    spec = _spec(tmp_path)
    journal = Journal("p")
    result = run_panel(spec, runner=runner, journal=journal)

    assert result.answered
    assert result.final_answer == report
    mend = runner.requests["lead"][2]
    assert mend.resume_id == "lead-session"
    assert mend.prompt == LINE_REPAIR.format(
        problem="the last line is not `NEXT: ASK @id …` or `NEXT: DONE`"
    )
    assert result_from_journal(spec, journal.events).final_answer == report
    events = journal.events
    lead_turns = [
        e.data["turn"]
        for e in events
        if e.type is EventType.TURN_FINISHED and e.data["participant"] == "lead"
    ]
    committed = [e.data for e in events if e.type is EventType.MESSAGE_COMMITTED]
    assert lead_turns == [1, 3, 4]
    # The reply is committed under the turn that wrote it.
    assert (committed[-1]["turn"], committed[-1]["done"]) == (3, True)


def test_a_mended_line_sends_the_reply_as_written(tmp_path: Path) -> None:
    runner = PanelRunner(
        {
            "lead": [
                "Price?\nNEXT: ASK @ceo",
                "Sure, here it is:\nNEXT: ASK @founder",
                "Verdict.\nNEXT: DONE",
            ],
            "cto": [],
            "founder": ["Fine."],
            "buyer": [],
        }
    )
    spec = _spec(tmp_path)
    result = run_panel(spec, runner=runner)

    assert result.answered
    # The wrong line is dropped and the reply goes to the member the line names.
    assert [r.prompt for r in runner.requests["founder"]] == [_first(spec, "founder", "Price?")]
    assert [turn.text for turn in result.turns] == ["Price?", "Fine.", "Verdict."]


def test_a_mend_with_no_line_stops_the_panel(tmp_path: Path) -> None:
    runner = PanelRunner(
        {"lead": ["Q?", "I meant to ask the CTO."], "cto": [], "founder": [], "buyer": []}
    )
    result = run_panel(_spec(tmp_path), runner=runner)
    assert result.stop_reason is StopReason.FAILED
    assert "asked again in turn 2: the last line is not" in (result.error or "")
    assert all(not runner.requests[name] for name in IDS)


def test_max_rounds_counts_dispatches_plus_one_final_turn(tmp_path: Path) -> None:
    runner = PanelRunner(
        {
            "lead": ["Q1\nNEXT: ASK @cto", "Q2\nNEXT: ASK @cto", "Q3\nNEXT: ASK @cto"],
            "cto": ["A1", "A2"],
            "founder": [],
            "buyer": [],
        }
    )
    result = run_panel(_spec(tmp_path, max_rounds=2), runner=runner)
    assert result.stop_reason is StopReason.ROUND_LIMIT
    # Two were sent; the third was the final turn, which ended the panel.
    assert result.dispatches == 2
    assert runner.requests["lead"][2].prompt.endswith(FINAL_NUDGE.format(max_rounds=2))


@pytest.mark.parametrize(("concurrency", "expected"), [(1, 1), (3, 3)])
def test_concurrency_caps_parallel_members(tmp_path: Path, concurrency: int, expected: int) -> None:
    runner = PanelRunner(
        {
            "lead": ["Q\nNEXT: ASK @all", "x\nNEXT: DONE"],
            "cto": ["a"],
            "founder": ["b"],
            "buyer": ["c"],
        },
        delay=0.2,
    )
    run_panel(_spec(tmp_path, concurrency=concurrency), runner=runner)
    assert runner.most_active == expected


def test_instructions_and_requirements_reach_members_only(tmp_path: Path) -> None:
    spec = _spec(tmp_path, require_blocked=frozenset({RestrictionChannel.FILE_EDITS}))
    members = (
        spec.members[0].model_copy(
            update={
                "workspace": ProjectWorkspace(path=tmp_path / "cto", instructions="You are a CTO.")
            }
        ),
        *spec.members[1:],
    )
    runner = PanelRunner(
        {
            "lead": ["Q\nNEXT: ASK @cto", "x\nNEXT: DONE"],
            "cto": ["a"],
            "founder": [],
            "buyer": [],
        }
    )
    with_members = spec.model_copy(update={"members": members})
    run_panel(with_members, runner=runner)
    cto = runner.requests["cto"][0]
    notice = _first(with_members, "cto", "Q")
    assert cto.prompt == f"<instructions>\nYou are a CTO.\n</instructions>\n\n{notice}"
    assert cto.require_blocked == frozenset({RestrictionChannel.FILE_EDITS})
    assert runner.requests["lead"][0].require_blocked == frozenset()


def test_the_panel_is_journaled_with_participant_ids(tmp_path: Path) -> None:
    runner = PanelRunner(
        {
            "lead": ["Q\nNEXT: ASK @cto @buyer", "x\nNEXT: DONE"],
            "cto": ["a"],
            "founder": [],
            "buyer": ["c"],
        }
    )
    journal = Journal("panel-1")
    result = run_panel(_spec(tmp_path), runner=runner, journal=journal)
    types = [event.type for event in journal.events]
    assert types[0] is EventType.CONVERSATION_STARTED
    assert journal.events[0].data["kind"] == "panel"
    assert types[-1] is EventType.CONVERSATION_FINISHED
    committed = [e.data for e in journal.events if e.type is EventType.MESSAGE_COMMITTED]
    assert [(item["participant"], item["recipients"]) for item in committed] == [
        ("lead", ["cto", "buyer"]),
        ("cto", ["lead"]),
        ("buyer", ["lead"]),
        ("lead", []),
    ]
    ready = [e.data["participant"] for e in journal.events if e.type is EventType.PARTICIPANT_READY]
    assert ready == ["lead", *IDS]
    transcript = render_panel_transcript(result)
    assert "## Turn 1 · lead (claude) → @cto @buyer" in transcript
    assert "## Turn 2 · @cto → lead" in transcript


def test_a_preflight_warning_reaches_the_participants_ready_event(tmp_path: Path) -> None:
    from types import SimpleNamespace

    class Warned(PanelRunner):
        def preflight(self, tool: AIToolID, request: HeadlessSessionRequest) -> Any:
            super().preflight(tool, request)
            return SimpleNamespace(
                detected_version="1.0.0", restrictions=(), warnings=("hooks will run",)
            )

    runner = Warned(
        {
            "lead": ["Q\nNEXT: ASK @cto", "x\nNEXT: DONE"],
            "cto": ["a"],
            "founder": [],
            "buyer": [],
        }
    )
    journal = Journal("panel-warned")
    run_panel(_spec(tmp_path), runner=runner, journal=journal)
    ready = [e.data for e in journal.events if e.type is EventType.PARTICIPANT_READY]
    assert ready
    assert all(item["warnings"] == ["hooks will run"] for item in ready)
    # A runner that reports nothing (as FakeRunner does) journals an empty list.
    quiet = Journal("panel-quiet")
    run_panel(
        _spec(tmp_path),
        runner=PanelRunner(
            {
                "lead": ["Q\nNEXT: ASK @cto", "x\nNEXT: DONE"],
                "cto": ["a"],
                "founder": [],
                "buyer": [],
            }
        ),
        journal=quiet,
    )
    assert all(
        e.data["warnings"] == [] for e in quiet.events if e.type is EventType.PARTICIPANT_READY
    )


def test_the_notice_wording_is_replaceable_but_not_the_grammar(tmp_path: Path) -> None:
    spec = _spec(tmp_path, protocol_notice="{goal} | {roster} | {count} | {max_rounds}")
    assert render_notice(spec) == (
        "Would this pricing page convert? | @cto (CTO), @founder (FOUNDER), @buyer (BUYER) | 3 | 5"
    )


@pytest.mark.parametrize(
    "updates",
    [
        {"members": ()},
        {"goal": " "},
    ],
)
def test_invalid_panels_are_refused(tmp_path: Path, updates: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        _spec(tmp_path, **updates)


def test_member_ids_are_addressable(tmp_path: Path) -> None:
    for bad in ("all", "lead", "CTO", "a b", "@x", ""):
        with pytest.raises(ValueError):
            Member(
                id=bad, backend=CliBackend(tool="codex"), workspace=ProjectWorkspace(path=tmp_path)
            )
    duplicate = Member(
        id="x", backend=CliBackend(tool="codex"), workspace=ProjectWorkspace(path=tmp_path)
    )
    with pytest.raises(ValueError, match="unique"):
        _spec(tmp_path, members=(duplicate, duplicate))


def test_turn_numbers_match_their_events_when_a_member_fails(tmp_path: Path) -> None:
    runner = PanelRunner(
        {
            "lead": ["Q\nNEXT: ASK @cto @founder", "x\nNEXT: DONE"],
            "cto": [None],
            "founder": ["F"],
            "buyer": [],
        }
    )
    journal = Journal("p")
    result = run_panel(_spec(tmp_path), runner=runner, journal=journal)
    assert [(turn.number, turn.sender) for turn in result.turns] == [
        (1, "lead"),
        (3, "founder"),
        (4, "lead"),
    ]
    started = {
        (e.data["turn"], e.data["participant"])
        for e in journal.events
        if e.type is EventType.TURN_STARTED
    }
    committed = {
        (e.data["turn"], e.data["participant"])
        for e in journal.events
        if e.type is EventType.MESSAGE_COMMITTED
    }
    assert committed <= started
    assert (2, "cto") in started and (2, "cto") not in committed


def test_a_drifted_persona_folder_stops_the_panel_before_anyone_starts(tmp_path: Path) -> None:
    from crossby.services.workspaces import OwnedWorkspaceSpec, provision

    owned = provision(
        OwnedWorkspaceSpec(path=tmp_path / "persona", tool="codex", instructions="You are a CTO.")
    )
    (owned.path / "AGENTS.md").write_text("Someone else.")
    spec = _spec(tmp_path)
    members = (spec.members[0].model_copy(update={"workspace": owned}), *spec.members[1:])
    runner = PanelRunner({"lead": [], "cto": [], "founder": [], "buyer": [], "persona": []})
    result = run_panel(spec.model_copy(update={"members": members}), runner=runner)
    assert result.stop_reason is StopReason.FAILED
    assert "@cto's persona folder changed since it was provisioned: AGENTS.md" in (
        result.error or ""
    )
    assert runner.preflights == []
    assert all(not calls for calls in runner.requests.values())


def test_a_persona_members_mcp_servers_go_with_every_one_of_its_turns(tmp_path: Path) -> None:
    from crossby.models.config import MCPServerConfig
    from crossby.services.workspaces import OwnedWorkspaceSpec, provision

    owned = provision(
        OwnedWorkspaceSpec(
            path=tmp_path / "persona",
            tool="codex",
            instructions="You are a CTO.",
            mcp_servers={"docs": MCPServerConfig(command="npx", args=["-y", "docs-server"])},
        )
    )
    spec = _spec(tmp_path)
    members = (spec.members[0].model_copy(update={"workspace": owned}), *spec.members[1:])
    runner = PanelRunner(
        {
            "lead": ["One?\nNEXT: ASK @cto @founder", "Two?\nNEXT: ASK @cto", "Done.\nNEXT: DONE"],
            "persona": ["A.", "B."],
            "founder": ["C."],
            "buyer": [],
            "cto": [],
        }
    )
    result = run_panel(spec.model_copy(update={"members": members}), runner=runner)

    assert result.answered
    # The first turn and the resumed one both carry them, as an ask does.
    first, resumed = runner.requests["persona"]
    assert resumed.resume_id == "persona-session"
    for request in (first, resumed):
        assert request.mcp_servers["docs"]["command"] == "npx"
    # So does the check before anyone starts, which is what refuses a tool or
    # a build that cannot take them.
    [probe] = [item for item in runner.preflights if item.working_dir == owned.path]
    assert set(probe.mcp_servers) == {"docs"}
    # Nobody else gets them: not the lead, not a member in a plain folder.
    assert all(not r.mcp_servers for r in runner.requests["lead"] + runner.requests["founder"])


def test_replies_survive_a_member_queued_past_the_deadline(tmp_path: Path) -> None:
    from crossby.services import panel as panel_service

    clock = [0.0]
    runner = PanelRunner(
        {
            "lead": ["Q\nNEXT: ASK @cto @founder", "x\nNEXT: DONE"],
            "cto": ["first"],
            "founder": ["never"],
            "buyer": [],
        }
    )
    real_run = runner.run

    def run_and_age(tool: Any, request: Any, cancel: Any, on_event: Any = None) -> Any:
        result = real_run(tool, request, cancel, on_event)
        if request.working_dir.name == "cto":
            clock[0] += 10_000  # the queued founder now starts past the deadline
        return result

    runner.run = run_and_age  # type: ignore[method-assign]
    spec = _spec(tmp_path, concurrency=1, timeout_seconds=100)
    result = panel_service.run_panel(spec, runner=runner, clock=lambda: clock[0])
    assert [turn.sender for turn in result.turns][:2] == ["lead", "cto"]
    assert result.turns[1].text == "first"
    assert runner.requests["founder"] == []
    assert result.stop_reason is StopReason.TIMEOUT


def test_the_api_never_appends_a_second_panel_to_a_journal(tmp_path: Path) -> None:
    from crossby.api import panel as run_api_panel
    from crossby.services.panel import PanelError

    events = tmp_path / "events.jsonl"
    events.write_text('{"seq": 1}\n')
    with pytest.raises(PanelError, match="already holds a journal"):
        run_api_panel(_spec(tmp_path), events_path=events)
    assert events.read_text() == '{"seq": 1}\n'


class _SlowFounder(PanelRunner):
    """The founder's turn runs until it is cancelled."""

    def run(
        self,
        tool: AIToolID,
        request: HeadlessSessionRequest,
        cancel_event: threading.Event,
        on_event: Any = None,
    ) -> HeadlessSessionResult:
        if request.working_dir.name == "founder":
            with self.lock:
                self.requests["founder"].append(request)
            cancel_event.wait(5)
            return _failed(tool)
        return super().run(tool, request, cancel_event, on_event)


@pytest.mark.parametrize("concurrency", [3, 1])
def test_ctrl_c_mid_dispatch_keeps_the_replies_that_came_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, concurrency: int
) -> None:
    from concurrent.futures import wait as real_wait

    from crossby.services import panel as panel_service

    def interrupt_once_one_answered(fs: Any, timeout: Any = None, return_when: Any = None) -> Any:
        done, pending = real_wait(fs, timeout=timeout, return_when=return_when)
        if done and pending:
            raise KeyboardInterrupt  # the cto's reply is done but not yet collected
        return done, pending

    monkeypatch.setattr(panel_service, "wait", interrupt_once_one_answered)
    runner = _SlowFounder(
        {"lead": ["Q?\nNEXT: ASK @all"], "cto": ["first"], "founder": [], "buyer": ["third"]}
    )
    journal = Journal("p")
    result = panel_service.run_panel(
        _spec(tmp_path, concurrency=concurrency), runner=runner, journal=journal
    )
    journal.close()

    assert result.stop_reason is StopReason.INTERRUPTED
    committed = {
        event.data["participant"]: event.data["text"]
        for event in journal.events
        if event.type is EventType.MESSAGE_COMMITTED
    }
    assert committed["cto"] == "first"
    assert [turn.sender for turn in result.turns][:2] == ["lead", "cto"]
    failed = {member: reason for _dispatch, member, reason in result.member_failures}
    assert "founder" in failed
    if concurrency == 1:
        # The buyer was still queued behind the founder: it never started.
        assert runner.requests["buyer"] == []
        assert failed["buyer"] == "interrupted before it started"


def test_members_cut_off_by_the_panel_deadline_end_it_as_a_timeout(tmp_path: Path) -> None:
    from crossby.services import panel as panel_service

    clock = [0.0]
    runner = PanelRunner(
        {"lead": ["Q?\nNEXT: ASK @all"], "cto": [None], "founder": ["late"], "buyer": ["late"]}
    )
    real_run = runner.run

    def run_and_age(tool: Any, request: Any, cancel: Any, on_event: Any = None) -> Any:
        result = real_run(tool, request, cancel, on_event)
        if request.working_dir.name == "cto":
            clock[0] += 10_000  # the cto's turn used up the panel's time
        return result

    runner.run = run_and_age  # type: ignore[method-assign]
    spec = _spec(tmp_path, concurrency=1, timeout_seconds=100)
    result = panel_service.run_panel(spec, runner=runner, clock=lambda: clock[0])
    assert result.stop_reason is StopReason.TIMEOUT
    assert result.exit_code == 2
    assert "time limit" in (result.error or "")
    assert runner.requests["founder"] == runner.requests["buyer"] == []


def test_members_that_all_fail_in_time_end_it_as_failed(tmp_path: Path) -> None:
    from crossby.services import panel as panel_service

    runner = PanelRunner(
        {"lead": ["Q?\nNEXT: ASK @all"], "cto": [None], "founder": [None], "buyer": [None]}
    )
    result = panel_service.run_panel(_spec(tmp_path), runner=runner)
    assert result.stop_reason is StopReason.FAILED
    assert "every member addressed in message 1 failed" in (result.error or "")


def test_the_api_reports_a_journal_it_could_not_save(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from crossby.api import panel as run_api_panel
    from crossby.services import journal as journal_module
    from crossby.services import panel as panel_service

    runner = PanelRunner(
        {"lead": ["Q?\nNEXT: ASK @cto", "ok\nNEXT: DONE"], "cto": ["a"], "founder": [], "buyer": []}
    )
    monkeypatch.setattr(panel_service, "HeadlessTurnRunner", lambda: runner)

    def disk_full(fd: int, data: bytes) -> None:
        raise OSError(28, "No space left on device")

    def broken_ui(_event: Any) -> None:
        raise RuntimeError("the UI went away")

    monkeypatch.setattr(journal_module, "_write_all", disk_full)
    result = run_api_panel(
        _spec(tmp_path), events_path=tmp_path / "events.jsonl", on_event=broken_ui
    )
    assert result.answered
    assert result.journal_error is not None and "No space left" in result.journal_error
    assert len(result.sink_errors) == 1 and "the UI went away" in result.sink_errors[0]


def test_the_api_reports_no_journal_error_when_all_was_saved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from crossby.api import panel as run_api_panel
    from crossby.services import panel as panel_service

    runner = PanelRunner(
        {"lead": ["Q?\nNEXT: ASK @cto", "ok\nNEXT: DONE"], "cto": ["a"], "founder": [], "buyer": []}
    )
    monkeypatch.setattr(panel_service, "HeadlessTurnRunner", lambda: runner)
    with pytest.warns(
        DeprecationWarning, match=r"crossby\.api\.panel.*comitia\.api\.panel"
    ) as seen:
        result = run_api_panel(_spec(tmp_path), events_path=tmp_path / "events.jsonl")
    assert seen[0].filename == __file__
    assert result.answered
    assert result.journal_error is None and result.sink_errors == ()


# ---------------------------------------------------------------------------
# Human seats
# ---------------------------------------------------------------------------

from crossby.services.panel import HumanBackend, HumanInput, HumanReply, InputRequest  # noqa: E402


def _with_human_member(tmp_path: Path) -> PanelSpec:
    spec = _spec(tmp_path)
    return spec.model_copy(
        update={
            "members": (
                spec.members[0],
                Member(id="dana", name="Dana", backend=HumanBackend()),
            )
        }
    )


def test_a_person_answers_when_addressed(tmp_path: Path) -> None:
    asked: list[InputRequest] = []

    def respond(request: InputRequest) -> HumanReply:
        asked.append(request)
        return HumanReply("I'd pay 20 a month.")

    runner = PanelRunner(
        {
            "lead": ["Price?\nNEXT: ASK @all", "x\nNEXT: DONE"],
            "cto": ["Too high."],
            "founder": [],
            "buyer": [],
        }
    )
    journal = Journal("p")
    result = run_panel(
        _with_human_member(tmp_path), runner=runner, journal=journal, inputs=HumanInput(respond)
    )
    assert result.answered
    assert [(r.participant, r.kind, r.message) for r in asked] == [("dana", "member", "Price?")]
    assert runner.requests["lead"][1].prompt == "@cto:\nToo high.\n\n@dana:\nI'd pay 20 a month."
    # No preflight for a person, and no folder.
    assert len(runner.preflights) == 2
    types = [e.type for e in journal.events]
    assert EventType.INPUT_REQUESTED in types and EventType.INPUT_RESOLVED in types
    resolved = next(e for e in journal.events if e.type is EventType.INPUT_RESOLVED)
    assert resolved.data["status"] == "answered"


def test_a_person_who_does_not_reply_is_a_failure_note(tmp_path: Path) -> None:
    runner = PanelRunner(
        {"lead": ["Q\nNEXT: ASK @all", "x\nNEXT: DONE"], "cto": ["a"], "founder": [], "buyer": []}
    )
    spec = _with_human_member(tmp_path).model_copy(update={"human_timeout_seconds": 0.3})
    result = run_panel(spec, runner=runner, inputs=HumanInput())
    assert result.answered
    assert "@dana (no answer: no reply within 0.3s)" in runner.requests["lead"][1].prompt


def test_a_ui_submits_replies_to_open_requests(tmp_path: Path) -> None:
    inputs = HumanInput()
    runner = PanelRunner(
        {"lead": ["Q\nNEXT: ASK @dana", "x\nNEXT: DONE"], "cto": [], "founder": [], "buyer": []}
    )
    outcome: dict[str, Any] = {}
    thread = threading.Thread(
        target=lambda: outcome.setdefault(
            "result", run_panel(_with_human_member(tmp_path), runner=runner, inputs=inputs)
        )
    )
    thread.start()
    deadline = time.monotonic() + 5
    while not inputs.pending() and time.monotonic() < deadline:
        time.sleep(0.02)
    (request,) = inputs.pending()
    with pytest.raises(KeyError):
        inputs.submit("not-a-request", "x")
    inputs.submit(request.request_id, "From the UI.")
    thread.join(5)
    assert outcome["result"].answered
    assert runner.requests["lead"][1].prompt == "@dana:\nFrom the UI."


def test_a_person_can_lead_with_typed_actions(tmp_path: Path) -> None:
    replies = iter(
        [
            HumanReply("What would you pay?", recipients=("@founder", "cto")),
            HumanReply("Thanks, that settles it.", done=True),
        ]
    )
    seen: list[str | None] = []

    def respond(request: InputRequest) -> HumanReply:
        seen.append(request.message)
        return next(replies)

    runner = PanelRunner({"cto": ["30"], "founder": ["10"], "buyer": []})
    spec = _spec(tmp_path).model_copy(update={"lead": Lead(backend=HumanBackend())})
    result = run_panel(spec, runner=runner, inputs=HumanInput(respond))
    assert result.answered
    assert result.final_answer == "Thanks, that settles it."
    # Members get the person's text exactly; the lead sees their replies next.
    assert runner.requests["cto"][0].prompt == _first(spec, "cto", "What would you pay?")
    assert seen == [None, "@cto:\n30\n\n@founder:\n10"]
    assert len(runner.preflights) == 3  # members only


def test_a_person_leading_must_name_real_members(tmp_path: Path) -> None:
    spec = _spec(tmp_path).model_copy(update={"lead": Lead(backend=HumanBackend())})
    runner = PanelRunner({"cto": [], "founder": [], "buyer": []})
    result = run_panel(
        spec, runner=runner, inputs=HumanInput(lambda _r: HumanReply("Q", recipients=("@ceo",)))
    )
    assert result.stop_reason is StopReason.FAILED
    assert "no member is named @ceo; nothing was sent" in (result.error or "")


def test_a_human_seat_needs_an_input(tmp_path: Path) -> None:
    from crossby.services.panel import PanelError

    with pytest.raises(PanelError, match="HumanInput"):
        run_panel(_with_human_member(tmp_path), runner=PanelRunner({}))
    with pytest.raises(ValueError, match="no folder"):
        Member(id="x", backend=HumanBackend(), workspace=ProjectWorkspace(path=tmp_path))


def test_a_ui_answering_the_event_immediately_never_races(tmp_path: Path) -> None:
    inputs = HumanInput()

    def answer_at_once(event: Any) -> None:
        if event.type is EventType.INPUT_REQUESTED:
            inputs.submit(event.data["request_id"], "Instant.")

    runner = PanelRunner(
        {"lead": ["Q\nNEXT: ASK @dana", "x\nNEXT: DONE"], "cto": [], "founder": [], "buyer": []}
    )
    journal = Journal("p", sinks=[answer_at_once])
    result = run_panel(_with_human_member(tmp_path), runner=runner, journal=journal, inputs=inputs)
    journal.close()
    assert result.answered
    assert journal.sink_errors == []
    assert runner.requests["lead"][1].prompt == "@dana:\nInstant."


def test_a_synchronous_responder_is_bound_by_the_timeout(tmp_path: Path) -> None:
    release = threading.Event()

    def slow(_request: InputRequest) -> HumanReply:
        release.wait(5)
        return HumanReply("too late")

    runner = PanelRunner(
        {"lead": ["Q\nNEXT: ASK @all", "x\nNEXT: DONE"], "cto": ["a"], "founder": [], "buyer": []}
    )
    spec = _with_human_member(tmp_path).model_copy(update={"human_timeout_seconds": 0.3})
    started = time.monotonic()
    result = run_panel(spec, runner=runner, inputs=HumanInput(slow))
    release.set()
    assert result.answered
    assert time.monotonic() - started < 4
    assert "@dana (no answer: no reply within 0.3s)" in runner.requests["lead"][1].prompt


def test_ctrl_c_during_a_human_leads_turn_stops_its_responder(tmp_path: Path) -> None:
    import _thread

    stopped = threading.Event()

    def waits_for_its_turn_to_end(request: InputRequest) -> HumanReply | None:
        _thread.interrupt_main()  # the person presses Ctrl-C while being asked
        if request.expired.wait(5):
            stopped.set()
        return None

    spec = _spec(tmp_path).model_copy(update={"lead": Lead(backend=HumanBackend())})
    runner = PanelRunner({"cto": [], "founder": [], "buyer": []})
    result = run_panel(spec, runner=runner, inputs=HumanInput(waits_for_its_turn_to_end))
    assert result.stop_reason is StopReason.INTERRUPTED
    assert stopped.wait(2), "the responder never learned its request ended"


@pytest.mark.parametrize(
    ("used_up", "reason", "exit_code"),
    [(True, StopReason.TIMEOUT, 2), (False, StopReason.FAILED, 1)],
)
def test_a_silent_human_lead_ends_the_panel_by_whichever_limit_ran_out(
    tmp_path: Path, used_up: bool, reason: StopReason, exit_code: int
) -> None:
    clock = [0.0]

    def silent(_request: InputRequest) -> HumanReply | None:
        if used_up:
            clock[0] += 10_000  # the wait outlasted the panel's own time
        return None

    spec = _spec(tmp_path).model_copy(
        update={"lead": Lead(backend=HumanBackend()), "timeout_seconds": 100}
    )
    runner = PanelRunner({"cto": [], "founder": [], "buyer": []})
    result = run_panel(spec, runner=runner, inputs=HumanInput(silent), clock=lambda: clock[0])
    assert result.stop_reason is reason
    assert result.exit_code == exit_code


def test_a_member_learns_its_own_id_once_per_session(tmp_path: Path) -> None:
    runner = PanelRunner(
        {
            "lead": [
                "@cto: price? @founder: market?\nNEXT: ASK @all",
                "More?\nNEXT: ASK @cto",
                "ok\nNEXT: DONE",
            ],
            "cto": ["$20", "No."],
            "founder": ["Big."],
            "buyer": ["?"],
        }
    )
    spec = _spec(tmp_path)
    run_panel(spec, runner=runner)
    first, second = (request.prompt for request in runner.requests["cto"])
    assert first.startswith(
        "You are @cto (CTO) on a panel whose members are @cto, @founder and @buyer."
    )
    assert "answer what is asked of @cto" in first
    assert second == "More?"  # the resumed session already knows
    # A person's seat is never sent the notice: their prompt names them.
    human = _with_human_member(tmp_path)
    seen: list[str | None] = []

    def respond(request: InputRequest) -> HumanReply:
        seen.append(request.message)
        return HumanReply("Teal.")

    runner = PanelRunner(
        {
            "lead": ["Color?\nNEXT: ASK @dana", "x\nNEXT: DONE"],
            "cto": [],
            "founder": [],
            "buyer": [],
        }
    )
    run_panel(human, runner=runner, inputs=HumanInput(respond))
    assert seen == ["Color?"]


# ---------------------------------------------------------------------------
# A read-only lead, cancel, and continuing a stopped panel
# ---------------------------------------------------------------------------


def test_a_read_only_lead_runs_like_a_member(tmp_path: Path) -> None:
    spec = _spec(tmp_path, require_blocked=frozenset({RestrictionChannel.FILE_EDITS}))
    spec = spec.model_copy(update={"lead": spec.lead.model_copy(update={"read_only": True})})
    runner = PanelRunner(
        {"lead": ["Q\nNEXT: ASK @cto", "x\nNEXT: DONE"], "cto": ["a"], "founder": [], "buyer": []}
    )
    journal = Journal("p")
    run_panel(spec, runner=runner, journal=journal)

    assert all(r.read_only for r in runner.requests["lead"])
    assert runner.requests["lead"][0].require_blocked == frozenset({RestrictionChannel.FILE_EDITS})
    lead_probe = next(p for p in runner.preflights if p.working_dir.name == "lead")
    assert lead_probe.read_only
    roster = journal.events[0].data["participants"]
    assert roster[0] == {**roster[0], "participant": "lead", "read_only": True}


def test_a_person_leading_cannot_be_read_only() -> None:
    from crossby.services.panel import HumanBackend

    with pytest.raises(ValueError, match="no session to make read-only"):
        Lead(backend=HumanBackend(), read_only=True)


def test_cancel_before_the_start_runs_nothing(tmp_path: Path) -> None:
    runner = PanelRunner({"lead": ["Q\nNEXT: ASK @cto"], "cto": [], "founder": [], "buyer": []})
    cancel = threading.Event()
    cancel.set()
    result = run_panel(_spec(tmp_path), runner=runner, cancel=cancel)

    assert result.stop_reason is StopReason.INTERRUPTED
    assert result.error == "the panel was cancelled"
    assert runner.requests["lead"] == []


class _CancelOnFounder(PanelRunner):
    """The founder's turn sets the panel's cancel and then ends cancelled."""

    def __init__(self, script: dict[str, list[str | None]], cancel: threading.Event) -> None:
        super().__init__(script)
        self.cancel = cancel

    def run(
        self,
        tool: AIToolID,
        request: HeadlessSessionRequest,
        cancel_event: threading.Event,
        on_event: Any = None,
    ) -> HeadlessSessionResult:
        if request.working_dir.name == "founder" and not self.cancel.is_set():
            with self.lock:
                self.requests["founder"].append(request)
            self.cancel.set()
            assert cancel_event.is_set()  # the panel's own event is the caller's
            status = HeadlessTerminalStatus.CANCELLED
            return HeadlessSessionResult(
                tool=tool,
                version="9.9.9",
                status=status,
                events=(
                    HeadlessEvent(
                        sequence=1, kind=HeadlessEventKind.TERMINAL, terminal_status=status
                    ),
                ),
                duration_seconds=0.1,
            )
        return super().run(tool, request, cancel_event, on_event)


def _stopped_mid_dispatch(tmp_path: Path, **updates: Any) -> tuple[PanelSpec, Path]:
    """A panel cancelled while the founder answers; the CTO's reply is in."""
    spec = _spec(tmp_path, concurrency=1, **updates)
    cancel = threading.Event()
    runner = _CancelOnFounder(
        {
            "lead": ["Q?\nNEXT: ASK @cto @founder"],
            "cto": ["CTO says."],
            "founder": [],
            "buyer": [],
        },
        cancel,
    )
    path = tmp_path / "events.jsonl"
    journal = Journal("p", path=path)
    result = run_panel(spec, runner=runner, journal=journal, cancel=cancel)
    journal.close()

    assert result.stop_reason is StopReason.INTERRUPTED
    assert [turn.sender for turn in result.turns] == ["lead", "cto"]
    # Stopped, not failed: the founder is asked again when the panel continues.
    assert result.member_failures == []
    return spec, path


def _continue(spec: PanelSpec, path: Path, runner: PanelRunner) -> tuple[Any, list[Any]]:
    from crossby.services.panel import result_from_journal

    journal, events = Journal.reopen(path)
    prior = result_from_journal(spec, events)
    result = run_panel(spec, runner=runner, journal=journal, resume=prior)
    journal.close()
    return result, journal.events


def test_a_cancelled_panel_continues_where_it_stopped(tmp_path: Path) -> None:
    spec, path = _stopped_mid_dispatch(tmp_path)
    runner = PanelRunner(
        {
            "lead": ["Verdict.\nNEXT: DONE"],
            "cto": [],
            "founder": ["Founder says."],
            "buyer": [],
        }
    )
    result, events = _continue(spec, path, runner)

    assert result.answered
    assert result.final_answer == "Verdict."
    # Only the founder is asked again, with the lead's last message, in a new session
    # (its cancelled turn never gave one); the CTO's reply is not asked for twice.
    assert runner.requests["cto"] == []
    assert [r.prompt for r in runner.requests["founder"]] == [_first(spec, "founder", "Q?")]
    # The lead resumes its session and gets both replies, the earlier one included.
    lead = runner.requests["lead"][0]
    assert lead.resume_id == "lead-session"
    assert lead.prompt == "@cto:\nCTO says.\n\n@founder:\nFounder says."
    # The whole panel is in the result, numbered on from the turns before.
    assert [(t.number, t.sender) for t in result.turns] == [
        (1, "lead"),
        (2, "cto"),
        (4, "founder"),
        (5, "lead"),
    ]
    assert events[0].type is EventType.CONVERSATION_CONTINUED
    assert events[0].data["previous_stop_reason"] == "interrupted"


def test_a_continued_panel_may_send_max_rounds_more_messages(tmp_path: Path) -> None:
    spec, path = _stopped_mid_dispatch(tmp_path, max_rounds=1)
    runner = PanelRunner(
        {
            "lead": ["Again?\nNEXT: ASK @cto", "Last.\nNEXT: ASK @cto"],
            "cto": ["Once more."],
            "founder": ["F."],
            "buyer": [],
        }
    )
    result, _events = _continue(spec, path, runner)

    # One message was sent before; one more is allowed, then the final turn.
    assert result.stop_reason is StopReason.ROUND_LIMIT
    assert result.dispatches == 2
    assert runner.requests["lead"][1].prompt.endswith(FINAL_NUDGE.format(max_rounds=2))


def test_a_shared_member_gets_the_replies_it_missed_when_the_panel_continues(
    tmp_path: Path,
) -> None:
    spec, path = _stopped_mid_dispatch(tmp_path, visibility="shared")
    runner = PanelRunner(
        {
            "lead": ["x\nNEXT: DONE"],
            "cto": [],
            "founder": ["F."],
            "buyer": [],
        }
    )
    _continue(spec, path, runner)
    # The CTO answered before the stop; the founder had not seen that reply.
    founder = runner.requests["founder"][0].prompt
    assert founder.endswith("@cto:\nCTO says.\n\n@lead:\nQ?")


def test_an_answered_panel_cannot_continue(tmp_path: Path) -> None:
    from crossby.services.panel import PanelError, result_from_journal

    runner = PanelRunner(
        {"lead": ["Q\nNEXT: ASK @cto", "x\nNEXT: DONE"], "cto": ["a"], "founder": [], "buyer": []}
    )
    spec = _spec(tmp_path)
    journal = Journal("p")
    run_panel(spec, runner=runner, journal=journal)
    prior = result_from_journal(spec, journal.events)

    assert prior.answered
    with pytest.raises(PanelError, match="already has its final answer"):
        run_panel(spec, runner=runner, resume=prior)


def test_a_panel_continues_only_with_the_seats_it_started_with(tmp_path: Path) -> None:
    from crossby.services.panel import PanelError, result_from_journal

    spec, path = _stopped_mid_dispatch(tmp_path)
    changed = spec.model_copy(
        update={
            "members": (
                spec.members[0].model_copy(update={"backend": CliBackend(tool="claude")}),
                *spec.members[1:],
            )
        }
    )
    with pytest.raises(PanelError, match="these differ: @cto"):
        result_from_journal(changed, read_journal(path))


def test_the_api_continues_a_panel_from_its_journal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from crossby import api
    from crossby.services import panel as panel_service

    spec, path = _stopped_mid_dispatch(tmp_path)
    runner = PanelRunner({"lead": ["Done.\nNEXT: DONE"], "cto": [], "founder": ["F."], "buyer": []})
    monkeypatch.setattr(panel_service, "HeadlessTurnRunner", lambda: runner)
    seen: list[str] = []

    with pytest.warns(
        DeprecationWarning, match=r"crossby\.api\.continue_panel.*comitia\.api\.continue_panel"
    ):
        result = api.continue_panel(
            spec, path, on_event=lambda event: seen.append(event.type.value)
        )

    assert result.answered
    assert seen[0] == "conversation.continued"
    with pytest.warns(
        DeprecationWarning, match=r"crossby\.api\.read_panel.*comitia\.api\.read_panel"
    ):
        read = api.read_panel(spec, path)
    assert read.final_answer == "Done."
    with pytest.raises(api.PanelError, match="already has its final answer"):
        api.continue_panel(spec, path)


def test_a_message_held_back_at_the_limit_is_sent_when_the_panel_continues(
    tmp_path: Path,
) -> None:
    from crossby.services.panel import result_from_journal

    spec = _spec(tmp_path, max_rounds=1)
    runner = PanelRunner(
        {
            "lead": ["Q1\nNEXT: ASK @cto", "Q2\nNEXT: ASK @cto"],
            "cto": ["A1"],
            "founder": [],
            "buyer": [],
        }
    )
    path = tmp_path / "events.jsonl"
    journal = Journal("p", path=path)
    stopped = run_panel(spec, runner=runner, journal=journal)
    journal.close()
    assert stopped.stop_reason is StopReason.ROUND_LIMIT
    assert result_from_journal(spec, read_journal(path)).dispatches == 1

    runner = PanelRunner(
        {"lead": ["Verdict.\nNEXT: DONE"], "cto": ["A2"], "founder": [], "buyer": []}
    )
    result, _events = _continue(spec, path, runner)

    # Q2 was committed at the limit but never sent: it goes now, as the one more
    # message allowed, so the lead's next turn is its final one.
    assert [r.prompt for r in runner.requests["cto"]] == ["Q2"]
    assert runner.requests["lead"][0].prompt == f"@cto:\nA2\n\n{FINAL_NUDGE.format(max_rounds=2)}"
    assert result.answered and result.dispatches == 2


def test_a_persons_missed_reply_survives_reading_the_journal(tmp_path: Path) -> None:
    from crossby.services.panel import result_from_journal

    runner = PanelRunner(
        {"lead": ["Q\nNEXT: ASK @all", "x\nNEXT: DONE"], "cto": ["a"], "founder": [], "buyer": []}
    )
    spec = _with_human_member(tmp_path).model_copy(update={"human_timeout_seconds": 0.3})
    journal = Journal("p")
    live = run_panel(spec, runner=runner, inputs=HumanInput(), journal=journal)

    read = result_from_journal(spec, journal.events)
    assert read.member_failures == live.member_failures == [(1, "dana", "no reply within 0.3s")]


def test_cancel_while_a_person_leads_ends_the_panel_interrupted(tmp_path: Path) -> None:
    from crossby.services.panel import HumanBackend

    spec = _spec(tmp_path).model_copy(update={"lead": Lead(backend=HumanBackend())})
    cancel = threading.Event()
    inputs = HumanInput()
    runner = PanelRunner({"cto": [], "founder": [], "buyer": []})
    threading.Timer(0.2, cancel.set).start()

    result = run_panel(spec, runner=runner, inputs=inputs, cancel=cancel)

    assert result.stop_reason is StopReason.INTERRUPTED
    assert result.error == "the panel was cancelled"


def test_a_reply_seen_while_continuing_is_not_sent_again(tmp_path: Path) -> None:
    from crossby.services.panel import result_from_journal

    spec, path = _stopped_mid_dispatch(tmp_path, visibility="shared")
    cancel = threading.Event()

    class CancelOnLead(PanelRunner):
        def run(
            self,
            tool: AIToolID,
            request: HeadlessSessionRequest,
            cancel_event: threading.Event,
            on_event: Any = None,
        ) -> HeadlessSessionResult:
            if request.working_dir.name == "lead":
                cancel.set()
                return _failed(tool)
            return super().run(tool, request, cancel_event, on_event)

    runner = CancelOnLead({"lead": [], "cto": [], "founder": ["F."], "buyer": []})
    journal, events = Journal.reopen(path)
    stopped = run_panel(
        spec,
        runner=runner,
        journal=journal,
        resume=result_from_journal(spec, events),
        cancel=cancel,
    )
    journal.close()
    assert stopped.stop_reason is StopReason.INTERRUPTED

    # The founder saw the CTO's reply while the panel continued; it is not owed again.
    read = result_from_journal(spec, read_journal(path))
    assert read.unseen == stopped.unseen
    assert read.unseen["founder"] == ()
    assert read.unseen["cto"] == (("founder", "F."),)
    assert read.unseen["buyer"] == (("cto", "CTO says."), ("founder", "F."))


def test_a_failure_on_a_held_back_message_keeps_its_message_number(tmp_path: Path) -> None:
    from crossby.services.panel import result_from_journal

    spec = _spec(tmp_path, max_rounds=1)
    path = tmp_path / "events.jsonl"
    journal = Journal("p", path=path)
    run_panel(
        spec,
        runner=PanelRunner(
            {
                "lead": ["Q1\nNEXT: ASK @cto", "Q2\nNEXT: ASK @cto @founder"],
                "cto": ["A1"],
                "founder": [],
                "buyer": [],
            }
        ),
        journal=journal,
    )
    journal.close()

    runner = PanelRunner(
        {"lead": ["Done.\nNEXT: DONE"], "cto": [None], "founder": ["F2"], "buyer": []}
    )
    result, _events = _continue(spec, path, runner)

    assert [(n, who) for n, who, _why in result.member_failures] == [(2, "cto")]
    assert result_from_journal(spec, read_journal(path)).member_failures == result.member_failures


class _FailThenCancel(PanelRunner):
    """The CTO's turn fails on its own; the founder's runs until the panel is cancelled."""

    def __init__(self, script: dict[str, list[str | None]], cancel: threading.Event) -> None:
        super().__init__(script)
        self.cancel = cancel

    def run(
        self,
        tool: AIToolID,
        request: HeadlessSessionRequest,
        cancel_event: threading.Event,
        on_event: Any = None,
    ) -> HeadlessSessionResult:
        if request.working_dir.name == "founder":
            with self.lock:
                self.requests["founder"].append(request)
            self.cancel.set()
            status = HeadlessTerminalStatus.CANCELLED
            return HeadlessSessionResult(
                tool=tool,
                version="9.9.9",
                status=status,
                events=(
                    HeadlessEvent(
                        sequence=1, kind=HeadlessEventKind.TERMINAL, terminal_status=status
                    ),
                ),
                duration_seconds=0.1,
            )
        return super().run(tool, request, cancel_event, on_event)


def test_a_genuine_failure_is_kept_when_another_member_is_cancelled(tmp_path: Path) -> None:
    from crossby.services.panel import result_from_journal

    cancel = threading.Event()
    runner = _FailThenCancel(
        {"lead": ["Q\nNEXT: ASK @cto @founder"], "cto": [None], "founder": [], "buyer": []},
        cancel,
    )
    spec = _spec(tmp_path, concurrency=1)
    journal = Journal("p")
    result = run_panel(spec, runner=runner, journal=journal, cancel=cancel)

    assert result.stop_reason is StopReason.INTERRUPTED
    assert [(n, who) for n, who, _why in result.member_failures] == [(1, "cto")]
    assert result_from_journal(spec, journal.events).member_failures == result.member_failures


def test_continuing_with_no_rounds_added_only_lets_the_lead_finish(tmp_path: Path) -> None:
    from crossby.services.panel import result_from_journal

    spec, path = _stopped_mid_dispatch(tmp_path)
    runner = PanelRunner(
        {"lead": ["Verdict.\nNEXT: DONE"], "cto": [], "founder": ["F."], "buyer": []}
    )
    journal, events = Journal.reopen(path)
    result = run_panel(
        spec,
        runner=runner,
        journal=journal,
        resume=result_from_journal(spec, events),
        added_rounds=0,
    )
    journal.close()

    # The founder still answers the message already sent; then the lead must finish.
    assert [r.prompt for r in runner.requests["founder"]] == [_first(spec, "founder", "Q?")]
    assert runner.requests["lead"][0].prompt.endswith(FINAL_NUDGE.format(max_rounds=1))
    assert result.answered and result.dispatches == 1
    assert journal.events[0].data["added_rounds"] == 0


def test_with_no_rounds_added_a_message_held_back_at_the_limit_is_not_sent(tmp_path: Path) -> None:
    from crossby.services.panel import PanelError, result_from_journal

    spec = _spec(tmp_path, max_rounds=1)
    path = tmp_path / "events.jsonl"
    journal = Journal("p", path=path)
    run_panel(
        spec,
        runner=PanelRunner(
            {
                "lead": ["Q1\nNEXT: ASK @cto", "Q2\nNEXT: ASK @cto"],
                "cto": ["A1"],
                "founder": [],
                "buyer": [],
            }
        ),
        journal=journal,
    )
    journal.close()

    runner = PanelRunner({"lead": ["Verdict.\nNEXT: DONE"], "cto": [], "founder": [], "buyer": []})
    journal, events = Journal.reopen(path)
    prior = result_from_journal(spec, events)
    result = run_panel(spec, runner=runner, journal=journal, resume=prior, added_rounds=0)
    journal.close()

    assert runner.requests["cto"] == []
    assert runner.requests["lead"][0].prompt == FINAL_NUDGE.format(max_rounds=1)
    assert result.answered and result.dispatches == 1
    with pytest.raises(PanelError, match="for continuing a panel"):
        run_panel(spec, runner=runner, added_rounds=1)


def test_a_person_queued_behind_a_stopped_turn_is_never_asked(tmp_path: Path) -> None:
    cancel = threading.Event()
    asked: list[str] = []

    class CancelOnCto(PanelRunner):
        def run(
            self,
            tool: AIToolID,
            request: HeadlessSessionRequest,
            cancel_event: threading.Event,
            on_event: Any = None,
        ) -> HeadlessSessionResult:
            if request.working_dir.name == "cto":
                cancel.set()
                return _failed(tool)
            return super().run(tool, request, cancel_event, on_event)

    def respond(request: InputRequest) -> HumanReply:
        asked.append(request.participant)
        return HumanReply("Too late.")

    spec = _with_human_member(tmp_path).model_copy(update={"concurrency": 1})
    runner = CancelOnCto({"lead": ["Q\nNEXT: ASK @all"], "cto": [], "founder": [], "buyer": []})
    journal = Journal("p")
    result = run_panel(
        spec, runner=runner, inputs=HumanInput(respond), journal=journal, cancel=cancel
    )

    assert result.stop_reason is StopReason.INTERRUPTED
    assert asked == []
    assert all(event.type is not EventType.INPUT_REQUESTED for event in journal.events)
    assert [turn.sender for turn in result.turns] == ["lead"]


def test_a_turns_usage_survives_reading_the_journal(tmp_path: Path) -> None:
    from crossby.models.ai import TokenUsage
    from crossby.services.panel import result_from_journal

    class Counting(PanelRunner):
        def run(
            self,
            tool: AIToolID,
            request: HeadlessSessionRequest,
            cancel_event: threading.Event,
            on_event: Any = None,
        ) -> HeadlessSessionResult:
            result = super().run(tool, request, cancel_event, on_event)
            used = TokenUsage(input_tokens=11, output_tokens=7, tool_steps=3)
            return result.model_copy(update={"usage": used})

    runner = Counting(
        {"lead": ["Q\nNEXT: ASK @cto", "x\nNEXT: DONE"], "cto": ["a"], "founder": [], "buyer": []}
    )
    spec = _spec(tmp_path)
    journal = Journal("p")
    live = run_panel(spec, runner=runner, journal=journal)

    read = result_from_journal(spec, journal.events)
    assert [turn.usage for turn in read.turns] == [turn.usage for turn in live.turns]
    assert read.turns[1].usage == TokenUsage(input_tokens=11, output_tokens=7, tool_steps=3)


def test_failures_found_outside_a_session_survive_reading_the_journal(tmp_path: Path) -> None:
    from crossby.services.panel import result_from_journal

    now = [0.0]

    class Slow(PanelRunner):
        def run(
            self,
            tool: AIToolID,
            request: HeadlessSessionRequest,
            cancel_event: threading.Event,
            on_event: Any = None,
        ) -> HeadlessSessionResult:
            result = super().run(tool, request, cancel_event, on_event)
            if request.working_dir.name == "cto":
                now[0] += 200  # the CTO's turn uses up the panel's time,
                return result.model_copy(update={"session_id": None})  # and gives no session
            return result

    runner = Slow(
        {"lead": ["Q\nNEXT: ASK @cto @founder"], "cto": ["a"], "founder": [], "buyer": []}
    )
    spec = _spec(tmp_path, concurrency=1, timeout_seconds=100)
    journal = Journal("p")
    live = run_panel(spec, runner=runner, journal=journal, clock=lambda: now[0])

    reasons = {who: why for _n, who, why in live.member_failures}
    assert set(reasons) == {"cto", "founder"}
    assert "reported no session to resume" in reasons["cto"]
    assert "time limit" in reasons["founder"]
    assert result_from_journal(spec, journal.events).member_failures == live.member_failures


def test_a_held_back_message_is_tracked_across_several_continuations(tmp_path: Path) -> None:
    from crossby.services.panel import result_from_journal

    spec = _spec(tmp_path, max_rounds=1)
    path = tmp_path / "events.jsonl"

    def go(script: dict[str, list[str | None]], added: int | None = None) -> Any:
        runner = PanelRunner({"cto": [], "founder": [], "buyer": [], **script})
        if not path.exists():
            journal = Journal("p", path=path)
            result = run_panel(spec, runner=runner, journal=journal)
        else:
            journal, events = Journal.reopen(path)
            prior = result_from_journal(spec, events)
            result = run_panel(
                spec, runner=runner, journal=journal, resume=prior, added_rounds=added
            )
        journal.close()
        return result, runner

    first, _ = go({"lead": ["Q1\nNEXT: ASK @cto", "Q2\nNEXT: ASK @cto"], "cto": ["A1"]})
    assert first.stop_reason is StopReason.ROUND_LIMIT and first.held_back

    # Nothing added: the lead is told to finish, asks again instead, and that is held back.
    again, runner = go({"lead": ["Q3\nNEXT: ASK @cto"]}, added=0)
    assert runner.requests["cto"] == [] and again.held_back

    # One added: only the replacement goes out; then the lead fails.
    failed, runner = go({"lead": [None], "cto": ["A3"]}, added=1)
    assert [r.prompt for r in runner.requests["cto"]] == ["Q3"]
    assert failed.stop_reason is StopReason.FAILED and not failed.held_back
    read = result_from_journal(spec, read_journal(path))
    assert (read.dispatches, read.held_back) == (2, False)

    # Continuing again sends nothing more: the CTO already answered Q3, and the lead
    # is not told to finish early.
    done, runner = go({"lead": ["Done.\nNEXT: DONE"]}, added=1)
    assert runner.requests["cto"] == []
    assert runner.requests["lead"][0].prompt == "@cto:\nA3"
    assert done.answered and done.dispatches == 2


@pytest.mark.parametrize(
    ("tool", "granted"),
    [
        ("claude", True),  # takes the folders on its command line
        ("codex", False),  # verified to read any path: nothing to grant
    ],
)
def test_a_member_can_be_granted_folders_to_read(tmp_path: Path, tool: str, granted: bool) -> None:
    project = tmp_path / "project"
    project.mkdir()
    spec = _spec(tmp_path)
    members = (
        spec.members[0].model_copy(
            update={"backend": CliBackend(tool=tool), "readable_dirs": (project,)}
        ),
        *spec.members[1:],
    )
    spec = spec.model_copy(update={"members": members})
    runner = PanelRunner(
        {"lead": ["Q\nNEXT: ASK @cto", "x\nNEXT: DONE"], "cto": ["a"], "founder": [], "buyer": []}
    )
    journal = Journal("p")
    run_panel(spec, runner=runner, journal=journal)

    expected = (project,) if granted else ()
    assert runner.requests["cto"][0].trusted_dirs == expected
    probe = next(p for p in runner.preflights if p.working_dir.name == "cto")
    assert probe.trusted_dirs == expected
    assert runner.requests["lead"][0].trusted_dirs == ()
    roster = journal.events[0].data["participants"]
    assert roster[1]["readable_dirs"] == [str(project)]


def test_a_member_whose_tool_cannot_be_granted_folders_fails_before_it_starts(
    tmp_path: Path,
) -> None:
    project = tmp_path / "project"
    project.mkdir()
    spec = _spec(tmp_path)
    members = (
        spec.members[0].model_copy(
            update={"backend": CliBackend(tool="opencode"), "readable_dirs": (project,)}
        ),
        *spec.members[1:],
    )
    runner = PanelRunner({"lead": [], "cto": [], "founder": [], "buyer": []})
    result = run_panel(spec.model_copy(update={"members": members}), runner=runner)

    assert result.stop_reason is StopReason.FAILED
    assert (result.error or "").startswith("@cto: opencode has no verified way to read folders")
    assert runner.requests["lead"] == []


def test_a_person_has_no_folders_to_read(tmp_path: Path) -> None:
    from crossby.services.panel import HumanBackend

    with pytest.raises(ValueError, match="has no folder"):
        Member(id="dana", backend=HumanBackend(), readable_dirs=(tmp_path,))


def test_members_of_a_panel_that_needs_isolation_run_isolated(tmp_path: Path) -> None:
    spec = _spec(
        tmp_path,
        require_blocked=frozenset({RestrictionChannel.READS_OUTSIDE_WORKSPACE}),
    )
    runner = PanelRunner(
        {"lead": ["Q\nNEXT: ASK @cto", "x\nNEXT: DONE"], "cto": ["a"], "founder": [], "buyer": []}
    )
    run_panel(spec, runner=runner)
    assert all(request.isolated for request in runner.requests["cto"])
    # The lead keeps its folder's policy unless it is read-only.
    assert not runner.requests["lead"][0].isolated
