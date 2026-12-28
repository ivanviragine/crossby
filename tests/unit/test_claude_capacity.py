"""Claude subscription usage is eligible only with matching, current account evidence."""

import json
import os
from datetime import UTC, datetime, timedelta

import pytest

from crossby import routes
from crossby.ai_tools import account_usage
from crossby.ai_tools.plan_process import CapturedProcess
from crossby.api import AIToolID, CapacityTarget, preview_capacity

SONNET = "claude-sonnet-5.6"
OPUS = "claude-opus-5-6"


@pytest.fixture
def native(tmp_path, monkeypatch):
    for name in list(os.environ):
        if name.upper().startswith(("ANTHROPIC_", "CLAUDE_")):
            monkeypatch.delenv(name)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(routes, "_claude_managed_settings", list)
    monkeypatch.setattr(account_usage.shutil, "which", lambda name: name)
    auth = dict(
        loggedIn=True,
        authMethod="claude.ai",
        apiProvider="firstParty",
        email="private@example.com",
        orgName="private team",
        orgId="private id",
        subscriptionType="pro",
    )
    account = dict(email=auth["email"], organization=auth["orgName"], apiProvider="firstParty")
    reset = (datetime.now(UTC) + timedelta(hours=2)).isoformat()
    limits = {
        "five_hour": {"utilization": 20, "resets_at": reset},
        "seven_day": {"utilization": 40, "resets_at": reset},
        "seven_day_sonnet": {"utilization": 100, "resets_at": reset},
        "seven_day_opus": None,
        "limits": [{"kind": "session"}, {"kind": "weekly_all"}],
        "model_scoped": [],
        "spend": {"enabled": True, "percent": 4},
    }
    payload = dict(rate_limits_available=True, subscription_type="pro", rate_limits=limits)
    probe = dict(
        login=auth, confirmed=dict(auth), account=account, payload=payload, limits=limits, calls=[]
    )

    def capture(command, **kwargs):
        calls = probe["calls"]
        calls.append(command)
        if "auth" in command:
            assert command == ["claude", "auth", "status", "--json"]
            return CapturedProcess(
                0, json.dumps(probe["login" if len(calls) == 1 else "confirmed"]), ""
            )
        if "/usage" in command:
            return CapturedProcess(
                0, "Current session: 20% used\nCurrent week (all models): 40% used", ""
            )
        assert "--restricted" in command and "--safe-mode" in command
        assert [json.loads(x)["request"]["subtype"] for x in kwargs["input_text"].splitlines()] == [
            "initialize",
            "get_usage",
        ]
        frames = [
            dict(
                type="control_response",
                response=dict(request_id=key, subtype="success", response=value),
            )
            for key, value in [("initialize", dict(account=account)), ("usage", payload)]
        ]
        return CapturedProcess(0, "\n".join(map(json.dumps, frames)), "")

    monkeypatch.setattr(account_usage, "run_captured", capture)
    return probe


def target(path, model=SONNET, launch="managed"):
    return CapacityTarget(tool=AIToolID.CLAUDE, model=model, working_dir=path, launch=launch)


def test_preview_does_not_suggest_unavailable_history_estimates(native, tmp_path):
    from typer.testing import CliRunner

    from crossby.cli.main import app

    result = CliRunner().invoke(
        app, ["usage", "--tool", "claude", "--model", OPUS, "--directory", str(tmp_path)]
    )
    assert result.exit_code == 0
    assert "current reading only" in result.stdout and "--workflow" not in result.stdout


def test_shared_windows_and_family_cap_are_bound_once(native, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    sonnet, opus = preview_capacity([target(tmp_path), target(other, OPUS)])
    assert len(native["calls"]) == 3
    assert sonnet.status == opus.status == "available"
    assert [w.window_id for w in sonnet.windows] == ["five_hour", "seven_day", "seven_day_sonnet"]
    assert [w.window_id for w in opus.windows] == ["five_hour", "seven_day"]
    assert sonnet.limiting_window.remaining_percent == 0
    assert opus.limiting_window.remaining_percent == 60
    assert {w.pool_key for w in (*sonnet.windows, *opus.windows)} == {sonnet.windows[0].pool_key}
    assert all(
        w.account_verified and not w.stable_pool and not w.can_measure_account_delta
        for w in sonnet.windows
    )
    assert [w.window_id for w in sonnet.unbound_windows] == ["spend"]
    assert all(
        tag not in sonnet.model_dump_json()
        for tag in ("private@example.com", "private team", "private id")
    )


@pytest.mark.parametrize(
    ("section", "change"),
    [
        ("login", {"authMethod": "api_key"}),
        ("confirmed", {"orgId": "other"}),
        ("login", {"loggedIn": False}),
        ("confirmed", {"email": "other"}),
        ("account", {"organization": "other"}),
        ("account", {"apiProvider": "bedrock"}),
        ("account", {"apiKeySource": "custom"}),
        ("payload", {"subscription_type": "enterprise"}),
        ("payload", {"rate_limits_available": False}),
        ("limits", {"five_hour": None}),
        ("limits", {"seven_day": None}),
        ("limits", {"model_scoped": [{"id": "unknown"}]}),
        ("limits", {"limits": [{"kind": "future"}]}),
        ("limits", {"limits": [{"kind": "session", "scope": "unknown"}]}),
        ("limits", {"seven_day_oauth_apps": {"utilization": 20}}),
        ("limits", {"seven_day_sonnet": {"utilization": 20}}),
        ("limits", {"seven_day_sonnet": {"utilization": "broken"}}),
    ],
)
def test_uncertain_readings_are_only_informational(native, tmp_path, section, change):
    native[section].update(change)
    [p] = preview_capacity([target(tmp_path)])
    assert p.status == "unknown" and not p.windows and p.unbound_windows


def test_expired_and_locked_windows(native, tmp_path):
    w = native["limits"]["five_hour"]
    w["resets_at"] = (datetime.now(UTC) - timedelta(seconds=10)).isoformat()
    [p] = preview_capacity([target(tmp_path)])
    assert p.status == "partial" and p.windows[0].remaining_percent is None
    w["locked_reason"] = "paused"
    [p] = preview_capacity([target(tmp_path)])
    assert p.status == "unknown"


def test_text_fallback_and_enterprise_spend_do_not_supply_included_capacity(native, tmp_path):
    native["limits"].clear()
    [text] = preview_capacity([target(tmp_path)])
    assert text.source == "claude /usage" and text.status == "unknown"
    for key in ("login", "confirmed"):
        native[key]["subscriptionType"] = "enterprise"
    native["account"]["planTier"] = "enterprise"
    native["payload"]["subscription_type"] = "enterprise"
    native["limits"]["spend"] = {"enabled": True, "percent": 3}
    [spent] = preview_capacity([target(tmp_path)])
    assert spent.status == "unknown" and not spent.windows
    assert spent.unbound_windows[0].period == "monthly"


@pytest.mark.parametrize("model", ["sonnet", "claude-sonnet-999", "claude-fable-5.1", "unknown"])
def test_only_explicit_supported_models(native, tmp_path, model):
    [p] = preview_capacity([target(tmp_path, model)])
    assert p.status == "unknown" and not p.windows


@pytest.mark.parametrize(
    "settings",
    [
        {"env": {"ANTHROPIC_API_KEY": "configured"}},
        {"env": {"CLAUDE_CODE_USE_BEDROCK": "1"}},
        {"env": {"ANTHROPIC_BASE_URL": "https://proxy.example"}},
        {"apiKeyHelper": "custom"},
        {"modelOverrides": {"sonnet": "other"}},
    ],
)
def test_custom_project_or_login_does_not_use_default_account(
    native, tmp_path, monkeypatch, settings
):
    project = tmp_path / "repo"
    folder = project / ".claude"
    folder.mkdir(parents=True)
    (folder / "settings.local.json").write_text(json.dumps(settings))
    for p in preview_capacity(
        [target(project), target(tmp_path, launch="resume"), target(tmp_path, launch="custom")]
    ):
        assert p.status == "unknown" and not p.windows
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "override")
    assert preview_capacity([target(tmp_path)])[0].status == "unknown"
    assert not native["calls"]
