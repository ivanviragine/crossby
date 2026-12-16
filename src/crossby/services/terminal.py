"""A program owns one terminal. Local browsers can join it until the owner exits."""

from __future__ import annotations

import json
import os
import secrets
import select
import sys
import threading
from collections.abc import Iterator, Sequence
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import dataclass, field
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from typing import TYPE_CHECKING

from pydantic import BaseModel, ConfigDict, Field

from crossby.utils.pty_support import pty_supported

if TYPE_CHECKING:
    from crossby.utils.pty_runner import PtySession, WindowSize


class _Ticket(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    port: int = Field(ge=1, le=65535)
    session: str = Field(pattern=r"^[0-9a-f]{32}$")
    key: str = Field(pattern=r"^[0-9a-f]{64}$", repr=False)


@dataclass(frozen=True)
class TerminalSession:
    """The owner's view. Keep the opaque ticket private and discard it on exit."""

    ticket: str = field(repr=False)
    _pty: PtySession = field(repr=False)

    @property
    def pid(self) -> int:
        return self._pty.pid

    def poll(self) -> int | None:
        """Return the exit status, or None while the child is still running."""
        if self._pty.running:
            return None
        code = self._pty.exit_code
        return code if code is not None else -1

    def wait(self, timeout: float | None = None) -> int | None:
        """Wait until exit or timeout, returning the same status as poll()."""
        self._pty.wait(timeout)
        return self.poll()


def terminal_url(ticket: str, *, pid: int, cwd: Path) -> str | None:
    """Resolve a live ticket, including from another process. Never starts a child.

    Verify against the caller's expected child and directory. Return None on
    mismatch or disconnect. Only the token holder may operate this terminal.
    """
    try:
        ref = _Ticket.model_validate_json(ticket)
        # Never follow redirects, proxies, URLs or hosts supplied in saved state.
        connection = HTTPConnection("127.0.0.1", ref.port, timeout=1)
        try:
            connection.request(
                "GET", f"/api/sessions/{ref.session}", headers={"X-Crossby-Token": ref.key}
            )
            reply = connection.getresponse()
            if reply.status != 200:
                return None
            info = json.loads(reply.read(65536))
        finally:
            connection.close()
        if (
            isinstance(info, dict)
            and info.get("id") == ref.session
            and info.get("pid") == pid
            and info.get("cwd") == str(cwd.resolve())
            and info.get("running") is True
        ):
            return f"http://127.0.0.1:{ref.port}/terminal#{ref.key}"
    except (ValueError, HTTPException, OSError):
        return None
    return None


def _size(fd: int) -> WindowSize:
    from crossby.utils.pty_runner import WindowSize

    cols, rows = os.get_terminal_size(fd)
    return WindowSize(cols=cols or 80, rows=rows or 24)


@contextmanager
def _mirror(session: PtySession, source: int, target: int) -> Iterator[None]:
    """Keep the original shell usable while the owner services its own event loop."""
    import termios
    import tty

    from crossby.utils.pty_runner import SubscriberDesyncError

    stop = threading.Event()
    initial = session.size

    def send() -> None:
        last = initial
        with suppress(OSError):
            while session.running and not stop.is_set():
                ready, _, _ = select.select([source], [], [], 0.08)
                if stop.is_set() or not session.running:
                    return
                current = _size(target)
                # A browser may have resized the shared PTY. Take back geometry
                # on local input or a real window change, not on every tick.
                if current != last or (ready and session.size != current):
                    session.resize(current)
                    last = current
                if ready:
                    chunk = os.read(source, 4096)
                    if not chunk:
                        return
                    session.write(chunk)

    def show(data: bytes) -> bool:
        remaining = memoryview(data)
        while remaining:
            try:
                count = os.write(target, remaining)
            except BlockingIOError:
                if stop.wait(0.04):
                    return False
            else:
                if not count:
                    return False
                remaining = remaining[count:]
        return True

    def receive() -> None:
        with suppress(OSError):
            while True:
                try:
                    for chunk in session.subscribe():
                        if not show(chunk):
                            return
                    return
                except SubscriberDesyncError:
                    # The viewer fell behind. Redraw from fresh scrollback.
                    if stop.is_set() or not show(b"\x1b[2J\x1b[H"):
                        return

    keyboard = threading.Thread(target=send, daemon=True)
    display = threading.Thread(target=receive, daemon=True)
    saved = termios.tcgetattr(source)
    try:
        tty.setraw(source, termios.TCSANOW)
        display.start()
        keyboard.start()
        yield
    finally:
        stop.set()
        try:
            session.close()
            if display.ident is not None:
                # close() ends the subscription. Nonblocking writes cannot
                # hold up restoration or outlive this owner's output handle.
                display.join()
            if keyboard.ident is not None:
                keyboard.join(timeout=1)
        finally:
            # The owner may be an unattended PTY with output waiting to be
            # read. Draining it can block forever even after a clean exit.
            termios.tcsetattr(source, termios.TCSANOW, saved)


@contextmanager
def open_terminal(
    command: Sequence[str], *, cwd: Path, mirror: bool = True
) -> Iterator[TerminalSession]:
    """Launch exactly one local command on a POSIX PTY and own it for this scope.

    By default the parent terminal stays attached. Use mirror=False for a
    browser-only host. Closing a tab never ends the command. Leaving the context
    ends any surviving child, stops the listener and restores the console.
    """
    if not pty_supported():
        raise RuntimeError("Browser terminals require a POSIX pseudo-terminal.")
    from crossby.utils.pty_runner import PtySession, WindowSize
    from crossby.web.server import CrossbyUIServer

    if isinstance(command, (str, bytes)) or not command:
        raise ValueError("Pass the program and its arguments as a nonempty sequence.")
    if mirror and not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise ValueError("A mirrored terminal needs interactive stdin and stdout.")
    root = cwd.resolve(strict=True)
    size = _size(sys.stdout.fileno()) if mirror else WindowSize(cols=80, rows=24)
    with ExitStack() as stack:
        if mirror:
            # dup() would share O_NONBLOCK with the caller's stdin or stdout.
            output = os.open(
                os.ttyname(sys.stdout.fileno()), os.O_WRONLY | os.O_NOCTTY | os.O_NONBLOCK
            )
            stack.callback(os.close, output)
        session = PtySession(list(command), cwd=root, size=size, quiet=mirror)
        stack.callback(session.close)
        key = secrets.token_hex(32)
        server = stack.enter_context(
            CrossbyUIServer(("127.0.0.1", 0), root, key, attachment=session)
        )
        ref = _Ticket(port=server.port, session=session.id, key=key)
        listener = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        listener.start()
        stack.callback(listener.join)
        stack.callback(server.shutdown)
        if mirror:
            stack.enter_context(_mirror(session, sys.stdin.fileno(), output))
        yield TerminalSession(ref.model_dump_json(), session)
