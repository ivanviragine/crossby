"""Ask another coding agent a question through an unattended read-only session."""

from __future__ import annotations

import json
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any

import typer

from crossby.ui.console import console

if TYPE_CHECKING:
    from rich.console import RenderableType
    from rich.live import Live

    from crossby.models.ai import AIToolID, EffortLevel, RestrictionChannel


def ask(
    tool: str = typer.Argument(
        ..., help="Tool to ask (grok for Grok Build, cursor for legacy Cursor)."
    ),
    question: str | None = typer.Argument(
        None, help="The question. Use '-' to read it from stdin."
    ),
    question_file: Path | None = typer.Option(
        None, "--file", help="Read the question from this file instead."
    ),
    model: str | None = typer.Option(None, "--model", help="Model for the asked tool."),
    effort: str | None = typer.Option(
        None, "--effort", help="Reasoning effort, where the tool supports it."
    ),
    instructions_file: Path | None = typer.Option(
        None,
        "--instructions-file",
        help="Send this file's text as instructions, in the documented envelope.",
    ),
    require_blocked: list[str] = typer.Option(
        [],
        "--require-blocked",
        help=(
            "Refuse to start unless this channel is verified blocked on the installed "
            "build. Repeatable."
        ),
    ),
    timeout: float = typer.Option(
        600.0, "--timeout", help="Seconds before the session is stopped."
    ),
    allow_project_hooks: bool = typer.Option(
        False,
        "--allow-project-hooks",
        help=(
            "Do not warn when the folder has hooks the tool would run, which can change files "
            "(the session runs and warns by default on tools whose read-only profile keeps hooks)."
        ),
    ),
    allow_unverified_build: bool = typer.Option(
        False,
        "--allow-unverified-build",
        help=(
            "Run on a CLI build older than the one crossby verified, with a warning. "
            "--require-blocked still refuses, as channels are reported only on verified builds."
        ),
    ),
    as_json: bool = typer.Option(False, "--json", help="Print a JSON result object."),
    path: Path = typer.Option(Path("."), "--path", help="Project root directory."),
) -> None:
    """Ask another AI coding agent one question, headless, and print its answer.

    The question is sent as is. The agent runs unattended and read-only in the
    project: it can read and search but not change files, unexpected questions
    fail the session and unapproved permissions are denied. Each call is a
    fresh session, so include the context the agent needs in the question.

    --json also reports which build ran, the usage it reported, and each
    channel's restriction state (file_edits, shell_commands, shell_writes,
    hooks, mcp_tools, connectors, plugins, web, reads_outside_workspace).

    Examples::

        crossby ask codex "Is there a race in src/cache.py invalidate()?"
        git diff | crossby ask claude -
        crossby ask claude "Review this plan" --require-blocked hooks
    """
    from crossby.api import (
        AskError,
        AskRequest,
        CliBackend,
        ProjectWorkspace,
        RequirementNotMetError,
    )
    from crossby.api import (
        ask as run_ask,
    )

    project_root = _project_root(path)
    tool_id = _headless_tool(tool, "TOOL")
    prompt = _read_text_input(
        question, question_file, what="question", hint="an argument, '-' for stdin, or --file"
    )
    instructions = _read_instructions(instructions_file)
    try:
        request = AskRequest(
            backend=CliBackend(tool=tool_id, model=model, effort=_effort(effort)),
            prompt=prompt,
            workspace=ProjectWorkspace(path=project_root, instructions=instructions),
            timeout_seconds=timeout,
            require_blocked=frozenset(_channel(value) for value in require_blocked),
            allow_project_hooks=allow_project_hooks,
            allow_unverified_build=allow_unverified_build,
        )
    except ValueError as exc:
        console.error(_validation_message(exc))
        raise typer.Exit(1) from None
    try:
        with _waiting(f"Asking {tool_id.value} (read-only)…"):
            result = run_ask(request)
    except RequirementNotMetError as exc:
        console.error(str(exc))
        _hint(
            "Run without that --require-blocked, or ask a tool that blocks it "
            "(see `crossby ask --json` for each channel's state)."
        )
        raise typer.Exit(1) from None
    except AskError as exc:
        console.error(str(exc))
        raise typer.Exit(1) from None

    text = result.text
    if not as_json:
        # On stderr: stdout carries only the answer, so it can be piped. With
        # --json the same warnings are in the payload.
        for warning in result.warnings:
            console.warn(_escape(warning))
    if as_json:
        payload = result.model_dump(mode="json")
        _print_json(
            {
                "tool": tool_id.value,
                "status": payload.pop("status"),
                "answer": text or "",
                "error": payload.pop("error"),
                "duration_seconds": round(payload.pop("duration_seconds"), 1),
                **payload,
            }
        )
    elif text:
        print(text)
    if not result.succeeded:
        if not as_json:
            from crossby.services.ask import failure_hint

            console.error(result.error or f"{tool_id.value} did not answer.")
            hint = failure_hint(tool_id, result.failure_reason)
            if hint is not None:
                _hint(hint)
        raise typer.Exit(1)


def _project_root(path: Path, flag: str = "--path") -> Path:
    root = path.resolve()
    if not root.is_dir():
        console.error(f"{flag} is not a directory: {root}")
        raise typer.Exit(1)
    return root


def _headless_tool(value: str, name: str) -> AIToolID:
    from crossby.ai_tools.base import AbstractAITool
    from crossby.models.ai import AIToolID

    usable = sorted(
        tid.value
        for tid in AbstractAITool.available_tools()
        if AbstractAITool.get(tid).capabilities().headless.managed_supported
    )
    choices = f"Choose one of: {', '.join(usable)}."
    try:
        tool_id = AIToolID(value)
    except ValueError:
        where = "" if name == "TOOL" else f" for {name}"
        console.error(f"Unknown tool {value!r}{where}. {choices}")
        raise typer.Exit(1) from None
    if tool_id.value not in usable:
        role = "" if name == "TOOL" else f", so it can't be the {name}"
        console.error(f"{tool_id.value} can't run headless sessions{role}. {choices}")
        raise typer.Exit(1)
    return tool_id


def _read_text_input(
    value: str | None,
    file: Path | None,
    *,
    what: str,
    hint: str,
) -> str:
    if value is not None and file is not None:
        console.error(f"Pass the {what} once, as {hint}; not both.")
        raise typer.Exit(1)
    if file is not None:
        try:
            text = file.read_text(encoding="utf-8")
        except OSError as exc:
            console.error(f"Cannot read {what} file {file}: {exc}")
            raise typer.Exit(1) from None
    elif value == "-":
        text = sys.stdin.read()
    elif value is not None:
        text = value
    else:
        console.error(f"A {what} is required: pass it as {hint}.")
        raise typer.Exit(1)
    if not text.strip():
        console.error(f"The {what} is empty.")
        raise typer.Exit(1)
    return text.strip()


def _read_instructions(file: Path | None) -> str | None:
    """The instructions file's text, verbatim, or ``None`` without one."""
    if file is None:
        return None
    try:
        text = file.read_text(encoding="utf-8")
    except OSError as exc:
        console.error(f"Cannot read instructions file {file}: {exc}")
        raise typer.Exit(1) from None
    if not text.strip():
        console.error(f"The instructions file {file} is empty.")
        raise typer.Exit(1)
    return text


def _effort(value: str | None, flag: str = "--effort") -> EffortLevel | None:
    from crossby.models.ai import EffortLevel

    if value is None:
        return None
    try:
        return EffortLevel(value)
    except ValueError:
        choices = ", ".join(level.value for level in EffortLevel)
        console.error(f"Unknown {flag} {value!r}. Choose one of: {choices}.")
        raise typer.Exit(1) from None


def _channel(value: str) -> RestrictionChannel:
    from crossby.models.ai import RestrictionChannel

    try:
        return RestrictionChannel(value.strip().lower().replace("-", "_"))
    except ValueError:
        choices = ", ".join(channel.value for channel in RestrictionChannel)
        console.error(f"Unknown channel {value!r} for --require-blocked. Choose one of: {choices}.")
        raise typer.Exit(1) from None


def _validation_message(exc: ValueError) -> str:
    """The first validation message, without pydantic's framing."""
    from pydantic import ValidationError

    if isinstance(exc, ValidationError) and exc.errors():
        message = str(exc.errors()[0].get("msg", exc))
        return message.removeprefix("Value error, ")
    return str(exc)


def _duration(seconds: float) -> str:
    """``42s``, ``3m 05s``, ``30m``, ``1h 02m``."""
    whole = int(seconds)
    hours, rest = divmod(whole, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}h {minutes:02d}m"
    if minutes:
        return f"{minutes}m" if not secs else f"{minutes}m {secs:02d}s"
    return f"{secs}s"


class _Elapsed:
    """A spinner with a label and the time since it started."""

    def __init__(self, label: str) -> None:
        from rich.spinner import Spinner

        self._label = label
        self._started = time.monotonic()
        self._spinner = Spinner("dots", style="step")

    def __rich__(self) -> RenderableType:
        from rich.text import Text

        elapsed = _duration(time.monotonic() - self._started)
        self._spinner.update(text=Text(f" {self._label} {elapsed}", style="dim"))
        return self._spinner


class _TurnWait:
    """The live line under a running turn, on a terminal only; safe to stop twice."""

    def __init__(self) -> None:
        self._live: Live | None = None

    def start(self, label: str) -> None:
        from rich.live import Live

        self.stop()
        self._live = Live(
            _Elapsed(label), console=console.err, transient=True, refresh_per_second=4
        )
        self._live.start()

    def stop(self) -> None:
        if self._live is not None:
            self._live.stop()
            self._live = None


@contextmanager
def _waiting(label: str) -> Iterator[None]:
    """Show ``label`` with the elapsed time while waiting, on a terminal only."""
    if not console.err.is_terminal:
        yield
        return
    wait = _TurnWait()
    wait.start(label)
    try:
        yield
    finally:
        wait.stop()


def _hint(message: str) -> None:
    """A hint on stderr: stdout carries only the answer, so it can be piped."""
    # soft_wrap keeps a command or path on one line, so it can be copied.
    console.err.print(f"[hint]    {console.ARROW} {_escape(message)}[/]", soft_wrap=True)


def _escape(text: str) -> str:
    from rich.markup import escape

    return escape(text)


def _print_json(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, indent=2, ensure_ascii=False))
