"""Find the two products that can share the agent and cursor-agent command names."""

from __future__ import annotations

import os
import shutil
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
    """Select an executable for one product, even when its alias is shadowed on PATH."""
    paths: dict[str, str] = {}
    for directory in os.get_exec_path():
        for name in _NAMES:
            path = shutil.which(name, path=directory or os.curdir)
            if path is not None:
                paths.setdefault(os.path.abspath(path), name)

    candidates: dict[str, tuple[str, Path]] = {}
    for path, name in paths.items():
        try:
            candidates[path] = name, Path(path).resolve(strict=True)
        except (OSError, RuntimeError):
            continue
    named_targets = {target for name, target in candidates.values() if name != "agent"}
    home = Path.home()
    grok_home = Path(os.environ.get("GROK_HOME") or home / ".grok").expanduser().resolve()
    cursor_home = (home / ".local/share/cursor-agent").resolve()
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
        version = _installed_version(path, stat.st_mtime_ns, stat.st_ino)
        if version is None:
            continue
        if tool is AIToolID.GROK:
            if version.text.casefold().startswith("grok ") and version.normalized[0] >= 2:
                return path
        elif 2020 <= version.normalized[0] <= 2099:
            return path
    return None
