"""Exercise account-quota normalization through the CLI and native transports."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from crossby.ai_tools import account_usage
from crossby.ai_tools.plan_process import CapturedProcess
from crossby.cli.main import app
from crossby.models.ai import AIToolID
from crossby.models.usage import UsageStatus


def test_usage_uses_only_native_quota_commands_and_keeps_partial_results(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(account_usage.shutil, "which", lambda name: name)
    monkeypatch.setattr(account_usage, "find_binary", lambda _: "/example/grok")

    def capture(command: list[str], *, cwd: Path, **kwargs: Any) -> CapturedProcess:
        assert cwd != Path.cwd()
        assert "input_text" not in kwargs
        if command[0] == "claude":
            assert command[-1] == "/usage"
            assert "--restricted" in command
            return CapturedProcess(
                0,
                "Current session: 0% used · resets Dec 5 at 7pm (America/Sao_Paulo)\n"
                "Current week (all models): 27.5% used · resets Dec 11 at 7pm\n"
                "Last 7 days: 54% of your usage came from long sessions\n",
                "Native email private@example.test",
            )
        if command[0] == "agy":
            assert command[1:] == ["usage", "--json"]
            raise subprocess.TimeoutExpired(command, 15)
        assert command == ["/example/grok", "usage", "--json"]
        return CapturedProcess(
            0,
            json.dumps(
                {
                    "plan": "Super",
                    "period": "weekly",
                    "usedPercent": 62.5,
                    "resetsAt": "2026-12-07T00:00:00Z",
                    "partialFailure": {"message": "private account detail"},
                }
            ),
            "",
        )

    monkeypatch.setattr(account_usage, "run_captured", capture)
    result = CliRunner().invoke(
        app,
        [
            "usage",
            "--json",
            "-t",
            "grok",
            "-t",
            "claude",
            "-t",
            "antigravity-cli",
            "-t",
            "grok",
        ],
    )

    assert result.exit_code == 0, result.output
    grok, claude, agy = json.loads(result.stdout)
    assert [row["tool"] for row in (grok, claude, agy)] == ["grok", "claude", "antigravity-cli"]
    assert grok["status"] == "partial"
    assert grok["windows"][0]["resets_at"] == "2026-12-07T00:00:00Z"
    assert claude["observed_at"]
    assert [row["used_percent"] for row in claude["windows"]] == [0, 27.5]
    assert claude["windows"][0]["reset_label"] == "Dec 5 at 7pm (America/Sao_Paulo)"
    assert claude["windows"][0]["resets_at"] is None
    assert agy["status"] == "timed_out"
    assert "private" not in result.stdout


def test_usage_returns_failure_if_no_account_reading_is_available(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(account_usage.shutil, "which", lambda name: None)
    result = CliRunner().invoke(app, ["usage", "-t", "claude"])

    assert result.exit_code == 1
    assert "CLI not found" in result.output


def test_usage_rejects_unsupported_selection_before_querying(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def unexpected(_: object) -> None:
        pytest.fail("Invalid selection must not start native clients")

    monkeypatch.setattr(account_usage, "read_account_usage", unexpected)
    result = CliRunner().invoke(app, ["usage", "-t", "cursor", "--json"])

    assert result.exit_code == 2
    assert "Unsupported usage tool" in result.output


@pytest.mark.parametrize(
    ("tool", "transport", "argv", "methods", "reply"),
    [
        (
            AIToolID.CODEX,
            "HeaderlessJsonRpcProcess",
            ["codex", "app-server", "--stdio"],
            ["initialize", "initialized", "account/rateLimits/read"],
            {
                "rateLimits": {"primary": {"usedPercent": 99}},
                "rateLimitsByLimitId": {
                    "codex": {
                        "primary": {
                            "usedPercent": 20,
                            "windowDurationMins": 300,
                            "resetsAt": 1796662800,
                        },
                        "secondary": None,
                    }
                },
                "accountId": "private account",
            },
        ),
        (
            AIToolID.COPILOT,
            "ContentLengthJsonRpcProcess",
            ["copilot", "--headless", "--stdio"],
            ["ping", "account.getQuota"],
            {
                "quotaSnapshots": {
                    "premium_interactions": {
                        "remainingPercentage": 80,
                        "usedRequests": 10,
                        "entitlementRequests": 50,
                        "resetDate": "2026-12-07",
                    },
                    "completions": {"remainingPercentage": 100, "entitlementRequests": -1},
                }
            },
        ),
    ],
)
def test_quota_rpc_only_queries_account_scope(
    monkeypatch: pytest.MonkeyPatch,
    tool: AIToolID,
    transport: str,
    argv: list[str],
    methods: list[str],
    reply: dict[str, Any],
) -> None:
    calls: list[str] = []
    reading_notifications = iter([{"method": "other/update", "params": {}}])

    class RPC:
        def __init__(self, command: list[str], **kwargs: Any) -> None:
            assert command == argv
            self.request_id = 0

        def __enter__(self) -> RPC:
            return self

        def __exit__(self, *_: object) -> None:
            pass

        def request(self, identifier: int, method: str, params: dict[str, Any]) -> None:
            self.request_id = identifier
            calls.append(method)
            assert "token" not in params

        def notify(self, method: str) -> None:
            calls.append(method)

        def read(self, *, timeout: float) -> dict[str, Any]:
            notification = next(reading_notifications, None)
            if notification is not None:
                return notification
            return {"id": self.request_id, "result": reply if self.request_id == 2 else {}}

    monkeypatch.setattr(account_usage.shutil, "which", lambda name: name)
    monkeypatch.setattr(account_usage, transport, RPC)
    [(actual_tool, result)] = account_usage.read_account_usage([tool])
    assert actual_tool is tool
    assert result.status is UsageStatus.AVAILABLE
    assert calls == methods
    assert result.windows[0].used_percent == 20
    assert "private account" not in result.model_dump_json()
    if tool is AIToolID.CODEX:
        assert len(result.windows) == 1
        assert result.windows[0].window_minutes == 300
    else:
        assert result.windows[0].resets_at is None
        assert result.windows[0].reset_label == "2026-12-07"
        assert result.windows[1].unlimited


def test_antigravity_keeps_parallel_model_pools_and_converts_remaining_fraction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data = {
        "command": {
            "name": "usage",
            "data": {
                "groups": [
                    {
                        "name": "Gemini Models",
                        "buckets": [
                            {"remaining_fraction": 0.75, "window": "5h"},
                            {"remaining_fraction": True, "window": "weekly"},
                        ],
                    },
                    {
                        "name": "Claude and GPT models",
                        "buckets": [
                            {
                                "remaining_fraction": 0,
                                "window": "5h",
                                "reset_time": "2026-12-05T18:00:00-03:00",
                            }
                        ],
                    },
                ]
            },
        },
    }
    monkeypatch.setattr(account_usage.shutil, "which", lambda name: name)
    monkeypatch.setattr(
        account_usage, "run_captured", lambda *a, **kw: CapturedProcess(0, json.dumps(data), "")
    )

    [(_, result)] = account_usage.read_account_usage([AIToolID.ANTIGRAVITY_CLI])

    assert [entry.name for entry in result.windows] == ["Gemini Models", "Claude and GPT models"]
    assert [entry.used_percent for entry in result.windows] == [25, 100]
    assert result.windows[1].model_dump(mode="json")["resets_at"] == "2026-12-05T21:00:00Z"
