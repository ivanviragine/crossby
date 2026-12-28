"""Shared managed-CLI transport for unattended headless sessions.

Every terminal adapter drives its native non-interactive CLI through
:func:`run_managed_command`.  The helper owns exactly one child process group,
never inherits the parent's stdin, registers the runtime's single cleanup
sequence before any blocking read, and bounds every wait with
:meth:`HeadlessRuntimeContext.remaining_seconds`.  Adapters keep their native
parsing and contribute only normalized events, provenance, and one terminal
result.
"""

from __future__ import annotations

import json
import os
import subprocess
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any

from crossby.ai_tools.headless import (
    HeadlessCleanupContext,
    HeadlessCleanupHooks,
    HeadlessRuntimeContext,
)
from crossby.ai_tools.plan_process import (
    join_threads_until,
    kill_process_group,
    own_process_tree,
    process_tree_popen_kwargs,
)
from crossby.models.ai import (
    HeadlessEventKind,
    HeadlessNativeOutput,
    HeadlessSessionRequest,
    HeadlessSessionResult,
    HeadlessTerminalStatus,
    TokenUsage,
)

_STDOUT_LIMIT = 8 * 1024 * 1024
_STDERR_LIMIT = 1024 * 1024
_READ_CHUNK = 64 * 1024
_WAIT_POLL_SECONDS = 0.05
_WORKER_JOIN_GRACE_SECONDS = 0.25
_MAX_PROGRESS_EVENTS = 512
_STDERR_TAIL_CHARS = 2000

MISSING: Any = object()
"""Sentinel distinguishing absent structured output from an explicit JSON null."""

StdoutLineHandler = Callable[[Sequence[str]], None]
"""Receives complete native stdout lines while the child is still running."""


@dataclass(frozen=True)
class HeadlessCommandOutput:
    """Bounded captured output and exact status from one owned native CLI run."""

    returncode: int
    stdout: str
    stderr: str
    overflowed: bool = False
    undecodable: bool = False

    @property
    def stderr_tail(self) -> str:
        """Return a bounded stderr tail for private diagnostics, never result warnings."""
        collapsed = " ".join(self.stderr.split())
        return collapsed[-_STDERR_TAIL_CHARS:]


class BoundedProgress:
    """Emit a fixed maximum of normalized progress events for one session.

    Native streaming transports can emit unbounded frames.  Past the cap the
    session still refreshes its idle deadline, but stops appending events so a
    long run cannot exhaust the runtime's fixed event budget.
    """

    def __init__(self, context: HeadlessRuntimeContext, *, limit: int = _MAX_PROGRESS_EVENTS):
        self._context = context
        self._limit = limit
        self._emitted = 0

    def note(
        self,
        kind: HeadlessEventKind = HeadlessEventKind.PROGRESS,
        *,
        message: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> None:
        """Record one fixed progress milestone without exposing native frame data."""
        if self._emitted >= self._limit:
            self._context.mark_progress()
            return
        self._emitted += 1
        self._context.emit(kind, message=message, payload=payload)


def tool_event_payload(tool_call_id: str, *, prompt: str) -> dict[str, str] | None:
    """Omit optional tool metadata when it overlaps protected prompt content."""
    if prompt and (prompt in "tool_call_id" or prompt in tool_call_id):
        return None
    return {"tool_call_id": tool_call_id}


class ResumableManagedCLIController:
    """Keep one runtime cleanup registration across continuation processes."""

    def __init__(self, context: HeadlessRuntimeContext) -> None:
        self._lock = threading.Lock()
        self._process: subprocess.Popen[bytes] | None = None
        self._input_stream: IO[bytes] | None = None
        self._workers: tuple[threading.Thread, ...] = ()
        self.cleanup_requested = threading.Event()
        context.register_cleanup(
            HeadlessCleanupHooks(
                close_input=self._close_input,
                terminate=self._terminate,
                force_kill=self._kill,
                reap=self._reap,
                join_workers=self._join,
            )
        )

    def rotate(self, process: subprocess.Popen[bytes]) -> None:
        with self._lock:
            if self._process is not None and self._process.poll() is None:
                raise RuntimeError("cannot rotate a live managed CLI process")
            self._process = process
            self._input_stream = process.stdin
            self._workers = ()

    def set_workers(self, workers: list[threading.Thread]) -> None:
        with self._lock:
            self._workers = tuple(workers)

    def current(self) -> subprocess.Popen[bytes] | None:
        with self._lock:
            return self._process

    def _close_input(self, _cleanup: HeadlessCleanupContext) -> None:
        self.cleanup_requested.set()
        with self._lock:
            stream = self._input_stream
        if stream is not None and not stream.closed:
            with suppress(OSError, ValueError):
                stream.close()

    def _terminate(self, _cleanup: HeadlessCleanupContext) -> None:
        child = self.current()
        if child is not None and child.poll() is None:
            with suppress(OSError):
                child.terminate()

    def _kill(self, _cleanup: HeadlessCleanupContext) -> None:
        child = self.current()
        if child is not None:
            kill_process_group(child)

    def _reap(self, cleanup: HeadlessCleanupContext) -> None:
        child = self.current()
        if child is not None and cleanup.remaining_seconds() > 0:
            with suppress(subprocess.TimeoutExpired):
                child.wait(timeout=cleanup.remaining_seconds())

    def _join(self, cleanup: HeadlessCleanupContext) -> None:
        with self._lock:
            workers = self._workers
        join_threads_until(
            tuple(thread for thread in workers if thread.ident is not None), cleanup.deadline
        )


def run_managed_command(
    context: HeadlessRuntimeContext,
    *,
    argv: list[str],
    cwd: Path,
    extra_env: Mapping[str, str] | None = None,
    stdin_text: str | None = None,
    on_stdout_lines: StdoutLineHandler | None = None,
    controller: ResumableManagedCLIController | None = None,
) -> HeadlessCommandOutput:
    """Run one owned native CLI process under the managed headless boundary.

    ``stdin_text`` is delivered on a pipe that is closed immediately afterwards.
    A broken or short write fails the transport rather than allowing a native
    response for only part of the requested prompt. When it is ``None`` the
    child receives ``/dev/null``: an unattended session never inherits arbitrary
    parent terminal input, so a native prompt can never block on a caller that
    is not there.

    The child inherits the parent's environment plus, in increasing
    precedence, the request's ``environment``, the adapter's ``extra_env`` and
    a truthful ``PWD``. The parent's own environment is never changed, so
    concurrent sessions can each carry their own variables.

    ``on_stdout_lines`` receives every complete native line while the child is
    still running, from this same thread.  Live delivery is what lets a long
    streaming run refresh its idle deadline and keep safe provenance in the
    partial result when the overall deadline fires.
    """
    context.checkpoint()
    try:
        # surrogateescape writes a filename decoded by os.fsdecode back as its
        # original bytes, exactly as os.fsencode would have put it on argv.
        stdin_bytes = (
            stdin_text.encode("utf-8", "surrogateescape") if stdin_text is not None else None
        )
    except UnicodeEncodeError:
        raise context.transport_error(
            "The prompt contains text that cannot be written to the native CLI's stdin."
        ) from None
    proc: subprocess.Popen[bytes] | None = None
    workers: list[threading.Thread] = []
    input_stream: IO[bytes] | None = None
    # A CLI may take its working directory from an inherited PWD rather than
    # from the process cwd (OpenCode does, verified on 1.19.5), and would then
    # act on the caller's folder instead of ``cwd``. Keep PWD truthful.
    child_env = {
        **os.environ,
        **context.request.environment,
        **(extra_env or {}),
        "PWD": os.path.abspath(cwd),
    }
    # Register before Popen. A continuation reuses this same hook chain.
    owner = controller or ResumableManagedCLIController(context)
    try:
        child = subprocess.Popen(
            argv,
            cwd=cwd,
            env=child_env,
            stdin=subprocess.PIPE if stdin_bytes is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            **process_tree_popen_kwargs(),
        )
        proc = child
        try:
            owner.rotate(child)
        except RuntimeError:
            kill_process_group(child)
            raise context.transport_error(
                "The managed headless transport could not rotate the native CLI."
            ) from None
        own_process_tree(child)
    except (OSError, ValueError):
        owned_process = owner.current()
        if owned_process is not None:
            kill_process_group(owned_process)
        raise context.transport_error(
            "The managed headless transport could not start the native CLI."
        ) from None
    assert proc is not None
    if owner.cleanup_requested.is_set():
        kill_process_group(proc)
    # Cleanup may have run while Popen blocked. This checkpoint either lets the
    # normal launch continue or returns the already-published runtime outcome;
    # the process above is always torn down first in the latter case.
    context.checkpoint()
    if (
        proc.stdout is None
        or proc.stderr is None
        or (stdin_bytes is not None and proc.stdin is None)
    ):
        kill_process_group(proc)
        with suppress(subprocess.TimeoutExpired):
            proc.wait(timeout=_WORKER_JOIN_GRACE_SECONDS)
        raise context.transport_error(
            "The managed headless transport could not create native CLI pipes."
        )

    buffers: dict[str, bytearray] = {"stdout": bytearray(), "stderr": bytearray()}
    state_lock = threading.Lock()
    overflowed = False
    stdin_delivery_failed = threading.Event()
    input_stream = proc.stdin

    def read_bounded(stream: IO[bytes], name: str, limit: int) -> None:
        nonlocal overflowed
        # Read whatever is already available instead of a full buffered chunk,
        # so a still-running streaming transport is observable line by line.
        descriptor = stream.fileno()
        while True:
            try:
                chunk = os.read(descriptor, _READ_CHUNK)
            except (OSError, ValueError):
                return
            if not chunk:
                return
            with state_lock:
                remaining = limit - len(buffers[name])
                if remaining > 0:
                    buffers[name].extend(chunk[:remaining])
                if len(chunk) <= remaining:
                    continue
                if overflowed:
                    return
                overflowed = True
            kill_process_group(proc)
            return

    workers.append(
        threading.Thread(
            target=read_bounded,
            args=(proc.stdout, "stdout", _STDOUT_LIMIT),
            daemon=True,
            name="crossby-headless-cli-stdout",
        )
    )
    workers.append(
        threading.Thread(
            target=read_bounded,
            args=(proc.stderr, "stderr", _STDERR_LIMIT),
            daemon=True,
            name="crossby-headless-cli-stderr",
        )
    )

    if stdin_bytes is not None:
        assert input_stream is not None
        prompt_stream = input_stream

        def write_prompt() -> None:
            try:
                written = prompt_stream.write(stdin_bytes)
                if written != len(stdin_bytes):
                    stdin_delivery_failed.set()
                    return
                prompt_stream.flush()
            except (BrokenPipeError, OSError, ValueError):
                stdin_delivery_failed.set()
            finally:
                # Closing is part of delivery: a native CLI that reads its whole
                # prompt from stdin only starts once the stream reaches EOF.
                with suppress(OSError, ValueError):
                    prompt_stream.close()

        workers.append(
            threading.Thread(
                target=write_prompt,
                daemon=True,
                name="crossby-headless-cli-stdin",
            )
        )

    owner.set_workers(workers)
    for worker in workers:
        worker.start()
    context.emit(HeadlessEventKind.STARTED)

    consumed = 0

    def drain_stdout_lines() -> None:
        """Hand completed native lines to the adapter from this thread only."""
        nonlocal consumed
        if on_stdout_lines is None:
            return
        with state_lock:
            snapshot = bytes(buffers["stdout"])
        # A newline is always a safe UTF-8 boundary, so a partial frame is
        # never handed over and never decoded twice.
        end = snapshot.rfind(b"\n") + 1
        if end <= consumed:
            return
        chunk = snapshot[consumed:end]
        consumed = end
        try:
            text = chunk.decode("utf-8")
        except UnicodeDecodeError:
            # The final decode reports the undecodable capture authoritatively.
            return
        lines = [line for line in text.splitlines() if line.strip()]
        if lines:
            on_stdout_lines(lines)

    while True:
        remaining = context.remaining_seconds()
        try:
            returncode = proc.wait(timeout=min(_WAIT_POLL_SECONDS, remaining))
            break
        except subprocess.TimeoutExpired:
            drain_stdout_lines()
            continue

    # A direct child can exit while a descendant still holds the capture pipes.
    # Bound that with a fixed grace, then clear the whole owned group.
    if not join_threads_until(tuple(workers), time.monotonic() + _WORKER_JOIN_GRACE_SECONDS):
        kill_process_group(proc)
        join_threads_until(tuple(workers), time.monotonic() + _WORKER_JOIN_GRACE_SECONDS)
    kill_process_group(proc)
    if stdin_delivery_failed.is_set():
        raise context.transport_error(
            "The managed headless transport could not deliver the complete prompt "
            "to the native CLI."
        )
    # A short-lived child can exit before any poll observed its frames.
    drain_stdout_lines()

    decoded: dict[str, str] = {}
    undecodable = False
    for name, buffer in buffers.items():
        try:
            decoded[name] = buffer.decode("utf-8")
        except UnicodeDecodeError:
            undecodable = True
            decoded[name] = buffer.decode("utf-8", errors="replace")
    # Native stderr can say why a session failed (a missing login, an unknown
    # model). It stays private: the runtime only classifies it into a fixed
    # reason, and callers still see the fixed withheld-diagnostics warning.
    context.note_failure_evidence(decoded["stderr"])
    return HeadlessCommandOutput(
        returncode=returncode,
        stdout=decoded["stdout"],
        stderr=decoded["stderr"],
        overflowed=overflowed,
        undecodable=undecodable,
    )


def frame_streamer(
    context: HeadlessRuntimeContext,
    *,
    kind_of: Callable[[dict[str, Any]], str | None],
    provenance_of: Callable[[dict[str, Any]], dict[str, str | None]],
    progress: BoundedProgress | None = None,
    failure_text_of: Callable[[dict[str, Any]], str | None] | None = None,
    on_frame: Callable[[dict[str, Any]], None] | None = None,
) -> StdoutLineHandler:
    """Turn live native JSONL frames into provenance and bounded progress.

    Native frames echo prompt and response text, so their data only determines
    whether to emit a content-free progress event. Provenance is recorded as
    soon as the transport emits it, which is what a timed-out session keeps in
    its safe partial result. ``failure_text_of`` picks a native error frame's
    wording, kept privately as failure evidence, so a session that times out
    while the tool retries a refused login can still say why.
    """
    progress = progress or BoundedProgress(context)

    def consume(lines: Sequence[str]) -> None:
        for line in lines:
            frame = parse_json_object(line)
            if frame is None:
                continue
            observed = provenance_of(frame)
            context.validate_provenance(
                session_id=observed.get("session_id"),
                thread_id=observed.get("thread_id"),
                turn_id=observed.get("turn_id"),
                conversation_id=observed.get("conversation_id"),
            )
            context.set_provenance(
                session_id=observed.get("session_id"),
                thread_id=observed.get("thread_id"),
                turn_id=observed.get("turn_id"),
                conversation_id=observed.get("conversation_id"),
            )
            if on_frame is not None:
                on_frame(frame)
            kind = kind_of(frame)
            if kind:
                progress.note()
            if failure_text_of is not None:
                context.note_failure_evidence(failure_text_of(frame))

    return consume


def recognized_frame_kind(
    frame: Mapping[str, Any], *, field: str, recognized: frozenset[str]
) -> str | None:
    """Return a verified protocol kind, never arbitrary native frame data.

    Only a recognized milestone may refresh an unattended session's idle
    deadline. Unknown JSON objects remain available to the adapter's terminal
    parser but cannot keep a stalled process alive until its overall deadline.
    """
    kind = non_blank_text(frame.get(field))
    return kind if kind in recognized else None


def parse_json_object(text: str) -> dict[str, Any] | None:
    """Parse one native JSON object envelope, or ``None`` when malformed."""
    stripped = text.strip()
    if not stripped:
        return None
    try:
        value = json.loads(stripped)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def parse_json_lines(text: str) -> list[dict[str, Any]] | None:
    """Parse native JSONL object frames, or ``None`` when any line is malformed."""
    frames: list[dict[str, Any]] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        try:
            value = json.loads(line)
        except ValueError:
            return None
        if not isinstance(value, dict):
            return None
        frames.append(value)
    return frames


def optional_int(value: Any) -> int | None:
    """Return a non-negative native token count, ignoring any other shape."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return int(value)


def usage_from(
    values: Any,
    *,
    total: str | None = None,
    input_tokens: str | None = None,
    output_tokens: str | None = None,
    cached: str | None = None,
    reasoning: str | None = None,
    session_id: str | None = None,
) -> TokenUsage | None:
    """Normalize one native usage object, or ``None`` when nothing is usable."""
    if not isinstance(values, Mapping):
        return None
    from crossby.models.usage_detail import UsageDetails

    thinking = optional_int(values.get(reasoning)) if reasoning else None
    usage = TokenUsage(
        details=UsageDetails(reasoning_tokens=thinking) if thinking is not None else None,
        total_tokens=optional_int(values.get(total)) if total else None,
        input_tokens=optional_int(values.get(input_tokens)) if input_tokens else None,
        output_tokens=optional_int(values.get(output_tokens)) if output_tokens else None,
        cached_tokens=optional_int(values.get(cached)) if cached else None,
        session_id=session_id,
    )
    if (
        usage.total_tokens is None
        and usage.input_tokens is None
        and usage.output_tokens is None
        and usage.cached_tokens is None
        and usage.details is None
    ):
        return None
    return usage


def with_tool_steps(usage: TokenUsage | None, steps: int | None) -> TokenUsage | None:
    """``usage`` carrying how many times the agent used its tools, when known."""
    if steps is None:
        return usage
    if usage is None:
        return TokenUsage(tool_steps=steps)
    return usage.model_copy(update={"tool_steps": steps})


def non_blank_text(value: Any) -> str | None:
    """Return native text only when it is a usable non-blank string."""
    return value if isinstance(value, str) and value.strip() else None


def complete_session(
    context: HeadlessRuntimeContext,
    request: HeadlessSessionRequest,
    *,
    status: HeadlessTerminalStatus,
    exit_code: int,
    response_text: str | None = None,
    native_object: Any = MISSING,
    structured_output: Any = MISSING,
    native_status: str | None = None,
    session_id: str | None = None,
    conversation_id: str | None = None,
    thread_id: str | None = None,
    usage: TokenUsage | None = None,
    warnings: tuple[str, ...] = (),
) -> HeadlessSessionResult:
    """Build the one terminal result in the caller's requested output shape.

    A caller-provided response schema always selects the adapter's native
    structured output, which the runtime then validates.  Otherwise ``TEXT``
    returns the native final response text and ``JSON``/``JSONL`` return the
    native object that carried it, exactly as the CLI emitted it.
    """
    provenance: dict[str, Any] = {
        "exit_code": exit_code,
        "native_status": native_status,
        "session_id": session_id,
        "conversation_id": conversation_id,
        "thread_id": thread_id,
        "usage": usage,
    }
    if status is not HeadlessTerminalStatus.SUCCEEDED:
        return context.complete(status, warnings=warnings, **provenance)
    if request.response_schema is not None:
        if structured_output is MISSING:
            return context.complete(
                HeadlessTerminalStatus.INVALID_OUTPUT,
                warnings=(*warnings, "The native transport omitted schema-constrained output."),
                **provenance,
            )
        return context.complete(final_json=structured_output, warnings=warnings, **provenance)
    if request.native_output is HeadlessNativeOutput.TEXT:
        return context.complete(final_text=response_text, warnings=warnings, **provenance)
    if native_object is MISSING:
        return context.complete(
            HeadlessTerminalStatus.INVALID_OUTPUT,
            warnings=(*warnings, "The native transport omitted its machine-readable result."),
            **provenance,
        )
    return context.complete(final_json=native_object, warnings=warnings, **provenance)


def capture_failure_warnings(output: HeadlessCommandOutput) -> tuple[str, ...]:
    """Describe a native capture failure without exposing raw native frames."""
    warnings: list[str] = []
    if output.overflowed:
        warnings.append("The native CLI exceeded the fixed captured-output limit.")
    if output.undecodable:
        warnings.append("The native CLI emitted output that was not valid UTF-8 text.")
    if output.stderr:
        warnings.append(
            "The native CLI emitted diagnostics that are withheld to protect session content."
        )
    return tuple(warnings)


__all__ = [
    "MISSING",
    "BoundedProgress",
    "HeadlessCommandOutput",
    "StdoutLineHandler",
    "capture_failure_warnings",
    "complete_session",
    "frame_streamer",
    "non_blank_text",
    "optional_int",
    "parse_json_lines",
    "parse_json_object",
    "run_managed_command",
    "usage_from",
]
