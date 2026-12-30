"""The README's opening is the project page on PyPI and GitHub, so what it shows must work.

Its commands exist, its Python names import, and its guard script runs.
"""

from __future__ import annotations

import ast
import json
import re
import subprocess
import sys
from pathlib import Path

from typer.testing import CliRunner

from crossby.cli.main import app

ROOT = Path(__file__).resolve().parents[2]
README = (ROOT / "README.md").read_text(encoding="utf-8")


def _python_blocks() -> list[str]:
    return re.findall(r"```python\n(.*?)```", README, re.S)


def test_every_name_the_python_snippets_import_exists() -> None:
    blocks = _python_blocks()
    assert blocks
    for block in blocks:
        imports = [n for n in ast.parse(block).body if isinstance(n, ast.Import | ast.ImportFrom)]
        module = ast.Module(body=imports, type_ignores=[])
        exec(compile(module, "<readme>", "exec"), {})


def test_every_crossby_command_in_the_readme_has_help() -> None:
    """``crossby <command>`` in an example is a real command or command group."""
    runner = CliRunner()
    shell = "\n".join(re.findall(r"```bash\n(.*?)```", README, re.S))
    commands = set(re.findall(r"^\s*(?:git diff \| )?crossby ([a-z][a-z-]*)", shell, re.M))
    commands |= set(re.findall(r"`crossby ([a-z][a-z-]*)[ `]", README))
    assert {"ask", "handoff", "launch", "sync"} <= commands
    for command in sorted(commands):
        assert runner.invoke(app, [command, "--help"]).exit_code == 0, command


def test_the_readme_guard_script_denies_a_write_it_should() -> None:
    guard = next(block for block in _python_blocks() if "crossby.hooks" in block)
    payload = {
        "session_id": "s1",
        "hook_event_name": "PreToolUse",
        "tool_name": "Write",
        "tool_input": {"file_path": "/repo/migrations/0001.py"},
        "cwd": "/repo",
    }
    other = {**payload, "tool_input": {"file_path": "/repo/src/app.py"}}
    read = {**payload, "tool_name": "Read"}

    def run(data: dict[str, object]) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-I", "-c", guard, "claude"],
            input=json.dumps(data),
            capture_output=True,
            text=True,
        )

    denied, allowed, reading = run(payload), run(other), run(read)
    assert denied.returncode == 2
    assert json.loads(denied.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert "migrations/ is generated." in denied.stderr
    assert (allowed.returncode, allowed.stdout) == (0, "")
    # Reading a migration is not a write.
    assert (reading.returncode, reading.stdout) == (0, "")
