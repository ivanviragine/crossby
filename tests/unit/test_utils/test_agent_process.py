"""``agent_process``: which coding agent the current process runs under.

The walk is tested against a fake process table, so no test depends on the machine's real
process tree. The low-level readers (``ps``, ``/proc``, ``libproc``, ``sysctl``) are covered
through their pure parsers, and on Linux against this very process.
"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

import crossby.api as api
from crossby.models.ai import AIToolID
from crossby.utils import agent_process
from crossby.utils.agent_process import (
    AgentProcess,
    agent_ancestors,
    nearest_agent,
    under_agent,
)

Argv = tuple[str, ...] | None
# pid -> (parent pid, comm, argv, cwd)
Table = dict[int, tuple[int, str, Argv, Path | None]]

ME = 1000  # this process; its parent is the first thing the walk reads


@pytest.fixture
def processes(monkeypatch: pytest.MonkeyPatch) -> Callable[[Table, int], None]:
    """Install a fake process table; the walk starts at the given parent pid."""

    def install(table: Table, parent: int) -> None:
        monkeypatch.setattr(agent_process, "_parent_pid", lambda: parent)
        monkeypatch.setattr(
            agent_process,
            "_parent_and_name",
            lambda pid: (table[pid][0], table[pid][1], False) if pid in table else None,
        )
        monkeypatch.setattr(
            agent_process, "_argv", lambda pid: table[pid][2] if pid in table else None
        )
        monkeypatch.setattr(
            agent_process, "_cwd", lambda pid: table[pid][3] if pid in table else None
        )

    return install


def _tree(*levels: tuple[str, Argv, Path | None]) -> tuple[Table, int]:
    """A chain of processes, outermost first, under a login process (pid 10, parent 1).

    Returns the table and the pid of the innermost, which is this process's parent.
    """
    table: Table = {10: (1, "login", None, None)}
    parent = 10
    for index, (comm, argv, cwd) in enumerate(levels):
        pid = 20 + index
        table[pid] = (parent, comm, argv, cwd)
        parent = pid
    return table, parent


# -- finding the agent -----------------------------------------------------------------


def test_the_nearest_agent_above_a_shell_is_found_with_its_argv_and_cwd(
    processes: Callable[[Table, int], None],
) -> None:
    argv = ("claude", "--resume", "abc")
    table, parent = _tree(
        ("zsh", None, None),
        ("claude", argv, Path("/repo")),
        ("bash", ("bash", "-c", "python x.py"), Path("/repo")),
    )
    processes(table, parent)
    assert nearest_agent() == AgentProcess(21, AIToolID.CLAUDE, argv, Path("/repo"))


def test_agents_are_listed_nearest_first(processes: Callable[[Table, int], None]) -> None:
    # Codex started from a shell that Claude Code started.
    table, parent = _tree(
        ("claude", ("claude",), Path("/outer")),
        ("bash", None, None),
        ("codex", ("codex", "exec"), Path("/inner")),
    )
    processes(table, parent)
    found = agent_ancestors()
    assert [(a.pid, a.tool) for a in found] == [(22, AIToolID.CODEX), (20, AIToolID.CLAUDE)]
    assert nearest_agent() == found[0]


@pytest.mark.parametrize(
    ("comm", "tool"),
    [
        ("claude", AIToolID.CLAUDE),
        ("codex", AIToolID.CODEX),
        ("cursor-agent", AIToolID.CURSOR),
        ("opencode", AIToolID.OPENCODE),
        ("agy", AIToolID.ANTIGRAVITY_CLI),
        ("copilot", AIToolID.COPILOT),
        ("/opt/homebrew/bin/claude", AIToolID.CLAUDE),
        ("/Users/me/.local/bin/Codex", AIToolID.CODEX),
    ],
)
def test_each_agents_program_name_maps_to_its_tool(
    comm: str, tool: AIToolID, processes: Callable[[Table, int], None]
) -> None:
    table, parent = _tree((comm, (comm,), None))
    processes(table, parent)
    found = nearest_agent()
    assert found is not None
    assert found.tool is tool


@pytest.mark.parametrize("comm", ["zsh", "bash", "python3", "agent", "node", "vim", "claude-sync"])
def test_other_programs_are_not_agents(comm: str, processes: Callable[[Table, int], None]) -> None:
    table, parent = _tree((comm, (comm, "x.js"), None))
    processes(table, parent)
    assert nearest_agent() is None
    assert agent_ancestors() == ()


def test_cursor_started_through_node_is_found_by_its_folder(
    processes: Callable[[Table, int], None],
) -> None:
    argv = ("/usr/bin/node", "/x/cursor-agent/index.js")
    table, parent = _tree(("node", argv, Path("/repo")))
    processes(table, parent)
    found = nearest_agent()
    assert found is not None
    assert (found.tool, found.argv) == (AIToolID.CURSOR, argv)


def test_cursor_started_through_bun_is_found_by_its_folder(
    processes: Callable[[Table, int], None],
) -> None:
    table, parent = _tree(("bun", ("bun", "run", "/x/cursor-agent/index.js"), None))
    processes(table, parent)
    found = nearest_agent()
    assert found is not None
    assert found.tool is AIToolID.CURSOR


def test_a_truncated_name_is_replaced_by_the_base_name_of_argv0(
    processes: Callable[[Table, int], None],
) -> None:
    # macOS cuts a name at 15 characters.
    table, parent = _tree(("cursor-agent-ver", ("/opt/cursor-agent", "--x"), None))
    processes(table, parent)
    found = nearest_agent()
    assert found is not None
    assert found.tool is AIToolID.CURSOR


def test_agent_with_the_cursor_folder_in_its_arguments_is_cursor(
    processes: Callable[[Table, int], None],
) -> None:
    table, parent = _tree(("agent", ("agent", "/x/cursor-agent/index.js"), None))
    processes(table, parent)
    found = nearest_agent()
    assert found is not None
    assert found.tool is AIToolID.CURSOR


def test_agent_without_the_cursor_folder_in_its_first_arguments_is_not_cursor(
    processes: Callable[[Table, int], None],
) -> None:
    # Only argv[1:4] are looked at.
    table, parent = _tree(("agent", ("agent", "a", "b", "c", "/x/cursor-agent/index.js"), None))
    processes(table, parent)
    assert nearest_agent() is None


def test_a_name_that_is_not_in_the_table_uses_argv0_only_when_it_is_a_runtime_or_long(
    processes: Callable[[Table, int], None],
) -> None:
    # A short unknown name keeps its own name, whatever argv[0] says.
    table, parent = _tree(("sh", ("claude",), None))
    processes(table, parent)
    assert nearest_agent() is None
    # node, with argv[0] naming the real program, is that program.
    table, parent = _tree(("node", ("claude", "--x"), None))
    processes(table, parent)
    found = nearest_agent()
    assert found is not None
    assert found.tool is AIToolID.CLAUDE


def test_a_name_from_libproc_prefers_argv0(monkeypatch: pytest.MonkeyPatch) -> None:
    # libproc's short name can be a version string; argv[0] is the program.
    monkeypatch.setattr(agent_process, "_argv", lambda _pid: ("/x/bin/claude", "--y"))
    assert agent_process._program_name(5, "2.1.322", True) == "claude"
    assert agent_process._program_name(5, "2.1.322", False) == "2.1.322"
    monkeypatch.setattr(agent_process, "_argv", lambda _pid: None)
    assert agent_process._program_name(5, "2.1.322", True) == "2.1.322"


def test_an_agent_whose_argv_and_cwd_cannot_be_read_is_still_found(
    processes: Callable[[Table, int], None],
) -> None:
    table, parent = _tree(("claude", None, None))
    processes(table, parent)
    assert nearest_agent() == AgentProcess(20, AIToolID.CLAUDE, None, None)


# -- the walk's limits -----------------------------------------------------------------


def test_the_walk_includes_the_process_whose_parent_is_init_and_stops(
    processes: Callable[[Table, int], None],
) -> None:
    # A daemonized agent: its parent is init.
    processes({20: (1, "claude", ("claude",), None), 1: (0, "launchd", None, None)}, 20)
    assert [a.pid for a in agent_ancestors()] == [20]
    assert [pid for pid, _ in agent_process._ancestors()] == [20]


def test_the_walk_stops_after_64_levels_on_a_cycle(
    processes: Callable[[Table, int], None],
) -> None:
    processes({5: (6, "zsh", None, None), 6: (5, "bash", None, None)}, 5)
    assert len(list(agent_process._ancestors())) == 64
    assert nearest_agent() is None
    assert under_agent({}) is False


def test_the_walk_stops_at_a_process_that_cannot_be_read(
    processes: Callable[[Table, int], None],
) -> None:
    # 30's parent (25) is missing: the walk ends there, without reaching the agent above it.
    processes(
        {30: (25, "zsh", None, None), 20: (10, "claude", ("claude",), None)},
        30,
    )
    assert nearest_agent() is None


# -- under_agent -----------------------------------------------------------------------


def test_nothing_above_this_process_means_not_under_an_agent(
    processes: Callable[[Table, int], None],
) -> None:
    table, parent = _tree(("zsh", None, None), ("bash", None, None))
    processes(table, parent)
    assert nearest_agent() is None
    assert under_agent({}) is False


def test_an_agent_above_means_under_an_agent(processes: Callable[[Table, int], None]) -> None:
    table, parent = _tree(("claude", ("claude",), None), ("bash", None, None))
    processes(table, parent)
    assert under_agent({}) is True


def test_an_unreadable_parent_counts_as_under_an_agent(
    processes: Callable[[Table, int], None],
) -> None:
    processes({}, 99)
    assert under_agent({}) is True


@pytest.mark.parametrize(
    "env",
    [
        {"CLAUDECODE": "1"},
        {"AI_AGENT": "cursor"},
        {"CODEX_THREAD_ID": "019cb497"},
        {"CODEX_SANDBOX": "seatbelt"},
    ],
)
def test_each_environment_marker_alone_means_under_an_agent(
    env: dict[str, str], processes: Callable[[Table, int], None]
) -> None:
    table, parent = _tree(("zsh", None, None))
    processes(table, parent)
    assert under_agent(env) is True


@pytest.mark.parametrize(
    "env",
    [{"CLAUDECODE": "0"}, {"CLAUDECODE": ""}, {"AI_AGENT": ""}, {"CODEX_SANDBOX": ""}, {"X": "1"}],
)
def test_a_marker_that_is_off_or_empty_does_not_count(
    env: dict[str, str], processes: Callable[[Table, int], None]
) -> None:
    table, parent = _tree(("zsh", None, None))
    processes(table, parent)
    assert under_agent(env) is False


def test_under_agent_reads_the_process_environment_by_default(
    monkeypatch: pytest.MonkeyPatch, processes: Callable[[Table, int], None]
) -> None:
    table, parent = _tree(("zsh", None, None))
    processes(table, parent)
    for key in ("CLAUDECODE", "AI_AGENT", "CODEX_THREAD_ID", "CODEX_SANDBOX"):
        monkeypatch.delenv(key, raising=False)
    assert under_agent() is False
    monkeypatch.setenv("CODEX_THREAD_ID", "abc")
    assert under_agent() is True


def test_parent_program_reports_the_immediate_launcher(
    processes: Callable[[Table, int], None],
) -> None:
    table, parent = _tree(
        ("claude", ("claude",), None),
        ("/usr/local/bin/uv", ("claude", "run"), None),
    )
    processes(table, parent)
    assert api.parent_program() == "uv"


def test_parent_program_returns_none_when_unreadable(
    processes: Callable[[Table, int], None],
) -> None:
    processes({}, 99)
    assert api.parent_program() is None


# -- the readers: pure parsers ---------------------------------------------------------


def test_proc_stat_takes_the_name_between_the_first_and_last_parenthesis() -> None:
    assert agent_process._parse_stat("123 (claude) S 45 123 123 0 -1") == (45, "claude")
    assert agent_process._parse_stat("123 (my (odd) name) R 7 1 1 0 -1") == (7, "my (odd) name")


@pytest.mark.parametrize("text", ["", "no parentheses", "1 (x) S", "1 (x) S notanumber"])
def test_a_malformed_proc_stat_is_unreadable(text: str) -> None:
    assert agent_process._parse_stat(text) is None


def test_libproc_bsdinfo_has_the_parent_at_16_and_the_name_at_48() -> None:
    raw = bytearray(136)
    raw[16:20] = (4321).to_bytes(4, sys.byteorder)
    raw[48 : 48 + 6] = b"claude"
    assert agent_process._parse_bsdinfo(bytes(raw)) == (4321, "claude")
    assert agent_process._parse_bsdinfo(b"short") is None


def _procargs2(argc: int, executable: bytes, arguments: list[bytes], pad: int = 3) -> bytes:
    return (
        argc.to_bytes(4, sys.byteorder, signed=True)
        + executable
        + b"\0" * pad
        + b"\0".join(arguments)
        + b"\0"
        + b"HOME=/Users/me\0PATH=/usr/bin\0"
    )


def test_procargs2_gives_argc_arguments_after_the_executable_and_its_padding() -> None:
    data = _procargs2(3, b"/usr/bin/node", [b"node", b"/x/cursor-agent/index.js", b"--flag"])
    assert agent_process._parse_procargs2(data) == ("node", "/x/cursor-agent/index.js", "--flag")


def test_procargs2_does_not_read_into_the_environment() -> None:
    data = _procargs2(1, b"/bin/claude", [b"claude"])
    assert agent_process._parse_procargs2(data) == ("claude",)


@pytest.mark.parametrize("data", [b"", b"\x01\x00", (0).to_bytes(4, sys.byteorder) + b"x\0"])
def test_a_malformed_procargs2_is_unreadable(data: bytes) -> None:
    assert agent_process._parse_procargs2(data) is None


# -- the readers: ps and lsof ----------------------------------------------------------


@pytest.fixture
def programs(monkeypatch: pytest.MonkeyPatch) -> None:
    """``ps`` and ``lsof`` exist in the safe folders, wherever the test runs."""
    monkeypatch.setattr(shutil, "which", lambda name, path=None: f"/usr/bin/{name}")


def _fake_run(stdout: str, returncode: int = 0) -> Callable[..., subprocess.CompletedProcess[str]]:
    def run(command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(command, returncode, stdout=stdout, stderr="")

    return run


@pytest.mark.usefixtures("programs")
def test_ps_gives_the_first_word_as_the_parent_and_the_rest_as_the_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(subprocess, "run", _fake_run("  4321 /Applications/My App/agent\n"))
    assert agent_process._ps(7) == (4321, "/Applications/My App/agent")


@pytest.mark.usefixtures("programs")
@pytest.mark.parametrize("stdout", ["", "   \n", "4321\n", "abc claude\n"])
def test_unusable_ps_output_is_unreadable(stdout: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(subprocess, "run", _fake_run(stdout))
    assert agent_process._ps(7) is None


@pytest.mark.usefixtures("programs")
def test_ps_failing_or_missing_or_hanging_is_unreadable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(subprocess, "run", _fake_run("1 x\n", returncode=1))
    assert agent_process._ps(7) is None

    def missing(*_a: object, **_k: object) -> None:
        raise FileNotFoundError("ps")

    def hangs(*_a: object, **_k: object) -> None:
        raise subprocess.TimeoutExpired("ps", 5)

    for failure in (missing, hangs):
        monkeypatch.setattr(subprocess, "run", failure)
        assert agent_process._ps(7) is None


@pytest.mark.usefixtures("programs")
def test_lsof_gives_the_line_that_starts_with_n_slash(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        Path, "resolve", lambda self, strict=False: (_ for _ in ()).throw(OSError("no /proc"))
    )
    monkeypatch.setattr(subprocess, "run", _fake_run("p4321\nfcwd\nn/Users/me/project\n"))
    assert agent_process._cwd(4321) == Path("/Users/me/project")


# -- the readers cannot be redirected through the environment -----------------------------


def test_the_in_process_readers_come_before_ps(monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden(_pid: int) -> tuple[int, str]:
        raise AssertionError("ps must not be asked when an in-process reader answers")

    monkeypatch.setattr(agent_process, "_ps", forbidden)
    monkeypatch.setattr(agent_process, "_proc_stat", lambda _pid: (5, "claude"))
    monkeypatch.setattr(agent_process, "_libproc", lambda _pid: (6, "other"))
    assert agent_process._parent_and_name(9) == (5, "claude", False)
    monkeypatch.setattr(agent_process, "_proc_stat", lambda _pid: None)
    assert agent_process._parent_and_name(9) == (6, "other", True)


def test_ps_is_the_last_resort(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(agent_process, "_proc_stat", lambda _pid: None)
    monkeypatch.setattr(agent_process, "_libproc", lambda _pid: None)
    monkeypatch.setattr(agent_process, "_ps", lambda _pid: (9, "zsh"))
    assert agent_process._parent_and_name(1) == (9, "zsh", False)
    monkeypatch.setattr(agent_process, "_ps", lambda _pid: None)
    assert agent_process._parent_and_name(1) is None


def test_a_system_program_runs_by_absolute_path_with_a_scrubbed_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PATH", "/evil/bin")
    monkeypatch.setenv("LD_PRELOAD", "/evil/lib.so")
    monkeypatch.setenv("DYLD_INSERT_LIBRARIES", "/evil/lib.dylib")
    looked_up: list[tuple[str, str | None]] = []
    ran: list[tuple[list[str], dict[str, str]]] = []

    def which(name: str, path: str | None = None) -> str:
        looked_up.append((name, path))
        return f"/usr/bin/{name}"

    def run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        ran.append((command, kwargs["env"]))  # type: ignore[arg-type]
        return subprocess.CompletedProcess(command, 0, stdout="1 launchd\n", stderr="")

    monkeypatch.setattr(shutil, "which", which)
    monkeypatch.setattr(subprocess, "run", run)
    assert agent_process._ps(7) == (1, "launchd")
    assert looked_up == [("ps", agent_process._SAFE_PATH)]
    command, environment = ran[0]
    assert command[0] == "/usr/bin/ps"
    assert environment == {"PATH": agent_process._SAFE_PATH, "LC_ALL": "C"}


def test_a_program_that_is_not_in_the_system_folders_is_never_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def forbidden(*_a: object, **_k: object) -> None:
        raise AssertionError("nothing may run when the program is not in the system folders")

    monkeypatch.setattr(shutil, "which", lambda name, path=None: None)
    monkeypatch.setattr(subprocess, "run", forbidden)
    assert agent_process._ps(7) is None
    assert agent_process._run(["lsof", "-p", "1"]) is None


@pytest.mark.skipif(sys.platform == "win32", reason="needs a POSIX ps")
def test_a_fake_ps_first_on_path_cannot_forge_the_parent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if shutil.which("ps", path=agent_process._SAFE_PATH) is None:
        pytest.skip("no ps in the system folders")
    fake = tmp_path / "ps"
    fake.write_text("#!/bin/sh\necho '1 forged-init'\n", encoding="utf-8")
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ.get('PATH', '')}")
    found = agent_process._ps(os.getpid())
    assert found is not None
    assert found[0] == os.getppid()
    assert found[1] != "forged-init"


# -- the readers: this process, on Linux -----------------------------------------------

linux = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="reads /proc")


@linux
def test_proc_stat_reads_this_process() -> None:
    found = agent_process._proc_stat(os.getpid())
    assert found is not None
    assert found[0] == os.getppid()


@linux
def test_proc_cmdline_is_this_processs_command_line() -> None:
    assert agent_process._argv(os.getpid()) == tuple(sys.orig_argv)


@linux
def test_proc_cwd_is_this_processs_working_directory() -> None:
    assert agent_process._cwd(os.getpid()) == Path.cwd().resolve()


@linux
def test_a_process_that_does_not_exist_is_unreadable() -> None:
    gone = 2**22 + 12345
    assert agent_process._proc_stat(gone) is None
    assert agent_process._argv(gone) is None


# -- exports ---------------------------------------------------------------------------


def test_the_process_helpers_are_exported_from_crossby_api() -> None:
    names = ("AgentProcess", "agent_ancestors", "nearest_agent", "parent_program", "under_agent")
    assert set(names) <= set(api.__all__)
    assert [getattr(api, name) for name in names] == [
        getattr(agent_process, name) for name in names
    ]
