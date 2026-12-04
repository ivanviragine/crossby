"""Keep adapter unit tests independent of the workstation's installed CLI."""

import pytest


@pytest.fixture(autouse=True)
def _use_legacy_cursor_by_default(monkeypatch):
    monkeypatch.setattr("crossby.ai_tools.grok_build.grok_build_binary", lambda: None)
