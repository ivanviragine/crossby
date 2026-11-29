"""``crossby.hooks`` is supported API: complete, typed, import-light, and documented truthfully.

A guard script imports ``crossby.hooks`` on every tool call, so what it exports, what it
loads, and what ``docs/hooks.md`` tells a guard author are all part of the contract. The
example in that page is run here, as written, under each tool's payload.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

import crossby
import crossby.hooks
from crossby.ai_tools import AbstractAITool
from crossby.hooks import output_dialect_for, stop_dialect_for
from crossby.models.ai import AIToolID, HookOutputDialect, HookStopDialect

ROOT = Path(__file__).resolve().parents[3]
DOC = ROOT / "docs" / "hooks.md"
REASON = "Writes outside the project are blocked."

HOOK_TOOLS = [
    AIToolID.CLAUDE,
    AIToolID.CODEX,
    AIToolID.CURSOR,
    AIToolID.COPILOT,
    AIToolID.ANTIGRAVITY_CLI,
]


# -- the dialect functions follow the adapters -----------------------------------------


@pytest.mark.parametrize("tool", list(AIToolID))
def test_the_dialects_are_the_ones_each_adapter_declares(tool: AIToolID) -> None:
    capabilities = AbstractAITool.get(tool).capabilities()
    assert output_dialect_for(tool) is capabilities.hook_output_dialect
    assert stop_dialect_for(tool) is capabilities.hook_stop_dialect


def test_an_unknown_tool_gets_the_shared_shape_and_a_silent_stop() -> None:
    assert output_dialect_for(None) is HookOutputDialect.HOOK_SPECIFIC_OUTPUT
    assert stop_dialect_for(None) is HookStopDialect.NONE


# -- the package is complete, typed and light ------------------------------------------


def test_every_name_in_all_resolves() -> None:
    assert [name for name in crossby.hooks.__all__ if not hasattr(crossby.hooks, name)] == []


def test_the_package_ships_a_py_typed_marker() -> None:
    assert (Path(crossby.__file__).parent / "py.typed").is_file()


def test_importing_it_does_not_load_the_adapters_or_services() -> None:
    probe = (
        "import sys, crossby.hooks;"
        "print(*sorted(m for m in sys.modules if m.startswith('crossby')))"
    )
    result = subprocess.run(
        [sys.executable, "-I", "-c", probe], capture_output=True, text=True, check=True
    )
    loaded = set(result.stdout.split())
    assert "crossby.hooks.runtime" in loaded
    heavy = tuple(f"crossby.{name}" for name in ("ai_tools", "services", "api", "cli", "sync"))
    assert [m for m in loaded if m.startswith(heavy)] == []


# -- docs/hooks.md ---------------------------------------------------------------------


def _example() -> str:
    match = re.search(r"```python\n(.*?)```", DOC.read_text(encoding="utf-8"), re.S)
    assert match, "docs/hooks.md has no Python example"
    return match.group(1)


def test_the_dialect_table_matches_the_functions() -> None:
    labels = {
        "Claude Code": AIToolID.CLAUDE,
        "Codex CLI": AIToolID.CODEX,
        "Cursor": AIToolID.CURSOR,
        "GitHub Copilot CLI": AIToolID.COPILOT,
        "Antigravity CLI": AIToolID.ANTIGRAVITY_CLI,
        "any other tool, or `None`": None,
    }
    rows = re.findall(r"^\| (.+?) \| `(\w+)` \| `(\w+)`", DOC.read_text(encoding="utf-8"), re.M)
    assert {label for label, *_ in rows} == set(labels)
    for label, output, stop in rows:
        assert output_dialect_for(labels[label]).name == output, label
        assert stop_dialect_for(labels[label]).name == stop, label


def _payload(tool: AIToolID, target: str, cwd: Path) -> dict[str, Any]:
    """A pre-tool-use payload, in the shape ``tool`` sends, for a write to ``target``."""
    if tool is AIToolID.CURSOR:
        return {
            "conversation_id": "c1",
            "hook_event_name": "preToolUse",
            "tool_name": "Write",
            "tool_input": {"file_path": target},
            "cwd": str(cwd),
        }
    if tool is AIToolID.COPILOT:
        return {"cwd": str(cwd), "toolName": "edit", "toolArgs": json.dumps({"path": target})}
    if tool is AIToolID.ANTIGRAVITY_CLI:
        return {
            "toolCall": {"name": "write_to_file", "args": {"TargetFile": target, "Cwd": str(cwd)}},
            "workspacePaths": [str(cwd)],
        }
    return {
        "session_id": "s1",
        "hook_event_name": "PreToolUse",
        "tool_name": "Write",
        "tool_input": {"file_path": target},
        "cwd": str(cwd),
    }


# What the example prints when it refuses a write, per tool: (exit code, stdout).
DENIED: dict[AIToolID, tuple[int, dict[str, Any]]] = {
    AIToolID.CLAUDE: (
        2,
        {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": REASON,
            }
        },
    ),
    AIToolID.CURSOR: (2, {"permission": "deny", "agent_message": REASON}),
    AIToolID.COPILOT: (2, {"permissionDecision": "deny", "permissionDecisionReason": REASON}),
    AIToolID.ANTIGRAVITY_CLI: (0, {"decision": "deny", "reason": REASON}),
}
DENIED[AIToolID.CODEX] = DENIED[AIToolID.CLAUDE]


def _run(
    tmp_path: Path, args: list[str], payload: dict[str, Any]
) -> subprocess.CompletedProcess[str]:
    script = tmp_path / "guard.py"
    script.write_text(_example(), encoding="utf-8")
    return subprocess.run(
        [sys.executable, "-I", str(script), *args],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        cwd=tmp_path,
    )


@pytest.mark.parametrize("tool", HOOK_TOOLS)
def test_the_example_refuses_a_write_outside_the_project_in_the_tools_own_shape(
    tool: AIToolID, tmp_path: Path
) -> None:
    project = tmp_path / "project"
    project.mkdir()
    done = _run(tmp_path, [str(tool)], _payload(tool, "/etc/passwd", project))
    exit_code, stdout = DENIED[tool]
    assert (done.returncode, json.loads(done.stdout)) == (exit_code, stdout)
    assert REASON in done.stderr


@pytest.mark.parametrize("tool", HOOK_TOOLS)
def test_the_example_allows_a_write_inside_the_project(tool: AIToolID, tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    done = _run(tmp_path, [str(tool)], _payload(tool, str(project / "a.py"), project))
    assert done.returncode == 0
    assert done.stderr == ""
    # Antigravity CLI reads a bare {} as a deny, so its allow names itself.
    expected = {"decision": "allow"} if tool is AIToolID.ANTIGRAVITY_CLI else None
    assert (json.loads(done.stdout) if done.stdout else None) == expected


def test_the_example_places_the_tool_from_the_payload_when_not_told(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    done = _run(tmp_path, [], _payload(AIToolID.CLAUDE, "/etc/passwd", project))
    assert (done.returncode, json.loads(done.stdout)) == DENIED[AIToolID.CLAUDE]


def test_the_example_resolves_a_relative_path_against_the_project(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    inside = _run(tmp_path, ["claude"], _payload(AIToolID.CLAUDE, "src/a.py", project))
    outside = _run(tmp_path, ["claude"], _payload(AIToolID.CLAUDE, "../elsewhere.py", project))
    assert inside.returncode == 0
    assert outside.returncode == 2
