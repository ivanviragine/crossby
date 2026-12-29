"""Find the two products that can share the agent and cursor-agent command names."""

from __future__ import annotations

import os
import shutil
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path

from crossby.models.ai import AIToolID
from crossby.utils.versioning import BinaryVersion, detect_binary_version_info

_NAMES = ("agent", "cursor-agent", "grok")


@lru_cache(maxsize=16)
def _installed_version(path: str, mtime_ns: int, inode: int) -> BinaryVersion | None:
    # The stat fields invalidate the probe when an installer swaps the executable.
    return detect_binary_version_info(path)


def find_binary(tool: AIToolID) -> str | None:
    return select_binary(tool)


def select_binary(
    tool: AIToolID, *, probe: Callable[[str], BinaryVersion | None] | None = None
) -> str | None:
    """Select an executable for one product, even when its alias is shadowed on PATH."""
    home = Path.home()
    cursor_home = (home / ".local/share/cursor-agent").resolve()
    paths: dict[str, str] = {}
    for directory in os.get_exec_path():
        for name in _NAMES:
            path = shutil.which(name, path=directory or os.curdir)
            if path is not None:
                paths.setdefault(os.path.abspath(path), name)

    if tool is AIToolID.CURSOR:
        # The unified installer can take over both aliases and leave Cursor installed.
        versions = cursor_home / "versions"
        for installed in sorted(versions.glob("20[0-9][0-9].??.??-*/cursor-agent"), reverse=True):
            try:
                target = installed.resolve(strict=True)
            except (OSError, RuntimeError):
                continue
            if target.is_relative_to(versions) and shutil.which(str(installed)):
                paths.setdefault(str(installed), "cursor-agent")

    candidates: dict[str, tuple[str, Path]] = {}
    for path, name in paths.items():
        try:
            candidates[path] = name, Path(path).resolve(strict=True)
        except (OSError, RuntimeError):
            continue
    named_targets = {target for name, target in candidates.values() if name != "agent"}
    grok_home = Path(os.environ.get("GROK_HOME") or home / ".grok").expanduser().resolve()
    for path, (name, target) in candidates.items():
        if (
            name == "agent"
            and target not in named_targets
            and target != grok_home / "bin/agent-host"
            and not target.is_relative_to(cursor_home)
        ):
            continue
        try:
            stat = target.stat()
        except OSError:
            continue
        version = probe(path) if probe else _installed_version(path, stat.st_mtime_ns, stat.st_ino)
        if version is None:
            continue
        if tool is AIToolID.GROK:
            if version.text.casefold().startswith("grok ") and version.normalized[0] >= 2:
                return path
        elif 2020 <= version.normalized[0] <= 2099:
            return path
    return None
