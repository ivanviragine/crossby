"""``has_search_tool``: which tools' read-only sessions can find files on their own."""

from __future__ import annotations

import pytest

from crossby.ai_tools import AbstractAITool
from crossby.api import has_search_tool
from crossby.models.ai import AIToolID

HEADLESS_TOOLS = [
    tool
    for tool in AIToolID
    if AbstractAITool.get(tool).capabilities().supports_managed_headless_session
]


def test_antigravity_cli_cannot_search_in_a_read_only_session() -> None:
    assert has_search_tool(AIToolID.ANTIGRAVITY_CLI) is False


def test_antigravity_cli_can_with_search_commands() -> None:
    assert has_search_tool(AIToolID.ANTIGRAVITY_CLI, search_commands=True) is True


@pytest.mark.parametrize("tool", [t for t in HEADLESS_TOOLS if t is not AIToolID.ANTIGRAVITY_CLI])
def test_every_other_tool_with_a_headless_adapter_can_search(tool: AIToolID) -> None:
    assert has_search_tool(tool) is True
    assert has_search_tool(tool, search_commands=True) is True


def test_only_antigravity_cli_is_declared_unable_to_search() -> None:
    cannot = {t for t in AIToolID if not AbstractAITool.get(t).HEADLESS_READ_ONLY_CAN_SEARCH}
    assert cannot == {AIToolID.ANTIGRAVITY_CLI}


def test_the_headless_adapters_include_the_ones_the_issue_names() -> None:
    assert {AIToolID.CLAUDE, AIToolID.CODEX, AIToolID.ANTIGRAVITY_CLI} <= set(HEADLESS_TOOLS)


def test_both_helpers_are_exported_from_crossby_api() -> None:
    import crossby.api as api
    from crossby.services import ask as ask_service
    from crossby.utils import project_files as project_files_module

    assert {"has_search_tool", "project_files"} <= set(api.__all__)
    assert api.has_search_tool is ask_service.has_search_tool
    assert api.project_files is project_files_module.project_files
