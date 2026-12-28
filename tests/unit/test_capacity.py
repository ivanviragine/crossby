"""Quota binding, freshness, and estimates from observed consumption."""

import json
import sqlite3
from datetime import UTC, datetime, timedelta

import pytest
from typer.testing import CliRunner

from crossby.ai_tools import account_usage
from crossby.api import (
    AIToolID,
    CapacityTarget,
    QuotaCharge,
    QuotaSpend,
    QuotaWindow,
    UsageAttempt,
    UsageStatus,
    measure_capacity_charges,
    preview_capacity,
    record_usage_attempt,
)
from crossby.cli.main import app
from crossby.models.usage import AccountUsage
from crossby.routes import Route
from crossby.services import capacity


@pytest.fixture(autouse=True)
def isolate_context(tmp_path, monkeypatch):
    state = str(tmp_path / "state")
    monkeypatch.setenv("XDG_STATE_HOME", state)
    monkeypatch.setenv("LOCALAPPDATA", state)
    for overrides in capacity._AUTH_OVERRIDES.values():
        for key in overrides:
            monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(
        capacity, "route", lambda *args, **kwargs: Route("xai", ("xai",), "fixture")
    )


def _grok_reading(
    now, *, account_key="account-a", used=80, observed_at=None, resets_at=None, plan="Plus"
):
    return AccountUsage(
        source="grok usage",
        status=UsageStatus.AVAILABLE,
        observed_at=observed_at or now,
        account_key=account_key,
        windows=(
            QuotaWindow(
                name=plan,
                pool_id="included",
                window_id="weekly",
                period="weekly",
                used_percent=used,
                resets_at=resets_at or now + timedelta(days=1),
            ),
        ),
        paid_usage=(QuotaSpend(source="Grok Build overage", used_cents=999),),
    )


def _antigravity_reading(now):
    return AccountUsage(
        source="agy usage",
        status=UsageStatus.AVAILABLE,
        observed_at=now,
        windows=(
            QuotaWindow(
                name="Gemini Models",
                pool_id="Gemini Models",
                window_id="gemini-weekly",
                period="weekly",
                window_minutes=10080,
                used_percent=90,
                resets_at=now + timedelta(days=4),
                models=("Gemini 4 Neon", "Gemini 4 Carbon"),
            ),
            QuotaWindow(
                name="Gemini Models",
                pool_id="Gemini Models",
                window_id="gemini-5h",
                period="5h",
                window_minutes=300,
                used_percent=20,
                resets_at=now + timedelta(hours=4),
                models=("Gemini 4 Neon", "Gemini 4 Carbon"),
            ),
        ),
    )


def _target(path, model="composer-2.5", **kwargs):
    return CapacityTarget(
        **(
            {"tool": AIToolID.GROK, "model": model, "working_dir": path, "workflow": "review"}
            | kwargs
        )
    )


def _attempt(target, when, key, **kwargs):
    return UsageAttempt(
        **(
            {
                "attempt_id": key,
                "app": "magoo",
                "workflow": target.workflow,
                "project": target.working_dir,
                "working_dir": target.working_dir,
                "tool": target.tool,
                "model": target.model,
                "started_at": when,
                "finished_at": when + timedelta(seconds=15),
                "outcome": "succeeded",
            }
            | kwargs
        )
    )


def test_native_grok_numeric_identity_is_bound_only_when_unchanged(tmp_path, monkeypatch):
    monkeypatch.setattr(account_usage, "find_binary", lambda _tool: "grok")
    ids = iter([123, None, 123, 123, 456, 123, None, None])

    def native(command, cwd):
        if command[1] == "whoami":
            return json.dumps({"isAuthenticated": True, "userInfo": {"userId": next(ids)}})
        return '{"status":"ok","plan":"Plus","period":"weekly","usedPercent":30}'

    monkeypatch.setattr(account_usage, "_command_output", native)
    stable = account_usage._read_tool_usage(AIToolID.GROK, tmp_path, True)
    changed = account_usage._read_tool_usage(AIToolID.GROK, tmp_path, True)
    unconfirmed = account_usage._read_tool_usage(AIToolID.GROK, tmp_path, True)
    assert stable.account_key and stable.account_key != "123"
    assert changed.account_key is None
    assert unconfirmed.account_key is None
    assert stable.windows[0].pool_id == "included"
    assert "account_key" not in stable.model_dump()


def test_legacy_grok_included_pool_requires_a_successful_reading():
    result = {"period": "weekly", "plan": "Plus", "usedPercent": 20}
    assert account_usage._grok_windows(result)[0].pool_id == "included"
    assert account_usage._grok_windows(result | {"partialFailure": True})[0].pool_id is None
    assert account_usage._grok_windows(result | {"status": "failed"})[0].pool_id is None


def test_legacy_antigravity_model_groups_are_matched_from_native_names(tmp_path, monkeypatch):
    monkeypatch.setattr(account_usage.shutil, "which", lambda _name: "agy")
    payload = {
        "command": {
            "name": "usage",
            "data": {
                "groups": [
                    {
                        "name": "Gemini Models",
                        "buckets": [
                            {"remaining_fraction": 0.6, "window": "5 hours"},
                            {"remaining_fraction": 0.2, "window": "7 days"},
                        ],
                    }
                ],
            },
        },
    }
    monkeypatch.setattr(account_usage, "_command_output", lambda *_: json.dumps(payload))
    matches, effort, unknown = preview_capacity(
        [
            _target(tmp_path, "gemini-4-neon", tool=AIToolID.ANTIGRAVITY_CLI),
            _target(tmp_path, "gemini-4-neon-high", tool=AIToolID.ANTIGRAVITY_CLI),
            _target(tmp_path, "gemini-unknown", tool=AIToolID.ANTIGRAVITY_CLI),
        ]
    )
    assert matches.status == "available"
    assert matches.limiting_window.reading.window_minutes == 10080
    assert effort.windows[0].pool_key == matches.windows[0].pool_key
    assert unknown.status == "unknown"


def test_antigravity_keeps_fixed_suffix_ids_when_matching_quota_groups(tmp_path, monkeypatch):
    reading = _antigravity_reading(datetime.now(UTC))
    scoped = tuple(
        w.model_copy(update={"models": ("GPT OSS 120B Medium",)}) for w in reading.windows
    )
    reading = reading.model_copy(update={"windows": scoped})
    monkeypatch.setattr(capacity, "read_capacity_usage", lambda scopes: {scopes[0]: reading})
    [preview] = preview_capacity(
        [_target(tmp_path, "gpt-oss-120b-medium", tool=AIToolID.ANTIGRAVITY_CLI)]
    )
    assert preview.status == "available"


def test_batch_reuses_account_reads_and_keeps_paid_usage_out_of_headroom(tmp_path, monkeypatch):
    now = datetime.now(UTC)
    readings = {
        AIToolID.GROK: _grok_reading(now),
        AIToolID.ANTIGRAVITY_CLI: _antigravity_reading(now),
        AIToolID.CODEX: AccountUsage(
            source="codex account/rateLimits/read",
            status=UsageStatus.AVAILABLE,
            observed_at=now,
            windows=(QuotaWindow(name="Codex", pool_id="codex", used_percent=50),),
        ),
    }
    calls = []

    def read(scopes):
        calls.append(tuple(scopes))
        return {scope: readings[scope[0]] for scope in scopes}

    monkeypatch.setattr(capacity, "read_capacity_usage", read)
    grok, composer, third_party, neon, carbon, codex = preview_capacity(
        [
            _target(tmp_path, "grok-4.7"),
            _target(tmp_path),
            _target(tmp_path, "claude-opus-5.5"),
            _target(tmp_path, "gemini-4-neon", tool=AIToolID.ANTIGRAVITY_CLI),
            _target(tmp_path, "gemini-4-carbon", tool=AIToolID.ANTIGRAVITY_CLI),
            _target(tmp_path, "gpt-6.2-sol", tool=AIToolID.CODEX),
        ]
    )
    assert calls == [
        (
            (AIToolID.GROK, tmp_path.resolve()),
            (AIToolID.ANTIGRAVITY_CLI, tmp_path.resolve()),
            (AIToolID.CODEX, None),
        )
    ]
    assert grok.status == composer.status == "available"
    assert composer.windows[0].pool_key == grok.windows[0].pool_key
    assert composer.windows[0].account_verified
    assert composer.windows[0].remaining_percent == 20
    assert composer.windows[0].estimate is None
    assert composer.windows[0].fit == "unknown"
    assert composer.paid_usage[0].used_cents == 999
    assert third_party.status == codex.status == "unknown"
    assert third_party.unbound_windows and codex.unbound_windows
    assert neon.status == carbon.status == "available"
    assert neon.limiting_window.window_id == "gemini-weekly"
    assert neon.windows[0].pool_key == carbon.windows[1].pool_key
    assert not neon.windows[0].account_verified


def test_custom_launch_and_ambient_key_do_not_read_the_default_account(tmp_path, monkeypatch):
    monkeypatch.setenv("XAI_API_KEY", "overridden")

    def read(scopes):
        assert not scopes
        return {}

    monkeypatch.setattr(capacity, "read_capacity_usage", read)
    previews = preview_capacity(
        [_target(tmp_path), _target(tmp_path, tool=AIToolID.CODEX, launch="custom")]
    )
    assert all(report.status == "unknown" and report.observed_at is None for report in previews)


def test_grok_effort_variants_bind_without_assuming_fast_usage(tmp_path, monkeypatch):
    usage = _grok_reading(datetime.now(UTC), plan="New subscriber plan")
    monkeypatch.setattr(capacity, "read_capacity_usage", lambda scopes: {scopes[0]: usage})
    base, medium, parameter, fast = preview_capacity(
        [
            _target(tmp_path, "grok-4.7"),
            _target(tmp_path, "grok-4.7-medium"),
            _target(tmp_path, "grok-4.7[reasoning_effort=high]"),
            _target(tmp_path, "grok-4.7-medium-fast"),
        ]
    )
    assert {p.windows[0].pool_key for p in (base, medium, parameter)} == {base.windows[0].pool_key}
    assert base.windows[0].account_verified
    assert not base.windows[0].stable_pool
    assert fast.status == "unknown"


def test_composer_fast_draws_from_the_same_pool_on_compatible_plans(tmp_path, monkeypatch):
    usage = _grok_reading(datetime.now(UTC), plan="Premium")
    monkeypatch.setattr(capacity, "read_capacity_usage", lambda scopes: {scopes[0]: usage})
    base, fast = preview_capacity([_target(tmp_path), _target(tmp_path, "composer-2.5-fast")])
    assert fast.windows[0].pool_key == base.windows[0].pool_key
    assert fast.windows[0].stable_pool


def test_stale_and_reset_readings_do_not_look_like_known_headroom(tmp_path, monkeypatch):
    now = datetime.now(UTC)
    stale = _grok_reading(now, observed_at=now - timedelta(minutes=3))
    reset = _grok_reading(now, resets_at=now - timedelta(seconds=1))
    incomplete = _antigravity_reading(now)
    incomplete = incomplete.model_copy(update={"windows": incomplete.windows[:1]})
    reads = iter([stale, reset, incomplete])
    monkeypatch.setattr(capacity, "read_capacity_usage", lambda scopes: {scopes[0]: next(reads)})
    [first] = preview_capacity([_target(tmp_path)])
    [second] = preview_capacity([_target(tmp_path)])
    [third] = preview_capacity([_target(tmp_path, "gemini-4-neon", tool=AIToolID.ANTIGRAVITY_CLI)])
    assert first.status == "stale" and not first.windows
    assert second.status == "partial" and second.windows[0].remaining_percent is None
    assert third.status == "partial" and third.windows[0].remaining_percent == 10


@pytest.mark.parametrize(
    "change",
    [
        "match",
        "alias",
        "partial",
        "reset",
        "account",
        "overlap",
        "zero",
        "late",
        "exhausted",
        "missing-reset",
    ],
)
def test_measurement_respects_window_identity_timing_and_overlap(tmp_path, monkeypatch, change):
    now = datetime.now(UTC)
    started = now - timedelta(seconds=22)
    target = _target(tmp_path)
    first = _grok_reading(now, observed_at=started - timedelta(seconds=1))
    second = _grok_reading(
        now,
        used={"zero": 80, "exhausted": 100}.get(change, 85),
        account_key="account-b" if change == "account" else "account-a",
        resets_at=now + timedelta(days=3) if change == "reset" else None,
    )
    if change == "partial":
        second = second.model_copy(update={"status": UsageStatus.PARTIAL})
    if change == "missing-reset":
        first = first.model_copy(
            update={"windows": (first.windows[0].model_copy(update={"resets_at": None}),)}
        )
        second = second.model_copy(
            update={"windows": (second.windows[0].model_copy(update={"resets_at": None}),)}
        )
    reads = iter([first, second])
    monkeypatch.setattr(capacity, "read_capacity_usage", lambda scopes: {scopes[0]: next(reads)})
    [before] = preview_capacity([target], estimate_runs=False)
    [after] = preview_capacity([target], estimate_runs=False)
    if change == "missing-reset":
        assert before.status == "partial"
        assert before.windows[0].remaining_percent == 20
        assert not before.windows[0].can_measure_account_delta
    when = started - timedelta(seconds=2) if change == "late" else started
    directory = target.working_dir
    if change == "alias":
        directory = tmp_path / "alias"
        directory.symlink_to(target.working_dir, target_is_directory=True)
    recorded = _attempt(target, when, "one", working_dir=directory)
    charges = measure_capacity_charges(recorded, before, after, overlapping=change == "overlap")
    if change in ("match", "alias", "partial"):
        assert len(charges) == 1
        assert charges[0].quantity == 5
        assert charges[0].unit == "percentage_points"
        assert charges[0].source == "account_delta"
    else:
        assert charges == ()


def test_estimate_counts_comparable_nonoverlapping_attempts_only(tmp_path, monkeypatch):
    now = datetime.now(UTC)
    target = _target(tmp_path, diff_lines=100)
    reading = _grok_reading(now, used=94)
    monkeypatch.setattr(capacity, "read_capacity_usage", lambda scopes: {scopes[0]: reading})
    [cold] = preview_capacity([target])
    window = cold.windows[0]

    def record(key, day, quantity, size=100):
        started = now - timedelta(days=day)
        charge = QuotaCharge(
            pool_key=window.pool_key,
            window_id=window.window_id,
            unit="percentage_points",
            quantity=quantity,
            source="account_delta",
            observed_from=started - timedelta(seconds=1),
            observed_to=started + timedelta(seconds=16),
        )
        record_usage_attempt(
            _attempt(target, started, key, quota_charges=(charge,), diff_lines=size)
        )

    record("one", 1, 2)
    record("two", 2, 4)
    record("three", 3, 7)
    record("different-size", 4, 10, size=500)
    record("overlap", 5, 30)
    record_usage_attempt(_attempt(target, now - timedelta(days=5), "peer"))
    record_usage_attempt(_attempt(target, now - timedelta(days=6), "damaged"))
    database = tmp_path / "state" / "crossby" / "usage" / "history.sqlite3"
    with sqlite3.connect(database) as connection:
        connection.execute("UPDATE attempts SET record = '{}' WHERE attempt_id = 'damaged'")

    [forecast] = preview_capacity([target])
    estimate = forecast.windows[0].estimate
    assert estimate is not None
    assert estimate.sample_count == 3
    assert estimate.quantity == 7
    assert estimate.confidence == "low"
    assert forecast.windows[0].fit == "exceeds"
    assert forecast.estimated_runs_left == 0
    assert forecast.history_skipped_records == 1
    assert forecast.history_status == "available"

    args = [
        "usage",
        "--tool",
        "grok",
        "--model",
        "composer-2.5",
        "--workflow",
        "review",
        "--directory",
        str(tmp_path),
        "--diff-lines",
        "100",
    ]
    reading = _grok_reading(now, used=79)
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 0, result.output
    assert "Plus · weekly" in result.stdout
    assert "~3 · 3 samples" in result.stdout
    assert "Limiting quota" in result.stdout and "low confidence" in " ".join(result.stdout.split())
    assert "About 3 comparable runs left on included quota." in result.stdout
    result = CliRunner().invoke(app, [*args, "--json"])
    assert result.exit_code == 0, result.output
    report = json.loads(result.stdout)
    assert report["estimated_runs_left"] == 3
    assert report["windows"][0]["estimate"]["quantity"] == 7

    args[args.index("review")] = "unmeasured"
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 0, result.output
    assert "Comparable quota measurements are needed" in result.stdout


def test_exhausted_short_window_limits_runs_without_history(tmp_path, monkeypatch):
    now = datetime.now(UTC)
    usage = _antigravity_reading(now)
    weekly, short = usage.windows
    usage = usage.model_copy(
        update={"windows": (weekly, short.model_copy(update={"used_percent": 100}))}
    )
    monkeypatch.setattr(capacity, "read_capacity_usage", lambda scopes: {scopes[0]: usage})

    [preview] = preview_capacity(
        [
            _target(tmp_path, model="Gemini 4 Neon", tool=AIToolID.ANTIGRAVITY_CLI),
        ]
    )

    assert preview.estimated_runs_left == 0
    assert [window.estimated_runs_left for window in preview.windows] == [None, 0]
    assert all(window.estimate is None for window in preview.windows)


@pytest.mark.parametrize(
    ("runs", "complete", "expected"),
    [((4, 2), True, 2), ((4, None), True, None), ((4,), False, None), ((4, 0), False, 0)],
)
def test_run_capacity_respects_all_included_windows(runs, complete, expected):
    reading = QuotaWindow(name="test")
    windows = tuple(
        capacity.CapacityWindow(
            reading=reading,
            pool_key="pool",
            window_id=str(index),
            account_verified=True,
            stable_pool=True,
            can_measure_account_delta=True,
            estimated_runs_left=count,
        )
        for index, count in enumerate(runs)
    )
    assert capacity._runs_left_across_windows(windows, complete=complete) == expected


def test_history_read_failure_is_visible_without_hiding_headroom(tmp_path, monkeypatch):
    usage = _grok_reading(datetime.now(UTC))
    monkeypatch.setattr(capacity, "read_capacity_usage", lambda scopes: {scopes[0]: usage})

    def broken(**_kwargs):
        raise capacity.UsageHistoryError("database unavailable")

    monkeypatch.setattr(capacity, "query_usage_attempts", broken)
    [preview] = preview_capacity([_target(tmp_path)])
    assert preview.status == "available"
    assert preview.history_status == "unavailable"
    assert preview.windows[0].estimate is None


def test_native_probe_receives_each_launch_directory(tmp_path, monkeypatch):
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()
    now = datetime.now(UTC)
    calls = []

    def native(tool, cwd, identify_account):
        assert identify_account
        calls.append((tool, cwd))
        return _grok_reading(now, account_key=cwd.name)

    monkeypatch.setattr(account_usage, "_read_tool_usage", native)
    one, two = preview_capacity([_target(first), _target(second)])
    assert set(calls) == {(AIToolID.GROK, first.resolve()), (AIToolID.GROK, second.resolve())}
    assert one.windows[0].pool_key != two.windows[0].pool_key
