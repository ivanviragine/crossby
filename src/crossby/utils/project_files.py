"""A project's file list, for tools that cannot search for files themselves.

Antigravity CLI has no search or list tool in a read-only headless session, so it can only
open paths it already knows. A caller that would rather give it the list than allow search
commands puts this in the prompt; ``ask`` sends a prompt exactly as written.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

__all__ = ["project_files"]

_GIT_TIMEOUT_SECONDS = 20.0
_SKIPPED_DIRS = frozenset({"node_modules", "__pycache__", "venv", "dist", "build", "target"})
# The walk stops after this many files per wanted path: enough to sort a large project's
# shallow files first, not enough to read a huge tree to the end.
_WALK_FACTOR = 50


def project_files(root: Path, limit: int = 300) -> tuple[list[str], int]:
    """Up to ``limit`` paths under ``root``, and how many there are in all.

    Paths are relative to ``root``, POSIX strings, shallowest first and then alphabetical. A
    name that is not valid UTF-8 comes back as the file system decodes it (with surrogate
    escapes on Unix), so it can still be used to open its file.
    In a Git checkout, or in a folder inside one such as a monorepo package, the list is what
    Git knows under ``root``: tracked files and untracked files that are not ignored, leaving
    out tracked paths that are gone from disk or are now directories. Elsewhere, or when Git
    fails, it is a walk that skips hidden files and folders and common dependency and build
    folders (``node_modules``, ``__pycache__``, ``venv``, ``dist``, ``build``, ``target``).
    """
    found = _git_files(root)
    if found is None:
        found = _walked_files(root, _WALK_FACTOR * max(limit, 1))
    ordered = sorted(set(found), key=lambda path: (path.count("/"), path))
    return ordered[: max(limit, 0)], len(ordered)


def _git_files(root: Path) -> list[str] | None:
    """Git's file list, or ``None`` when Git cannot give one."""
    command = ["git", "-C", str(root), "ls-files", "-z", "--cached", "--others"]
    try:
        done = subprocess.run(
            [*command, "--exclude-standard"],
            capture_output=True,
            timeout=_GIT_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    # Lossless, so a name that is not valid UTF-8 still points at its file.
    names = (os.fsdecode(name) for name in done.stdout.split(b"\0") if name)
    # An indexed path that is gone, or is now a directory, is not a file to open; a symlink is
    # kept, as Git tracks it as one.
    return [name for name in names if _is_a_file(root / name)]


def _is_a_file(path: Path) -> bool:
    return path.is_symlink() or path.is_file()


def _walked_files(root: Path, cap: int) -> list[str]:
    found: list[str] = []
    for directory, subdirs, names in os.walk(root):
        subdirs[:] = [d for d in subdirs if not d.startswith(".") and d not in _SKIPPED_DIRS]
        for name in names:
            if name.startswith("."):
                continue
            found.append(os.path.relpath(os.path.join(directory, name), root).replace(os.sep, "/"))
            if len(found) > cap:
                return found
    return found
