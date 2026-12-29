from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from crossby import api
from crossby.cli.main import app


def test_missing_tool_is_actionable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    result = CliRunner().invoke(app, ["ask", "codex", "example", "--path", str(tmp_path)])
    assert result.exit_code == 1
    assert "not installed" in result.output
    assert "version unknown" not in result.output


def test_doctor_offline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("PATH", str(tmp_path))
    claude = tmp_path / "claude"
    claude.write_text("#!/bin/sh\necho '2.1.316'\n")
    claude.chmod(0o755)
    monkeypatch.setattr(
        "crossby.ai_tools.account_usage.read_account_usage", lambda _: pytest.fail()
    )
    custom = tmp_path / ".agents/skills/crossby-ask/SKILL.md"
    custom.parent.mkdir(parents=True)
    custom.write_text("preserve me")
    result = CliRunner().invoke(app, ["doctor", "--path", str(tmp_path), "--json"])
    assert result.exit_code == 0, result.exception
    rows = json.loads(result.output)["tools"]
    assert all(row["binary"] for row in rows.values())
    assert rows["claude"]["status"] == "outdated"
    assert rows["claude"]["minimum"] == "2.1.317"
    row = rows["codex"]
    assert row["status"] == "not_installed"
    assert row["skills"]["crossby-ask"] == "different"
    assert row["account"] == "unchecked"
    assert custom.read_text() == "preserve me"


def test_cursor_home_probe_failure_is_not_a_grok_installation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("PATH", str(tmp_path))
    versions = tmp_path / ".local/share/cursor-agent/versions"
    cursor = versions / "2026.11.05-build/cursor-agent"
    cursor.parent.mkdir(parents=True)
    cursor.write_text("#!/bin/sh\nexit 1\n")
    cursor.chmod(0o755)
    result = CliRunner().invoke(app, ["doctor", "--path", str(tmp_path), "--json"])
    rows = json.loads(result.output)["tools"]
    assert rows[api.AIToolID.CURSOR]["status"] == "failed"
    assert rows[api.AIToolID.GROK]["status"] == "not_installed"


def test_model_efforts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("crossby.ai_tools.cursor_family.find_binary", lambda _: pytest.fail())
    query = api.model_efforts
    for tool in api.AIToolID:
        assert query(tool, "") == ()
        query(tool, "example")
    assert api.EffortLevel.HIGH in query(api.AIToolID.ANTIGRAVITY_CLI, "gemini-4-argon")
    assert api.EffortLevel.XHIGH in query(api.AIToolID.ANTIGRAVITY_CLI, "gemini-helium")
    assert api.EffortLevel.XHIGH not in query(api.AIToolID.ANTIGRAVITY_CLI, "gemini-4-argon")
