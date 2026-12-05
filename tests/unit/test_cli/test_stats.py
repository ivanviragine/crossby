"""User-facing availability, zero counts, and exact-session selection."""

import json
from unittest.mock import Mock, patch

import pytest
from typer.testing import CliRunner

from crossby.cli.main import app
from crossby.cli.stats import stats
from crossby.models.ai import TokenUsage

runner = CliRunner()
SESSION = "11111111-1111-4111-8111-111111111111"


def test_native_export_reported_zeros_are_displayed(tmp_path):
    path = tmp_path / "usage.json"
    path.write_text(
        json.dumps(
            {
                "sessionId": SESSION,
                "session": {"inputTokens": 0, "outputTokens": 0, "totalTokens": 0},
            }
        )
    )
    result = runner.invoke(app, ["stats", str(path), "--tool", "grok"])
    assert result.exit_code == 0, result.output
    assert "Input tokens" in result.output and "Output tokens" in result.output
    assert "Total tokens" in result.output
    assert "No token usage" not in result.output


@pytest.mark.parametrize(
    "metric,label",
    [
        ("cached_tokens", "Cached tokens"),
        ("premium_requests", "Premium requests"),
        ("reported_cost_usd", "Reported cost (USD)"),
        ("tool_steps", "Reported tool steps"),
    ],
)
def test_partial_usage_metric_zero_does_not_disappear(tmp_path, metric, label):
    adapter = Mock()
    adapter.read_session_usage.return_value = TokenUsage(**{metric: 0}, session_id=SESSION)
    with patch("crossby.ai_tools.base.AbstractAITool.get", return_value=adapter):
        result = runner.invoke(
            app, ["stats", "--tool", "grok", "--session", SESSION, "--directory", str(tmp_path)]
        )
    assert result.exit_code == 0, result.output
    assert label in result.output and "unavailable" not in result.output
    assert "cumulative" in result.output
    adapter.read_session_usage.assert_called_once_with(SESSION, working_dir=tmp_path.resolve())


def test_unavailable_native_usage_is_explicit(tmp_path):
    adapter = Mock()
    adapter.read_session_usage.return_value = TokenUsage()
    with patch("crossby.ai_tools.base.AbstractAITool.get", return_value=adapter):
        result = runner.invoke(
            app, ["stats", "--tool", "cursor", "--session", SESSION, "--directory", str(tmp_path)]
        )
    assert result.exit_code == 0
    assert "No reported usage available for this exact session" in result.output
    assert "Total tokens" not in result.output


@pytest.mark.parametrize(
    "arguments",
    [[], ["--session", SESSION], ["capture.log", "--session", SESSION, "--tool", "grok"]],
)
def test_native_selection_requires_tool_and_excludes_a_transcript_path(arguments):
    result = runner.invoke(app, ["stats", *arguments])
    assert result.exit_code == 2


def test_menu_style_direct_callback_retains_normal_defaults(tmp_path, capsys):
    path = tmp_path / "transcript.log"
    path.write_text("Token usage: total=0 input=0 output=0\n")
    stats(path, tool="codex")
    assert "Total tokens" in capsys.readouterr().out


def test_copilot_filename_detection_uses_the_last_report_like_explicit_tool(tmp_path):
    path = tmp_path / "copilot-session.log"
    path.write_text(
        "Total usage est. 2 Premium requests\n"
        "gpt-4.1 100 in, 10 out, 50 cached (Est. 2 Premium requests)\n"
        "Total usage est. 0 Premium requests\n"
        "gpt-4.1 0 in, 0 out, 0 cached (Est. 0 Premium requests)\n"
    )
    detected = runner.invoke(app, ["stats", str(path)])
    explicit = runner.invoke(app, ["stats", str(path), "--tool", "copilot"])
    assert detected.exit_code == explicit.exit_code == 0
    assert detected.output == explicit.output
    assert "Input tokens" in detected.output and "100" not in detected.output
