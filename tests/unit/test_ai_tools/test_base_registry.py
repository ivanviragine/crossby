"""Registration of a second adapter for a tool must be visible to callers."""

import pytest

from crossby.ai_tools import AbstractAITool
from crossby.ai_tools.claude import ClaudeAdapter
from crossby.models.ai import AIToolID


def test_duplicate_registration_warns_and_replaces_adapter(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(AbstractAITool, "_registry", {})
    with pytest.warns(UserWarning, match="already registered by FirstAdapter") as warnings:

        class FirstAdapter(ClaudeAdapter):
            TOOL_ID = AIToolID.CLAUDE

        class Replacement(FirstAdapter):
            pass

    assert len(warnings) == 1
    assert isinstance(AbstractAITool.get(AIToolID.CLAUDE), Replacement)
