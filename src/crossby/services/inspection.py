"""Read-only project inspection, shared by the session tools and saved Git output."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any, TextIO

from crossby.utils.git_worktree import git_environment
from crossby.utils.project_files import iter_project_files, write_project_inventory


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
    result = subprocess.run(
        command, stdin=subprocess.DEVNULL, capture_output=True, check=False, env=git_environment()
    )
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
            args.extend(
                [
                    "-p",
                    "--diff-merges=first-parent",
                    _commit(root, base) + ".." + _commit(root, revision or "HEAD"),
                ]
            )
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
        base, _, head = review_range.replace("...", "..", 1).partition("..")
        reads.append(("git_log", {"base": base or "HEAD", "revision": head or "HEAD"}))
    gaps: list[str] = []
    for name, options in reads:
        print(f"\n## {name} {options or ''}", file=output)
        try:
            print(git_read(root, name, **options), file=output)
        except (OSError, ValueError) as error:
            gaps.append(f"{name} unavailable: {error}")
            print(gaps[-1], file=output)
    return gaps


def search(root: Path, query: str) -> Iterator[str]:
    """Find literal text with file names and line numbers, reporting skipped files."""
    gaps: list[str] = []
    for name in iter_project_files(root, gaps):
        path = root / name
        try:
            if not path.is_file() or not path.resolve().is_relative_to(root):
                yield f"Skipped {name}"
                continue
            with path.open(encoding="utf-8") as stream:
                for number, line in enumerate(stream, 1):
                    if query in line:
                        yield f"{name}:{number}:{line.rstrip()}"
        except (OSError, UnicodeError, RuntimeError) as error:
            yield f"Skipped {name}: {error}"
    yield from gaps


_PATHS = {"paths": {"type": "array", "items": {"type": "string"}}}
_REVISION = {"revision": {"type": "string"}}
_BASE = {"base": {"type": "string"}}
_TOOLS: dict[str, tuple[str, dict[str, Any]]] = {
    "list_files": ("List project paths, including nonignored untracked files.", {}),
    "search": (
        "Search for literal text. Return path, line number and matching line.",
        {"query": {"type": "string"}},
    ),
    "git_status": ("Show the branch and working tree status.", _PATHS),
    "git_diff": (
        "Show unstaged, staged or base-to-revision changes.",
        {**_PATHS, **_BASE, **_REVISION, "staged": {"type": "boolean"}},
    ),
    "git_log": (
        "List commits. Set base to include patches since that commit.",
        {**_PATHS, **_BASE, **_REVISION},
    ),
    "git_show": ("Show one commit and its patch. Defaults to HEAD.", {**_PATHS, **_REVISION}),
}


def _schema(name: str) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": _TOOLS[name][1],
        "additionalProperties": False,
        "required": ["query"] if name == "search" else [],
    }


def _call(root: Path, folder: Path, name: str, arguments: dict[str, Any]) -> str:
    from jsonschema import ValidationError, validate

    try:
        validate(arguments, _schema(name))
    except (KeyError, ValidationError) as error:
        raise ValueError("Unknown tool or invalid arguments") from error
    with tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        errors="backslashreplace",
        dir=folder,
        delete=False,
    ) as output:
        path = Path(output.name)
        if name == "search":
            for match in search(root, arguments["query"]):
                print(match, file=output)
        elif name != "list_files":
            output.write(git_read(root, name, **arguments))
    if name == "list_files":
        write_project_inventory(root, path)
    # Keep the complete result readable even when an MCP client clips inline replies.
    if path.stat().st_size > 32 * 1024:
        return f"Read the complete {name} result in {path}"
    text = path.read_text(encoding="utf-8")
    path.unlink()
    return text or "No results."


def _reply(message: dict[str, Any], root: Path, folder: Path) -> dict[str, Any]:
    """The stdio MCP lifecycle and tools interface. Notifications have no reply."""
    method = message.get("method")
    params = message.get("params") or {}
    if not isinstance(params, dict):
        params = {}
    response: dict[str, Any] = {"jsonrpc": "2.0", "id": message.get("id")}
    if method == "initialize":
        response["result"] = {
            "protocolVersion": params.get("protocolVersion", "2025-03-26"),
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "crossby-inspect", "version": "1"},
        }
    elif method == "ping":
        response["result"] = {}
    elif method == "tools/list":
        checkout = is_checkout(root)
        response["result"] = {
            "tools": [
                {
                    "name": name,
                    "description": description,
                    "inputSchema": _schema(name),
                    "annotations": {"readOnlyHint": True},
                }
                for name, (description, _) in _TOOLS.items()
                if not name.startswith("git_") or checkout
            ]
        }
    elif method == "tools/call":
        try:
            text = _call(root, folder, params["name"], params.get("arguments", {}))
            failed = False
        except (KeyError, OSError, TypeError, ValueError) as error:
            text, failed = str(error), True
        response["result"] = {"content": [{"type": "text", "text": text}], "isError": failed}
    else:
        response["error"] = {"code": -32601, "message": "Unknown method"}
    return response


def main() -> None:
    root = Path(sys.argv[1]).resolve()
    output = sys.argv[2] if len(sys.argv) > 2 else None
    with tempfile.TemporaryDirectory(prefix="crossby-inspect-", dir=output) as scratch:
        for line in sys.stdin:
            try:
                message = json.loads(line)
                if isinstance(message, dict) and "id" in message:
                    print(json.dumps(_reply(message, root, Path(scratch))), flush=True)
            except ValueError:
                print(
                    json.dumps(
                        {
                            "jsonrpc": "2.0",
                            "id": None,
                            "error": {"code": -32700, "message": "Invalid JSON"},
                        }
                    ),
                    flush=True,
                )


if __name__ == "__main__":
    main()
