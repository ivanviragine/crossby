"""Which coding agent, if any, the current process runs under.

A program started by a coding agent often needs to know which agent that is, and how the
agent was started: to tell whether a terminal prompt is really the user's, or to read the
agent's flags. This walks up the process tree from the caller, recognizing each agent by
its program name, and reads each one's argv and working directory.

It reads; it decides nothing. What counts as approval stays with the caller. Everything is
best effort and never raises: a process that cannot be read is skipped, and the walk stops.
Linux reads ``/proc``, macOS reads ``libproc`` and ``sysctl`` through ``ctypes``, and ``ps``
and ``lsof`` are the fallbacks.

The process this runs in was started by the agent, which controls its environment, so what
is read must not depend on it: the in-process sources come first, and the fallbacks run by
absolute path from fixed system folders with a scrubbed environment, so a ``ps`` placed on
``PATH`` or a library preloaded through ``LD_PRELOAD`` cannot forge the answer. A process
that has detached from the agent (a daemon, reparented to ``init``) is no longer below it,
and the environment markers ``under_agent`` also reads are things a process can clear.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path

from crossby.models.ai import AIToolID

__all__ = ["AgentProcess", "agent_ancestors", "nearest_agent", "parent_program", "under_agent"]

_MAX_LEVELS = 64
_COMMAND_TIMEOUT_SECONDS = 5.0
# Where ``ps`` and ``lsof`` are looked for, and the whole environment they run with.
_SAFE_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"
_SAFE_ENVIRONMENT = {"PATH": _SAFE_PATH, "LC_ALL": "C"}
# macOS truncates a process's short name at 15 characters, so a longer one is cut off.
_TRUNCATED_NAME_LENGTH = 15

# The base name of an agent's program, lowercased, and the agent it is.
_TOOLS: Mapping[str, AIToolID] = {
    "claude": AIToolID.CLAUDE,
    "codex": AIToolID.CODEX,
    "cursor-agent": AIToolID.CURSOR,
    "grok": AIToolID.GROK,
    "opencode": AIToolID.OPENCODE,
    "agy": AIToolID.ANTIGRAVITY_CLI,
    "copilot": AIToolID.COPILOT,
}
# Cursor's agent runs as ``agent`` or through a JavaScript runtime, with its own folder among
# the first arguments (``node /x/cursor-agent/index.js``).
_CURSOR_LAUNCHERS = frozenset({"agent", "agent-host", "cursor-agent", "node", "bun"})
_CURSOR_MARKER = "/cursor-agent/"
# A name that says nothing about the program: the real one is in argv[0].
_RUNTIMES = frozenset({"node", "bun"})

# Environment variables that say an agent started this process, without looking at the tree:
# CLAUDECODE=1, or any of these set and not empty.
_AGENT_VARIABLES = ("AI_AGENT", "CODEX_THREAD_ID", "CODEX_SANDBOX")

# The size of macOS's ``struct proc_bsdinfo``.
_BSDINFO_SIZE = 136


@dataclass(frozen=True)
class AgentProcess:
    """A coding agent above the current process."""

    pid: int
    tool: AIToolID
    argv: tuple[str, ...] | None
    """The agent's own command line; ``None`` when it could not be read."""
    cwd: Path | None
    """The agent's working directory; ``None`` when it could not be read."""


def agent_ancestors() -> tuple[AgentProcess, ...]:
    """The coding agents above this process, nearest first."""
    return tuple(_agents())


def nearest_agent() -> AgentProcess | None:
    """The coding agent closest above this process, or ``None`` when there is none."""
    return next(_agents(), None)


def parent_program() -> str | None:
    """The OS-reported short name of the immediate parent, or ``None`` when unavailable."""
    found = _parent_and_name(_parent_pid())
    if found is None:
        return None
    return os.path.basename(found[1].strip()) or None


def under_agent(env: Mapping[str, str] | None = None) -> bool:
    """Whether this process runs under a coding agent, as far as can be told.

    True when the environment says so (``CLAUDECODE=1``, or ``AI_AGENT``, ``CODEX_THREAD_ID``
    or ``CODEX_SANDBOX`` set and not empty), when not even the parent process can be read (an
    unreadable tree is not proof of a user), or when any ancestor is an agent. ``env``
    defaults to the process environment.
    """
    environment = os.environ if env is None else env
    if environment.get("CLAUDECODE") == "1" or any(environment.get(k) for k in _AGENT_VARIABLES):
        return True
    if _parent_and_name(_parent_pid()) is None:
        return True
    return nearest_agent() is not None


# -- the walk ---------------------------------------------------------------------------


def _parent_pid() -> int:
    return os.getppid()


def _agents() -> Iterator[AgentProcess]:
    for pid, name in _ancestors():
        argv = _argv(pid) if name in _CURSOR_LAUNCHERS else None
        tool = _tool_for(name, argv)
        if tool is None:
            continue
        yield AgentProcess(pid, tool, argv if argv is not None else _argv(pid), _cwd(pid))


def _ancestors() -> Iterator[tuple[int, str]]:
    """``(pid, program name)`` of each process above this one, nearest first.

    Stops after 64 levels (so a loop in a broken table ends), when a process cannot be read,
    and after the process whose parent is ``init`` or lower.
    """
    pid = _parent_pid()
    for _ in range(_MAX_LEVELS):
        found = _parent_and_name(pid)
        if found is None:
            return
        parent, comm, short = found
        yield pid, _program_name(pid, comm, short)
        if parent <= 1:
            return
        pid = parent


def _program_name(pid: int, comm: str, short_name: bool) -> str:
    """The base name of the program, lowercased.

    ``comm`` is what the process table calls it. A name that is only a short or truncated name
    (``short_name``, from ``libproc``, which can hold a version string), a JavaScript runtime,
    or one that macOS cut off at 15 characters, is replaced by the base name of ``argv[0]``.
    """
    if comm.endswith("/.grok/bin/agent-host"):
        return "grok"
    base = os.path.basename(comm).lower()
    unhelpful = short_name or (
        base not in _TOOLS and (base in _RUNTIMES or len(base) >= _TRUNCATED_NAME_LENGTH)
    )
    if unhelpful:
        argv = _argv(pid)
        if argv and argv[0]:
            return os.path.basename(argv[0]).lower()
    return base


def _tool_for(name: str, argv: tuple[str, ...] | None) -> AIToolID | None:
    if name in _CURSOR_LAUNCHERS and argv and argv[0].endswith("/.grok/bin/agent-host"):
        return AIToolID.GROK
    if name in _TOOLS:
        return _TOOLS[name]
    if name in _CURSOR_LAUNCHERS and argv and any(_CURSOR_MARKER in word for word in argv[1:4]):
        return AIToolID.CURSOR
    return None


# -- reading a process ------------------------------------------------------------------


def _parent_and_name(pid: int) -> tuple[int, str, bool] | None:
    """``(parent pid, name, whether the name is only libproc's short name)``, or ``None``."""
    # The in-process readers first: they cannot be redirected through the environment.
    found = _proc_stat(pid)
    if found is not None:
        return found[0], found[1], False
    found = _libproc(pid)
    if found is not None:
        return found[0], found[1], True
    found = _ps(pid)
    if found is not None:
        return found[0], found[1], False
    return None


def _run(command: list[str]) -> str | None:
    """The standard output of a system program, or ``None`` when it fails, is missing or hangs.

    The program is found in fixed system folders only and runs with a scrubbed environment.
    """
    program = shutil.which(command[0], path=_SAFE_PATH)
    if program is None:
        return None
    try:
        done = subprocess.run(
            [program, *command[1:]],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=_COMMAND_TIMEOUT_SECONDS,
            check=False,
            env=_SAFE_ENVIRONMENT,
        )
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    return done.stdout if done.returncode == 0 else None


def _ps(pid: int) -> tuple[int, str] | None:
    """The parent and the name from ``ps``: its first word and the rest of the line."""
    output = _run(["ps", "-ww", "-o", "ppid=,comm=", "-p", str(pid)])
    if not output:
        return None
    lines = output.strip().splitlines()
    words = lines[0].split(None, 1) if lines else []
    if len(words) < 2 or not words[0].isdigit():
        return None
    return int(words[0]), words[1].strip()


def _proc_stat(pid: int) -> tuple[int, str] | None:
    """The parent and the name from ``/proc/PID/stat`` (Linux)."""
    try:
        text = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    return _parse_stat(text)


def _parse_stat(text: str) -> tuple[int, str] | None:
    """``pid (name) state ppid ...``: the name sits between the first ``(`` and the last
    ``)`` and may itself hold parentheses; the parent is the second field after it."""
    start, end = text.find("("), text.rfind(")")
    if start < 0 or end < start:
        return None
    fields = text[end + 1 :].split()
    if len(fields) < 2 or not fields[1].lstrip("-").isdigit():
        return None
    return int(fields[1]), text[start + 1 : end]


def _libproc(pid: int) -> tuple[int, str] | None:
    """The parent and the short name from ``libproc.proc_pidinfo`` (macOS)."""
    if sys.platform != "darwin":
        return None
    try:
        import ctypes

        library = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True)
        library.proc_pidinfo.argtypes = [
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_uint64,
            ctypes.c_void_p,
            ctypes.c_int,
        ]
        library.proc_pidinfo.restype = ctypes.c_int
        buffer = ctypes.create_string_buffer(_BSDINFO_SIZE)
        # Flavor 3 is PROC_PIDTBSDINFO.
        if library.proc_pidinfo(pid, 3, 0, buffer, _BSDINFO_SIZE) < _BSDINFO_SIZE:
            return None
    except (OSError, AttributeError, ValueError):
        return None
    return _parse_bsdinfo(buffer.raw)


def _parse_bsdinfo(raw: bytes) -> tuple[int, str] | None:
    """``struct proc_bsdinfo``: the parent is the ``uint32`` at byte 16, the name is bytes 48-64."""
    if len(raw) < 64:
        return None
    parent = int.from_bytes(raw[16:20], sys.byteorder)
    return parent, raw[48:64].split(b"\0", 1)[0].decode("utf-8", errors="replace")


def _argv(pid: int) -> tuple[str, ...] | None:
    """The process's command line, or ``None`` when it cannot be read."""
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return _macos_argv(pid)
    if not raw:
        return _macos_argv(pid)
    parts = raw.split(b"\0")
    if parts and parts[-1] == b"":
        parts.pop()
    return tuple(part.decode("utf-8", errors="replace") for part in parts)


def _macos_argv(pid: int) -> tuple[str, ...] | None:
    """The command line from ``sysctl`` ``KERN_PROCARGS2`` (macOS)."""
    if sys.platform != "darwin":
        return None
    try:
        import ctypes

        libc = ctypes.CDLL(None, use_errno=True)
        # CTL_KERN, KERN_PROCARGS2, pid.
        name = (ctypes.c_int * 3)(1, 49, pid)
        size = ctypes.c_size_t(0)
        if libc.sysctl(name, 3, None, ctypes.byref(size), None, 0) != 0 or size.value == 0:
            return None
        buffer = ctypes.create_string_buffer(size.value)
        if libc.sysctl(name, 3, buffer, ctypes.byref(size), None, 0) != 0:
            return None
    except (OSError, AttributeError, ValueError):
        return None
    return _parse_procargs2(buffer.raw[: size.value])


def _parse_procargs2(data: bytes) -> tuple[str, ...] | None:
    """``KERN_PROCARGS2``: ``argc`` as an ``int32``, the executable path, NUL padding, then
    ``argc`` arguments separated by NUL (the environment follows)."""
    if len(data) < 4:
        return None
    argc = int.from_bytes(data[:4], sys.byteorder, signed=True)
    rest = data[4:]
    path_end = rest.find(b"\0")
    if argc <= 0 or path_end < 0:
        return None
    start = path_end
    while start < len(rest) and rest[start] == 0:
        start += 1
    arguments = rest[start:].split(b"\0")[:argc]
    return tuple(argument.decode("utf-8", errors="replace") for argument in arguments)


def _cwd(pid: int) -> Path | None:
    """The process's working directory, or ``None`` when it cannot be read."""
    try:
        return Path(f"/proc/{pid}/cwd").resolve(strict=True)
    except OSError:
        pass
    output = _run(["lsof", "-a", "-p", str(pid), "-d", "cwd", "-Fn"])
    for line in (output or "").splitlines():
        if line.startswith("n/"):
            return Path(line[1:])
    return None
