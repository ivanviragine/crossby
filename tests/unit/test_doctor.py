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
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr(
        "crossby.ai_tools.account_usage.read_account_usage", lambda _: pytest.fail()
    )
    custom = tmp_path / ".agents/skills/crossby-ask/SKILL.md"
    custom.parent.mkdir(parents=True)
    custom.write_text("preserve me")
    result = CliRunner().invoke(app, ["doctor", "--path", str(tmp_path), "--json"])
    assert result.exit_code == 0, result.exception
    row = json.loads(result.output)["tools"]["codex"]
    assert row["status"] == "not_installed"
    assert row["skills"]["crossby-ask"] == "different"
    assert row["account"] == "unchecked"
    assert custom.read_text() == "preserve me"


def test_model_efforts() -> None:
    query = api.model_efforts
    assert api.EffortLevel.XHIGH in query(api.AIToolID.ANTIGRAVITY_CLI, "gemini-helium")
    assert api.EffortLevel.XHIGH not in query(api.AIToolID.ANTIGRAVITY_CLI, "gemini-4-argon")
