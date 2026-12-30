"""Exercise process-group cleanup without sleeping to see whether a child survived."""

import os
import select
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def spawning_command(tmp_path: Path, *, stall: bool) -> Iterator[str]:
    """Yield a Python script and verify its child releases its pipe on exit."""
    path = tmp_path / "child-status"
    os.mkfifo(path)
    reader = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    try:
        # Only the child retains the write end after launch. A ready byte proves
        # spawn succeeded, then EOF proves cleanup even for an unreaped zombie.
        yield f"""#!{sys.executable}
import subprocess, sys, time
with open({str(path)!r}, "wb", buffering=0) as pipe:
    subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(30)"],
        stdin=subprocess.DEVNULL, stdout=pipe, stderr=subprocess.DEVNULL,
    )
    pipe.write(b"1")
print("probe 1.2.3", flush=True)
if {stall}:
    time.sleep(30)
"""
        assert os.read(reader, 1) == b"1", "probe never launched its helper"
        assert select.select([reader], [], [], 2)[0], "helper outlived its process group"
        assert os.read(reader, 1) == b""
    finally:
        os.close(reader)
