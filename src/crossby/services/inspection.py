"""Read-only project inspection, shared by the session tools and saved Git output."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any, TextIO


def git(root: Path, *args: str) -> str:
    """Run an internal Git argument vector without refreshing the index."""
    command = [
        "git",
        "--no-pager",
        "--no-optional-locks",
        "--literal-pathspecs",
        "-c",
        "core.fsmonitor=false",
        "-c",
        "color.ui=false",
        "-c",
        "log.showSignature=false",
        "-C",
        str(root),
        *args,
    ]
    result = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, check=False)
    if result.returncode:
        raise ValueError(result.stderr.decode(errors="replace").strip() or "Git read failed")
    return result.stdout.decode(errors="replace")


def is_checkout(root: Path) -> bool:
    try:
        return git(root, "rev-parse", "--is-inside-work-tree").strip() == "true"
    except (OSError, ValueError):
        return False


def _commit(root: Path, revision: str) -> str:
    return git(root, "rev-parse", "--verify", "--end-of-options", revision + "^{commit}").strip()


def git_read(
    root: Path,
    operation: str,
    *,
    paths: list[str] | None = None,
    revision: str | None = None,
    base: str | None = None,
    staged: bool = False,
) -> str:
    """Only resolved object IDs and literal paths enter Git's display commands."""
    display = ["--no-ext-diff", "--no-textconv"]
    if operation == "git_status":
        args = ["status", "--short", "--branch"]
    elif operation == "git_diff":
        args = ["diff", *display]
        if staged:
            args.append("--cached")
        if base:
            args.append(_commit(root, base))
        if revision:
            args.append(_commit(root, revision))
    elif operation == "git_show":
        args = ["show", *display, "--format=medium", _commit(root, revision or "HEAD")]
    elif operation == "git_log":
        args = ["log", *display, "--oneline"]
        if base:
            args.extend(["-p", _commit(root, base) + ".." + _commit(root, revision or "HEAD")])
        elif revision:
            args.append(_commit(root, revision))
    else:
        raise ValueError("Unknown Git operation")
    return git(root, *args, "--", *(paths or []))


def save_git(root: Path, output: TextIO, review_range: str | None) -> list[str]:
    """Write independent reads so a missing base never hides the working diff."""
    reads: list[tuple[str, dict[str, Any]]] = [
        ("git_status", {}),
        ("git_diff", {}),
        ("git_diff", {"staged": True}),
        ("git_log", {}),
    ]
    if review_range:
        base, _, head = review_range.partition("..")
        reads.append(("git_log", {"base": base, "revision": head or "HEAD"}))
    gaps: list[str] = []
    for name, options in reads:
        print(f"\n## {name} {options or ''}", file=output)
        try:
            print(git_read(root, name, **options), file=output)
        except (OSError, ValueError) as error:
            gaps.append(f"{name} unavailable: {error}")
            print(gaps[-1], file=output)
    return gaps
