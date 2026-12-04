"""Keep adapter unit tests independent of the workstation's installed CLIs."""

import pytest

from crossby.ai_tools.cursor import CursorAdapter


@pytest.fixture(autouse=True)
def _use_legacy_cursor_fixture(monkeypatch):
    # Direct adapter and public API contract tests use the legacy argv fixture.
    from crossby.ai_tools import cursor_family

    monkeypatch.setattr(
        cursor_family,
        "find_binary",
        lambda tool: "agent" if tool is CursorAdapter.TOOL_ID else None,
    )
