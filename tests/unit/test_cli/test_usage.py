"""Exercise account-quota normalization through the CLI and native transports."""

from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime, timedelta, tzinfo
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from crossby.ai_tools import account_usage
from crossby.ai_tools.plan_process import CapturedProcess
from crossby.cli.main import app
from crossby.cli.usage import _quota_title, _reset, _used
from crossby.models.ai import AIToolID
from crossby.models.usage import AccountUsage, QuotaWindow, UsageStatus

_NOW = datetime(2026, 12, 5, 19, tzinfo=UTC)


def test_usage_groups_windows_by_tool_and_displays_countdowns(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FixedDatetime(datetime):
        @classmethod
        def now(cls, tz: tzinfo | None = None) -> datetime:
            return _NOW.astimezone(tz)

    def read(_: Any) -> list[tuple[AIToolID, AccountUsage]]:
        return [
            (
                AIToolID.CLAUDE,
                AccountUsage(
                    source="claude /usage",
                    status=UsageStatus.AVAILABLE,
                    observed_at=_NOW,
                    windows=(
                        QuotaWindow(name="Current session", used_percent=25),
                        QuotaWindow(
                            name="Current week",
                            used_percent=96,
                            reset_label="Dec 11 at 9pm (UTC)",
                        ),
                    ),
                ),
            ),
            (
                AIToolID.CODEX,
                AccountUsage(
                    source="codex account/rateLimits/read",
                    status=UsageStatus.AVAILABLE,
                    observed_at=_NOW,
                    windows=(
                        QuotaWindow(
                            name="Primary",
                            used_percent=35,
                            resets_at=_NOW + timedelta(hours=2, minutes=5),
                        ),
                    ),
                ),
            ),
        ]

    monkeypatch.setattr(account_usage, "read_account_usage", read)
    monkeypatch.setattr("crossby.cli.usage.datetime", FixedDatetime)
    result = CliRunner().invoke(app, ["usage", "-t", "claude", "-t", "codex"])

    assert result.exit_code == 0, result.output
    assert result.stdout.count("Claude Code") == 1
    assert result.stdout.index("Current session") < result.stdout.index("Current week")
    assert result.stdout.index("Current week") < result.stdout.index("Codex")
    assert "in 6 days and 2 hours" in result.stdout
    assert "in 2 hours and 5 minutes" in result.stdout
    assert "96.0% ⚠⚠⚠" in result.stdout


@pytest.mark.parametrize(
    ("percent", "icons"),
    [(80, 0), (80.1, 1), (90, 1), (90.1, 2), (95, 2), (95.1, 3), (100, 3)],
)
def test_usage_warns_only_above_each_threshold(percent: float, icons: int) -> None:
    window = QuotaWindow(name="test", used_percent=percent)

    assert _used(window).plain.count("⚠") == icons


@pytest.mark.parametrize(
    ("window", "expected"),
    [
        (QuotaWindow(name="test", used=92, limit=100), "92 / 100 ⚠⚠"),
        (QuotaWindow(name="test", used=95, limit=100), "95 / 100 ⚠⚠"),
        (QuotaWindow(name="test", used=100, limit=0), "100 / 0"),
        (QuotaWindow(name="test", used=100, unit="requests"), "100 requests"),
        (QuotaWindow(name="test", used_percent=99, unlimited=True), "Unlimited"),
    ],
)
def test_usage_warns_for_used_quota_with_a_known_limit(window: QuotaWindow, expected: str) -> None:
    assert _used(window).plain == expected


@pytest.mark.parametrize(
    ("delay", "expected"),
    [
        (timedelta(days=6, hours=2, minutes=30), "in 6 days and 2 hours"),
        (timedelta(hours=1), "in 1 hour"),
        (timedelta(minutes=45), "in 45 minutes"),
        (timedelta(seconds=18), "in less than a minute"),
        (timedelta(seconds=-10), "time passed"),
    ],
)
def test_usage_rounds_countdowns_to_the_largest_units(delay: timedelta, expected: str) -> None:
    window = QuotaWindow(name="test", resets_at=_NOW + delay)

    assert _reset(window, _NOW, _NOW) == expected


@pytest.mark.parametrize(
    ("label", "expected"),
    [
        ("2026-12-11", "in 6 days"),
        ("2026-12-05", "today"),
        ("2026-12-04", "time passed"),
        ("20:00", "20:00"),
        (None, "—"),
    ],
)
def test_usage_keeps_date_only_resets_at_day_precision(label: str | None, expected: str) -> None:
    assert _reset(QuotaWindow(name="test", reset_label=label), _NOW, _NOW) == expected


def test_usage_resolves_claude_reset_across_the_year_boundary() -> None:
    now = datetime(2026, 12, 31, 22, tzinfo=UTC)
    window = QuotaWindow(name="test", reset_label="Jan 1 at 12:30am (UTC)")

    assert _reset(window, now, now) == "in 2 hours and 30 minutes"


def test_usage_uses_only_native_quota_commands_and_keeps_partial_results(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(account_usage.shutil, "which", lambda name: name)
    monkeypatch.setattr(account_usage, "find_binary", lambda _: "/example/grok")

    def capture(command: list[str], *, cwd: Path, **kwargs: Any) -> CapturedProcess:
        assert cwd != Path.cwd()
        if command[0] == "claude" and "--print" in command:
            return CapturedProcess(1, "", "unknown option --safe-mode")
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
    assert claude["source"] == "claude /usage"
    assert claude["observed_at"]
    assert [row["used_percent"] for row in claude["windows"]] == [0, 27.5]
    assert claude["windows"][0]["reset_label"] == "Dec 5 at 7pm (America/Sao_Paulo)"
    assert claude["windows"][0]["resets_at"] is None
    assert agy["status"] == "timed_out"
    assert "private" not in result.stdout


@pytest.mark.parametrize(
    ("limits", "expected"),
    [
        (
            {
                "five_hour": {"utilization": 0, "resets_at": "2026-12-07T16:00:00Z"},
                "seven_day": {"utilization": 27.5, "resets_at": "2026-12-12T16:00:00Z"},
                "seven_day_opus": {"utilization": 8},
                "spend": {"enabled": False, "percent": 0},
            },
            [("five_hour", 0), ("seven_day", 27.5), ("seven_day_opus", 8)],
        ),
        (
            {
                "limits": [],
                "spend": {"enabled": True, "percent": 14},
                "extra_usage": {"is_enabled": True, "utilization": 13.8},
            },
            [("spend", 14)],
        ),
    ],
)
def test_claude_reads_structured_usage_without_a_model_turn(
    monkeypatch: pytest.MonkeyPatch, limits: dict[str, Any], expected: list[tuple[str, float]]
) -> None:
    def capture(command: list[str], *, input_text: str, **_: Any) -> CapturedProcess:
        assert command[0] == "claude"
        assert {"--restricted", "--safe-mode", "--no-session-persistence"} <= set(command)
        assert "/usage" not in command
        init, usage = [json.loads(line) for line in input_text.splitlines()]
        assert init["type"] == usage["type"] == "control_request"
        assert init["request"] == {"subtype": "initialize"}
        assert usage["request"] == {"subtype": "get_usage", "skip_behaviors": True}
        payload = {"rate_limits_available": True, "rate_limits": limits}
        frames = [
            {
                "type": "control_response",
                "response": {
                    "request_id": request_id,
                    "subtype": "success",
                    "response": response,
                },
            }
            for request_id, response in (
                (
                    init["request_id"],
                    {"account": {"id": "private account", "subscriptionType": "pro"}},
                ),
                (usage["request_id"], payload),
            )
        ]
        return CapturedProcess(0, "\n".join(map(json.dumps, frames)), "")

    monkeypatch.setattr(account_usage.shutil, "which", lambda name: name)
    monkeypatch.setattr(account_usage, "run_captured", capture)
    result = CliRunner().invoke(app, ["usage", "--json", "-t", "claude"])

    assert result.exit_code == 0, result.output
    [reading] = json.loads(result.stdout)
    assert reading["status"] == "available"
    assert reading["source"] == "claude get_usage"
    assert "private account" not in result.stdout
    windows = reading["windows"]
    assert [(window["window_id"], window["used_percent"]) for window in windows] == expected
    assert all(window["plan"] == "pro" for window in windows)
    assert windows[0]["resets_at"] == ("2026-12-07T16:00:00Z" if "five_hour" in limits else None)


def test_claude_keeps_an_absolute_total_only_when_supplied() -> None:
    short, weekly = account_usage._claude_structured_windows(
        {
            "five_hour": {"utilization": 25, "remaining_dollars": 7.5, "limit_dollars": 10},
            "seven_day": {"utilization": 1, "used_dollars": None, "limit_dollars": None},
        },
        plan="Pro",
    )

    assert _quota_title(short) == "Current session · 5 hours · Pro"
    assert _used(short).plain == "2.5 / 10 USD (25.0%)"
    assert weekly.limit is None
    assert _used(weekly).plain == "1.0%"


def test_claude_enterprise_spend_uses_next_utc_month_boundary() -> None:
    [spend] = account_usage._claude_structured_windows(
        {"spend": {"enabled": True, "percent": 46}},
        plan="Enterprise",
        now=datetime(2026, 12, 31, 23, 30, tzinfo=UTC),
    )

    assert spend.period == "monthly"
    assert spend.resets_at == datetime(2027, 1, 1, tzinfo=UTC)


def test_claude_enterprise_spend_prefers_reported_reset() -> None:
    [spend] = account_usage._claude_structured_windows(
        {
            "spend": {
                "enabled": True,
                "percent": 46,
                "resets_at": "2027-02-01T00:00:00Z",
            }
        },
        plan="enterprise",
        now=datetime(2026, 12, 31, 23, 30, tzinfo=UTC),
    )

    assert spend.resets_at == datetime(2027, 2, 1, tzinfo=UTC)


def test_claude_non_enterprise_spend_does_not_infer_reset() -> None:
    [spend] = account_usage._claude_structured_windows(
        {"spend": {"enabled": True, "percent": 46}},
        plan="pro",
        now=datetime(2026, 12, 31, 23, 30, tzinfo=UTC),
    )

    assert spend.resets_at is None
    assert spend.period is None


@pytest.mark.parametrize("options", [["--model", "composer-2.5"], ["--workflow", "review"]])
def test_usage_requires_one_tool_and_a_model_for_capacity_options(options: list[str]) -> None:
    result = CliRunner().invoke(app, ["usage", *options])
    assert result.exit_code == 2


def test_usage_returns_failure_if_no_account_reading_is_available(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(account_usage.shutil, "which", lambda name: None)
    result = CliRunner().invoke(app, ["usage", "-t", "claude"])

    assert result.exit_code == 1
    assert "CLI not found" in result.output


def test_usage_hides_not_installed_tools_unless_explicitly_selected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    all_readings = {
        AIToolID.CLAUDE: AccountUsage(
            source="claude get_usage",
            status=UsageStatus.AVAILABLE,
            observed_at=_NOW,
            windows=(QuotaWindow(name="Current session", used_percent=12),),
        ),
        AIToolID.CODEX: AccountUsage(
            source="codex account/rateLimits/read", status=UsageStatus.NOT_INSTALLED
        ),
        AIToolID.COPILOT: AccountUsage(
            source="copilot account.getQuota", status=UsageStatus.NOT_SIGNED_IN
        ),
    }

    def read(tools: Any) -> list[tuple[AIToolID, AccountUsage]]:
        return [(item, all_readings[item]) for item in tools if item in all_readings]

    monkeypatch.setattr(account_usage, "read_account_usage", read)

    table = CliRunner().invoke(app, ["usage"])
    assert table.exit_code == 0, table.output
    assert "Claude Code" in table.stdout
    assert "GitHub Copilot" in table.stdout
    assert "Codex" not in table.stdout
    assert "CLI not found" not in table.stdout

    json_result = CliRunner().invoke(app, ["usage", "--json"])
    assert json_result.exit_code == 0, json_result.output
    tools = [row["tool"] for row in json.loads(json_result.stdout)]
    assert tools == ["claude", "copilot"]

    explicit = CliRunner().invoke(app, ["usage", "--json", "-t", "codex"])
    assert explicit.exit_code == 1
    [codex] = json.loads(explicit.stdout)
    assert codex["tool"] == "codex"
    assert codex["status"] == "not_installed"


def test_usage_reports_when_no_supported_cli_is_installed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        account_usage,
        "read_account_usage",
        lambda _: [
            (
                AIToolID.CLAUDE,
                AccountUsage(source="claude /usage", status=UsageStatus.NOT_INSTALLED),
            ),
        ],
    )

    table = CliRunner().invoke(app, ["usage"])
    assert table.exit_code == 1
    assert "No supported AI CLIs found." in table.stdout

    json_result = CliRunner().invoke(app, ["usage", "--json"])
    assert json_result.exit_code == 1
    assert json.loads(json_result.stdout) == []


def test_usage_reports_cursor_plan_alongside_grok(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(account_usage, "find_binary", lambda tool: f"/example/{tool.value}")

    def capture(command: list[str], *, cwd: Path, **_: Any) -> CapturedProcess:
        assert cwd != Path.cwd()
        if command[0] == "/example/cursor":
            assert command[1:] == ["about", "--format", "json"]
            return CapturedProcess(
                0, '{"subscriptionTier":"Pro","userEmail":"private@example.test"}', ""
            )
        assert command == ["/example/grok", "usage", "--json"]
        return CapturedProcess(0, '{"plan":"Plus","period":"weekly","usedPercent":51.1}', "")

    monkeypatch.setattr(account_usage, "run_captured", capture)
    args = ["usage", "--tool", "cursor", "--tool", "grok"]
    result = CliRunner().invoke(app, [*args, "--json"])
    assert result.exit_code == 0, result.output
    cursor, grok = json.loads(result.stdout)
    assert cursor["tool"] == "cursor"
    assert cursor["plan"] == "Pro"
    assert cursor["status"] == "partial"
    assert cursor["windows"] == []
    assert "private" not in result.stdout
    assert grok["tool"] == "grok"
    assert grok["windows"][0]["used_percent"] == 51.1
    plan_only = CliRunner().invoke(app, ["usage", "--tool", "cursor", "--json"])
    assert plan_only.exit_code == 0, plan_only.output
    [cursor_only] = json.loads(plan_only.stdout)
    assert cursor_only["plan"] == "Pro"
    assert cursor_only["windows"] == []
    table = CliRunner().invoke(app, ["usage", "--tool", "cursor"])
    assert table.exit_code == 0, table.output
    assert "Pro · No quota reading available" in table.stdout


@pytest.mark.parametrize(
    ("span", "active", "plan", "period", "limit"),
    [
        (
            30,
            True,
            {"includedSpend": 725, "limit": 2000, "totalPercentUsed": 36.25},
            "monthly",
            "20.00",
        ),
        (7, True, {"totalPercentUsed": 25.5}, "weekly", None),
        (30, False, {"includedSpend": 725, "limit": 2000}, None, None),
        (30, True, {"remainingBonus": False}, None, None),
    ],
)
def test_usage_accepts_current_cursor_billing_response(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    span: int,
    active: bool,
    plan: dict[str, Any],
    period: str | None,
    limit: str | None,
) -> None:
    now = datetime.now(UTC)
    start = now - timedelta(days=1 if active else span + 1)
    end = start + timedelta(days=span)
    response = tmp_path / "response.json"
    response.write_text(
        json.dumps(
            {
                "billingCycleStart": str(int(start.timestamp() * 1000)),
                "billingCycleEnd": str(int(end.timestamp() * 1000)),
                "planUsage": plan,
                "spendLimitUsage": {"individualUsed": 150, "pooledUsed": 200},
                "userEmail": "private@example.test",
            }
        )
    )
    monkeypatch.setattr(account_usage, "find_binary", lambda _: pytest.fail("No native quota read"))
    result = CliRunner().invoke(
        app, ["usage", "--tool", "cursor", "--cursor-usage-file", str(response), "--json"]
    )
    (cursor,) = json.loads(result.stdout)
    assert "private" not in result.stdout
    assert cursor["observed_at"] is None
    if period:
        assert result.exit_code == 0, result.output
        (window,) = cursor["windows"]
        assert window["period"] == period
        assert window["limit"] == limit
        assert window["used_percent"] == plan["totalPercentUsed"]
        assert cursor["paid_usage"][0]["used_cents"] == 150
        assert window["used"] == ("7.25" if limit is not None else None)
        assert window["unit"] == ("usd" if limit is not None else None)
    else:
        assert result.exit_code == 1
        assert cursor["status"] == "unavailable"
        assert cursor["windows"] == []


def test_usage_rejects_unsupported_selection_before_querying(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def unexpected(_: object) -> None:
        pytest.fail("Invalid selection must not start native clients")

    monkeypatch.setattr(account_usage, "read_account_usage", unexpected)
    result = CliRunner().invoke(app, ["usage", "-t", "opencode", "--json"])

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
                    "chat": {
                        "remainingPercentage": 80,
                        "usedRequests": 300,
                        "entitlementRequests": 1500,
                        "tokenBasedBilling": True,
                    },
                    "completions": {
                        "remainingPercentage": 100,
                        "entitlementRequests": -1,
                        "tokenBasedBilling": True,
                    },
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
        requests, credits, completions = result.windows
        assert requests.resets_at is None
        assert requests.reset_label == "2026-12-07"
        assert _used(requests).plain == "10 / 50 requests (20.0%)"
        assert _used(credits).plain == "300 / 1,500 AI credits (20.0%)"
        assert completions.unlimited
        assert completions.unit == "requests"


@pytest.mark.parametrize("use_bucket_map", [False, True])
@pytest.mark.parametrize(("used", "limit"), [("5021.15", "25000"), (5021.15, 25000)])
def test_codex_reports_individual_monthly_credit_limit(
    use_bucket_map: bool, used: str | float, limit: str | int
) -> None:
    bucket = {
        "limitId": "codex",
        "planType": "self_serve_business_usage_based",
        "primary": None,
        "secondary": None,
        "individualLimit": {
            "limit": limit,
            "used": used,
            "remainingPercent": 80,
            "resetsAt": 1798761601,
        },
    }
    response = (
        {"rateLimitsByLimitId": {"codex": bucket}} if use_bucket_map else {"rateLimits": bucket}
    )
    [window] = account_usage._codex_windows(response)

    assert window.name == "Monthly credit limit"
    assert window.used_percent == 20
    assert window.window_id == "individualLimit"
    assert window.resets_at == datetime(2027, 1, 1, 0, 0, 1, tzinfo=UTC)
    assert window.model_dump(mode="json")["used"] == "5021.15"
    assert window.model_dump(mode="json")["limit"] == "25000"
    assert _used(window).plain == "5,021.15 / 25,000 credits (20.0%)"


def test_codex_reports_uncapped_usd_spend_alongside_rolling_usage() -> None:
    rolling, monthly = account_usage._codex_windows(
        {
            "rateLimits": {
                "primary": {"usedPercent": 93},
                "individualLimit": {
                    "limit": "unlimited",
                    "used": "47.432",
                    "unit": "usd",
                    "remainingPercent": 100,
                },
            }
        }
    )

    assert rolling.used_percent == 93
    assert monthly.name == "Monthly spend limit"
    assert monthly.unlimited
    assert monthly.used_percent is None
    assert monthly.used == Decimal("47.432")
    assert _used(monthly).plain == "47.432 USD used · Unlimited"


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
                            },
                            {
                                "remaining_fraction": 1,
                                "window": "weekly",
                                "reset_time": "1970-01-01T00:00:00Z",
                            },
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

    gemini, exhausted, untouched = result.windows
    assert gemini.name == "Gemini Models"
    assert exhausted.name == untouched.name == "Claude and GPT models"
    assert [entry.used_percent for entry in result.windows] == [25, 100, 0]
    assert exhausted.model_dump(mode="json")["resets_at"] == "2026-12-05T21:00:00Z"
    assert untouched.resets_at is None
    assert _reset(untouched, _NOW, _NOW) == "—"
