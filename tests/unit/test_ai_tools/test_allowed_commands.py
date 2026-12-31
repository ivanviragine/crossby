"""Command permissions at the launch boundary."""

from __future__ import annotations

import pytest

from crossby.ai_tools import AbstractAITool
from crossby.ai_tools.antigravity_cli import AntigravityCLIAdapter
from crossby.ai_tools.claude import ClaudeAdapter
from crossby.ai_tools.codex import CodexAdapter
from crossby.ai_tools.copilot import CopilotAdapter
from crossby.ai_tools.cursor import CursorAdapter
from crossby.ai_tools.opencode import OpenCodeAdapter


@pytest.mark.parametrize(
    "adapter,expected",
    [
        (ClaudeAdapter, ["--allowedTools", "Bash(crossby:*)", "Bash(./scripts/fmt.sh)"]),
        (
            CopilotAdapter,
            ["--allow-tool", "shell(crossby:*)", "--allow-tool", "shell(./scripts/fmt.sh)"],
        ),
    ],
)
def test_launch_translates_each_command_pattern(
    adapter: type[AbstractAITool], expected: list[str]
) -> None:
    tool = adapter()
    cmd = tool.build_launch_command(allowed_commands=["crossby:*", "./scripts/fmt.sh"])
    assert cmd[-len(expected) :] == expected
    assert tool.allowed_commands_args([]) == []


@pytest.mark.parametrize(
    "adapter", [AntigravityCLIAdapter, CursorAdapter, CodexAdapter, OpenCodeAdapter]
)
def test_no_cli_allowlist_flags_for_unsupported_tools(adapter: type[AbstractAITool]) -> None:
    tool = adapter()
    assert tool.build_launch_command(allowed_commands=["crossby:*"]) == tool.build_launch_command()


class TestNativeProfileAllowTools:
    """Profile-native approvals bypass canonical command-pattern translation."""

    def test_copilot_preserves_native_entries_verbatim_and_in_order(self) -> None:
        args = CopilotAdapter().allow_tools_args(
            ["shell(git:*)", "github", "github(create_issue)"], None
        )
        assert args == [
            "--allow-tool",
            "shell(git:*)",
            "--allow-tool",
            "github",
            "--allow-tool",
            "github(create_issue)",
        ]

    def test_native_entry_is_not_rewrapped_as_a_canonical_shell_pattern(self) -> None:
        adapter = CopilotAdapter()
        assert adapter.allow_tools_args(["shell(git:*)"], None) == [
            "--allow-tool",
            "shell(git:*)",
        ]
        assert adapter.allowed_commands_args(["shell(git:*)"]) == [
            "--allow-tool",
            "shell(shell(git:*))",
        ]

    def test_non_copilot_adapter_has_no_native_approval_flags(self) -> None:
        assert ClaudeAdapter().allow_tools_args(["shell(git:*)"], None) == []
