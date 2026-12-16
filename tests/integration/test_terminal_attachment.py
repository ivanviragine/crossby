"""A context owns the PTY. Missing, stale and disconnected clients never start a child."""

from __future__ import annotations

import base64
import json
import os
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from http.client import HTTPConnection, HTTPResponse
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from crossby import api

pytestmark = pytest.mark.skipif(not api.pty_supported(), reason="requires POSIX terminals")

ECHO = """
import os, signal, sys
assert os.isatty(0) and os.isatty(1)
def status(prefix):
    cols, rows = os.get_terminal_size()
    print(f"{prefix} {os.getpid()} {cols}x{rows}", flush=True)
signal.signal(signal.SIGINT, lambda *_: status("Interrupted"))
status("Started")
for line in sys.stdin:
    if line.strip() == "done":
        sys.exit(17)
    status("Received " + line.strip())
"""


@contextmanager
def request(
    url: str, path: str, method: str = "GET", *, origin: str = "", **values: object
) -> Iterator[HTTPResponse]:
    parsed = urlsplit(url)
    assert parsed.hostname == "127.0.0.1" and parsed.port
    headers = {"X-Crossby-Token": parsed.fragment}
    if origin:
        headers["Origin"] = origin
    connection = HTTPConnection(parsed.hostname, parsed.port, timeout=5)
    try:
        connection.request(method, path, json.dumps(values) if values else None, headers)
        with connection.getresponse() as reply:
            yield reply
    finally:
        connection.close()


def until(stream: HTTPResponse, marker: bytes) -> bytes:
    result = b""
    while marker not in result:
        frame = stream.readline()
        assert frame, result
        if frame.startswith(b"data: "):
            data = json.loads(frame[6:])
            if "chunk" in data:
                result += base64.b64decode(data["chunk"])
    return result


def send(url: str, path: str, **values: object) -> None:
    with request(url, path, "POST", **values) as result:
        assert result.status == 200


def session_path(url: str, pid: int) -> str:
    with request(url, "/api/sessions") as listing:
        [info] = json.load(listing)["sessions"]
    assert info["pid"] == pid and not info["command"]
    return "/api/sessions/" + info["id"]


def test_attach_resize_reconnect_exit(tmp_path: Path) -> None:
    with api.open_terminal([sys.executable, "-c", ECHO], cwd=tmp_path, mirror=False) as child:
        pid, ticket = child.pid, child.ticket
        assert child.poll() is None and child.wait(0.01) is None
        url = api.terminal_url(ticket, pid=pid, cwd=tmp_path)
        assert url and urlsplit(url).path == "/terminal" and not urlsplit(url).query
        assert urlsplit(url).fragment not in repr(child)
        assert not api.terminal_url(ticket, pid=pid + 1, cwd=tmp_path)
        assert not api.terminal_url(ticket, pid=pid, cwd=tmp_path.parent)
        assert not api.terminal_url("not a ticket", pid=pid, cwd=tmp_path)
        path = session_path(url, pid)
        with request(url, "/api/stream") as stream:
            until(stream, f"Started {pid} 80x24".encode())
            send(url, path + "/resize", cols=107, rows=37)
            send(url, path + "/input", data="Olá\n")
            until(stream, f"Received Olá {pid} 107x37".encode())
        # A second viewer gets the backlog and a live input channel on the same PTY.
        assert api.terminal_url(ticket, pid=pid, cwd=tmp_path) == url
        with request(url, "/api/stream") as again:
            until(again, f"Received Olá {pid}".encode())
            send(url, path + "/input", data="another tab\n")
            until(again, f"Received another tab {pid} 107x37".encode())
            send(url, path + "/input", data="done\n")
            assert b"event: exit" in again.read()
        assert child.wait(2) == child.poll() == 17
        assert not api.terminal_url(ticket, pid=pid, cwd=tmp_path)
    assert not api.terminal_url(ticket, pid=pid, cwd=tmp_path)


def test_attachment_is_scoped_and_owner_closes_the_child(tmp_path: Path) -> None:
    with api.open_terminal([sys.executable, "-c", ECHO], cwd=tmp_path, mirror=False) as child:
        url = api.terminal_url(child.ticket, pid=child.pid, cwd=tmp_path)
        assert url
        path = session_path(url, child.pid)
        for target in ("/terminal", "/terminal/", "/terminal?view=wide"):
            with request(url, target) as page:
                assert page.status == 200
                assert "127.0.0.1:" in page.headers["Content-Security-Policy"]
                assert urlsplit(url).fragment.encode() not in page.read()
        for method, target in (
            ("GET", "/api/directories"),
            ("GET", "/api/tools"),
            ("POST", "/api/sessions"),
            ("POST", "/api/sessions/other/input"),
            ("DELETE", path),
        ):
            with request(url, target, method, data="done\n") as response:
                assert response.status == 404
        with request(url + "wrong", path + "/input", "POST", data="done\n") as response:
            assert response.status == 401
        with request(
            url, path + "/input", "POST", origin="https://example.org", data="done\n"
        ) as result:
            assert result.status == 403
        assert session_path(url, child.pid) == path and child.poll() is None
    assert child.poll() is not None
    with pytest.raises(ProcessLookupError):
        os.kill(child.pid, 0)


@pytest.mark.parametrize("overflow", [False, True])
def test_real_parent_terminal_and_browser_share_the_child(tmp_path: Path, overflow: bool) -> None:
    import pexpect

    owner = """
import sys, termios
from pathlib import Path
from crossby import api
root = Path(sys.argv[1])
if sys.argv[3] == "True":
    from crossby.utils.pty_runner import PtySession, SubscriberDesyncError
    original = PtySession.subscribe
    def slow_once(self):
        PtySession.subscribe = original
        raise SubscriberDesyncError()
    PtySession.subscribe = slow_once
before = termios.tcgetattr(0)
with api.open_terminal([sys.executable, "-c", sys.argv[2]], cwd=root) as child:
    (root/"ref").write_text(child.ticket)
    print(f"Attachment ready {child.pid}", flush=True)
    assert child.wait(15) == 17
(root/"restored").touch()
print("Parent waiting", flush=True)
assert input() == "back in the parent"
# macOS keeps its temporary PENDIN bit until the first canonical read.
assert termios.tcgetattr(0) == before
print("Restored", flush=True)
"""
    with pexpect.spawn(
        sys.executable,
        ["-c", owner, str(tmp_path), ECHO, str(overflow)],
        encoding="utf-8",
        dimensions=(34, 112),
        timeout=8,
    ) as console:
        console.expect(r"Attachment ready (\d+)")
        pid = int(console.match.group(1))
        ticket = (tmp_path / "ref").read_text()
        url = api.terminal_url(ticket, pid=pid, cwd=tmp_path)
        assert url
        path = session_path(url, pid)
        send(url, path + "/input", data="browser\n")
        console.expect(f"Received browser {pid} 112x34")
        console.setwinsize(44, 126)
        console.sendline("console")
        console.expect(f"Received console {pid} 126x44")
        console.sendcontrol("c")
        console.expect(f"Interrupted {pid}")
        console.sendline("done")
        # An unattended owner may not be reading its terminal during browser use.
        deadline = time.monotonic() + 4
        while not (tmp_path / "restored").exists():
            assert time.monotonic() < deadline, "terminal restoration blocked on console output"
            time.sleep(0.05)
        console.expect("Parent waiting")
        assert console.getecho()
        console.sendline("back in the parent")
        console.expect("Restored")
        console.expect(pexpect.EOF)
        console.close()
        assert console.exitstatus == 0
    assert api.terminal_url(ticket, pid=pid, cwd=tmp_path) is None


@pytest.mark.parametrize("configured", [True, False])
def test_unattended_console_releases_the_output_worker_before_return(
    tmp_path: Path, configured: bool
) -> None:
    import pexpect

    owner = """
import os, sys, threading
from pathlib import Path
import structlog
from crossby import api
if sys.argv[2] == "True":
    structlog.configure(logger_factory=structlog.ReturnLoggerFactory())
root = Path(sys.argv[1])
workers = set(threading.enumerate())
blocking = os.get_blocking(1)
command = [sys.executable, "-c", "import sys; sys.stdout.write('x' * 1048576)"]
with api.open_terminal(command, cwd=root) as child:
    assert os.get_blocking(1) == blocking
    assert child.wait(10) == 0
assert os.get_blocking(1) == blocking
(root / 'workers').write_text(', '.join(t.name for t in threading.enumerate() if t not in workers))
"""
    with pexpect.spawn(
        sys.executable, ["-c", owner, str(tmp_path), str(configured)], timeout=15
    ) as console:
        # Do not drain any output until the parent has left the context.
        deadline = time.monotonic() + 15
        while console.isalive() and not (tmp_path / "workers").exists():
            assert time.monotonic() < deadline, "console output blocked shutdown"
            time.sleep(0.05)
        assert (tmp_path / "workers").read_text() == ""
        console.expect(pexpect.EOF)
        console.close()
        assert console.exitstatus == 0


@pytest.mark.skipif(sys.platform != "darwin", reason="Darwin system waitid")
def test_mac_without_python_waitid_keeps_the_exact_exit_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delattr(os, "waitid", raising=False)
    with api.open_terminal(
        [sys.executable, "-c", "raise SystemExit(17)"], cwd=tmp_path, mirror=False
    ) as child:
        assert child.wait(5) == 17
        # Still reserved for the owner's final process group cleanup.
        os.kill(child.pid, 0)
    with pytest.raises(ProcessLookupError):
        os.kill(child.pid, 0)
