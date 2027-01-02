"""The public usage history API and its CLI report."""

import json
import os
import sqlite3
import subprocess
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from stat import S_IMODE
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from crossby.api import (
    RunUsage,
    UsageAttempt,
    UsageHistoryError,
    query_usage_attempts,
    record_usage_attempt,
    resolve_usage_project,
)
from crossby.cli.main import app
from crossby.services import usage_history

START = datetime(2026, 12, 1, tzinfo=UTC)


@pytest.fixture(autouse=True)
def local_history(tmp_path, monkeypatch):
    state = tmp_path / "state"
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    monkeypatch.setenv("LOCALAPPDATA", str(state))
    return state / "crossby" / "usage" / "history.sqlite3"


def attempt(project: Path, attempt_id: str, **kwargs) -> UsageAttempt:
    return UsageAttempt(
        **(
            {
                "attempt_id": attempt_id,
                "app": "example",
                "workflow": "review",
                "project": project,
                "started_at": START,
                "finished_at": START + timedelta(minutes=1),
                "tool": "codex",
                "model": "gpt-6-sol",
                "outcome": "succeeded",
            }
            | kwargs
        )
    )


def test_empty_history_is_read_only(local_history):
    assert query_usage_attempts().attempts == ()
    assert not local_history.parent.exists()


def test_concurrent_recorders_count_attempts_once(tmp_path, local_history):
    project = tmp_path / "repo"
    records = [attempt(project, str(n)) for n in range(12)]
    with ThreadPoolExecutor(max_workers=8) as executor:
        writes = list(executor.map(record_usage_attempt, records * 3))
    assert sum(writes) == 12
    assert set(a.attempt_id for a in query_usage_attempts().attempts) == {str(n) for n in range(12)}
    if os.name == "posix":
        assert S_IMODE(local_history.stat().st_mode) == 0o600
        assert S_IMODE(local_history.parent.stat().st_mode) == 0o700


def test_windows_uses_local_app_data_without_posix_mode_checks(tmp_path, monkeypatch):
    local_app_data = tmp_path / "AppData" / "Local"
    monkeypatch.setenv("LOCALAPPDATA", str(local_app_data))
    windows_os = SimpleNamespace(**(vars(os) | {"name": "nt"}))
    monkeypatch.setattr(usage_history, "os", windows_os)
    path = local_app_data / "crossby" / "usage" / "history.sqlite3"
    path.parent.mkdir(parents=True)
    path.parent.chmod(0o755)
    assert record_usage_attempt(attempt(tmp_path, "first"))
    path.chmod(0o644)
    assert record_usage_attempt(attempt(tmp_path, "second"))
    assert len(query_usage_attempts().attempts) == 2


def test_unsupported_store_schema_is_preserved(tmp_path, local_history):
    attempt_one = attempt(tmp_path, "first")
    assert record_usage_attempt(attempt_one)
    with sqlite3.connect(local_history) as db:
        db.execute("PRAGMA user_version = 99")
    with pytest.raises(UsageHistoryError, match="schema version 99"):
        record_usage_attempt(attempt(tmp_path, "next"))
    with pytest.raises(UsageHistoryError, match="schema version 99"):
        query_usage_attempts()


def test_populated_database_without_a_version_is_not_reported_as_empty(tmp_path, local_history):
    record_usage_attempt(attempt(tmp_path, "first"))
    with sqlite3.connect(local_history) as db:
        db.execute("PRAGMA user_version = 0")
    with pytest.raises(UsageHistoryError, match="no schema version"):
        query_usage_attempts()
    with pytest.raises(UsageHistoryError, match="no schema version"):
        record_usage_attempt(attempt(tmp_path, "next"))


def test_invalid_row_does_not_hide_other_attempts(tmp_path, local_history):
    record_usage_attempt(attempt(tmp_path, "first"))
    record_usage_attempt(attempt(tmp_path, "second"))
    with sqlite3.connect(local_history) as db:
        db.execute("UPDATE attempts SET record = '{}' WHERE attempt_id = 'first'")
    report = query_usage_attempts()
    assert report.skipped_records == 1
    assert [a.attempt_id for a in report.attempts] == ["second"]
    result = CliRunner().invoke(app, ["stats", "--all-projects", "--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["skipped_records"] == 1


def test_projects_follow_git_worktrees_but_keep_separate_repos(tmp_path):
    def git(*args):
        subprocess.run(["git", *args], check=True, capture_output=True)

    root = tmp_path / "project"
    linked = tmp_path / "linked"
    clone = tmp_path / "clone"
    git("init", str(root))
    git(
        "-C",
        str(root),
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.test",
        "commit",
        "--allow-empty",
        "-m",
        "initial",
    )
    git("-C", str(root), "worktree", "add", "--detach", str(linked))
    git("clone", str(root), str(clone))
    nested = linked / "src"
    nested.mkdir()

    canonical = resolve_usage_project(root)
    assert resolve_usage_project(nested) == canonical
    assert resolve_usage_project(clone) != canonical
    assert resolve_usage_project(tmp_path) == tmp_path.resolve()
    assert record_usage_attempt(attempt(nested, "linked", working_dir=linked))
    assert record_usage_attempt(attempt(resolve_usage_project(clone), "clone"))
    report = query_usage_attempts(project=canonical)
    assert [a.attempt_id for a in report.attempts] == ["linked"]
    assert report.attempts[0].project == canonical


def test_project_filters_normalize_symlink_aliases(tmp_path):
    canonical = tmp_path / "project"
    canonical.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(canonical, target_is_directory=True)
    record_usage_attempt(attempt(alias, "first"))
    for key in (alias, canonical):
        assert query_usage_attempts(project=key).attempts[0].project == canonical.resolve()


def test_failed_git_probe_cannot_split_a_project(tmp_path, monkeypatch):
    root = tmp_path / "project"
    subprocess.run(["git", "init", str(root)], check=True, capture_output=True)
    monkeypatch.setattr("crossby.services.usage_history.git_common_directory", lambda _path: None)
    with pytest.raises(UsageHistoryError, match="Could not resolve the Git repository"):
        record_usage_attempt(attempt(root, "first"))
    assert query_usage_attempts().attempts == ()


def test_separate_metadata_and_bare_repositories_use_their_own_key(tmp_path):
    checkout = tmp_path / "checkout"
    metadata = tmp_path / "metadata"
    bare = tmp_path / "bare.git"
    subprocess.run(
        ["git", "init", "--separate-git-dir", str(metadata), str(checkout)],
        check=True,
        capture_output=True,
    )
    subprocess.run(["git", "init", "--bare", str(bare)], check=True, capture_output=True)
    record_usage_attempt(attempt(checkout, "checkout"))
    record_usage_attempt(attempt(bare, "bare"))
    for folder, expected in [(checkout, metadata), (bare, bare)]:
        assert query_usage_attempts(project=folder).attempts[0].project == expected.resolve()


def test_date_filters_use_exact_utc_boundaries(tmp_path):
    local = START.astimezone(timezone(timedelta(hours=-3)))
    before = local - timedelta(microseconds=1)
    for attempt_id, instant in [("before", before), ("in", local), ("after", START + timedelta(1))]:
        record_usage_attempt(attempt(tmp_path, attempt_id, started_at=instant, finished_at=instant))
    report = query_usage_attempts(since=START, until=START + timedelta(days=1))
    assert [a.attempt_id for a in report.attempts] == ["in"]


def test_cli_uses_invocation_totals_including_failed_attempts(tmp_path):
    run = RunUsage(scope="invocation", source="native", total_tokens=0, reported_cost_usd=0)
    failed = attempt(tmp_path.resolve(), "failed", usage=run, outcome="failed")
    assert record_usage_attempt(failed)
    assert not record_usage_attempt(failed.model_copy(update={"outcome": "succeeded"}))
    snapshot = RunUsage(scope="session", source="native", total_tokens=12345)
    record_usage_attempt(attempt(tmp_path.resolve(), "snapshot", usage=snapshot))
    record_usage_attempt(attempt(tmp_path / "other", "other"))
    runner = CliRunner()
    arguments = ["stats", "--all-projects", "--project", str(tmp_path), "--since", "2026-12-01"]

    result = runner.invoke(app, arguments, terminal_width=160)
    assert result.exit_code == 0, result.output
    assert "0 (1/2)" in result.output
    assert "12,345" not in result.output
    result = runner.invoke(app, [*arguments, "--json"])
    assert result.exit_code == 0, result.output
    data = json.loads(result.stdout)
    assert data["schema_version"] == 1
    assert len(data["attempts"]) == 2
    failed, snapshot = data["attempts"]
    assert failed["outcome"] == "failed"
    assert failed["usage"]["reported_cost_usd"] == 0
    assert failed["usage"]["input_tokens"] is None
    assert snapshot["usage"]["scope"] == "session"


@pytest.mark.parametrize(
    "arguments",
    [
        ["--json"],
        ["--all-projects", "--session", "id", "--tool", "codex"],
        ["--all-projects", "--since", "invalid"],
        ["--all-projects", "--since", "2026-12-02", "--until", "2026-12-01"],
    ],
)
def test_cli_rejects_incompatible_history_flags(arguments):
    result = CliRunner().invoke(app, ["stats", *arguments])
    assert result.exit_code == 2, result.output


def test_optional_native_details_and_group_coverage(tmp_path, local_history):
    from crossby.ai_tools.claude import _reported_usage
    from crossby.api import AIToolID
    from crossby.services.ask import _usage

    for i, (cache, out, thinking, cost) in enumerate(
        [(15998, 8384, 5391, 0.295672), (5171, 3322, 1453, 0.107816)]
    ):
        raw = _reported_usage(
            {
                "usage": {
                    "input_tokens": 2,
                    "output_tokens": out,
                    "cache_read_input_tokens": 0,
                    "cache_creation_input_tokens": cache,
                },
                "modelUsage": {
                    "claude-opus-5-6": {
                        "costBasis": "list",
                        "provider": "firstParty",
                        "costUSD": cost,
                        "thinkingTokens": thinking,
                    }
                },
                "total_cost_usd": cost,
            },
            None,
        )
        assert "details" not in _usage(AIToolID.CLAUDE, raw).model_dump()
        u = _usage(AIToolID.CLAUDE, raw, enriched=True, version="2.1")
        row = attempt(tmp_path, str(i), tool="claude", usage=u.model_dump())
        assert record_usage_attempt(row)
        assert not record_usage_attempt(row.model_copy(update={"usage": None}))
    record_usage_attempt(
        attempt(
            tmp_path,
            "session",
            usage={"scope": "session", "source": "test", "reported_cost_usd": 4},
        )
    )
    with sqlite3.connect(local_history) as db:
        assert db.execute("pragma user_version").fetchone() == (1,)
        assert all(
            "details" not in json.loads(r)["usage"]
            for (r,) in db.execute("select record from attempts")
        )
    assert query_usage_attempts().attempts[0].usage.details is None
    detail = query_usage_attempts(include_details=True).attempts[0].usage.details
    assert detail.models[0].cost_basis == "list"
    assert detail.installed_version == "2.1"
    result = CliRunner().invoke(app, ["stats", "--all-projects", "--group-by", "day", "--json"])
    group = json.loads(result.stdout)["groups"][0]
    assert group["attempts"] == 3
    assert group["price_bases"] == {"list": 2}
    metrics = group["metrics"]
    for k, v in {
        "reported_cost_usd": "0.403488",
        "input_tokens": 4,
        "cached_tokens": 0,
        "cache_creation_tokens": 21169,
        "output_tokens": 11706,
        "reasoning_tokens": 6844,
    }.items():
        assert metrics[k] == {"value": v, "reported": 2}
    assert metrics["total_tokens"]["value"] is None


def test_cost_only_and_mixed_model():
    from crossby.ai_tools.claude import _reported_usage

    assert _reported_usage({"total_cost_usd": 0}, None).reported_cost_usd == 0
    for value in (-1, True, float("nan"), float("inf")):
        assert _reported_usage({"total_cost_usd": value}, None) is None
    usage = _reported_usage(
        {
            "total_cost_usd": 1,
            "modelUsage": {
                "x": {"provider": "a", "costUSD": 0.6},
                "y": {"provider": "b", "costUSD": 0.4},
            },
        },
        None,
    )
    assert usage.details.provider == "mixed"
    assert usage.details.cost_basis is None
    assert usage.reported_cost_usd == 1


def test_launch_receipt_requires_exact_fresh_binding(monkeypatch, tmp_path):
    from uuid import uuid4

    from crossby import api

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    sessions = tmp_path / "sessions"
    sessions.mkdir()
    sid = str(uuid4())
    data = [
        {"type": "session_meta", "payload": {"id": sid, "cwd": str(tmp_path)}},
        {
            "type": "event_msg",
            "payload": {"type": "token_count", "info": {"total_token_usage": {"input_tokens": 17}}},
        },
    ]
    (sessions / f"rollout-day-{sid}.jsonl").write_text("\n".join(map(json.dumps, data)))
    for source, other in [("startup", False), ("resume", False), ("startup", True)]:
        capture = api.InteractiveUsage()
        with capture.bind(api.AIToolID.CODEX, tmp_path, ["codex"], {}) as env:
            monkeypatch.setenv("CROSSBY_CODEX_LAUNCH", env["CROSSBY_CODEX_LAUNCH"])
            api.record_codex_start(sid, str(tmp_path), source)
            if other:
                api.record_codex_start(str(uuid4()), str(tmp_path), "startup")
        if source == "startup" and not other:
            assert capture.usage.input_tokens == 17
        else:
            assert capture.usage is None
    cmd = ["claude", "prompt"]
    capture = api.InteractiveUsage()
    with capture.bind(api.AIToolID.CLAUDE, tmp_path, cmd, None):
        assert cmd[1] == "--session-id"
    assert capture.usage is None


@pytest.mark.parametrize(("owner", "segment"), [("magoo", "review"), ("comitia", "panel")])
def test_frozen_owner_report_matches_local_history_once(tmp_path, owner, segment):
    from crossby.api import UsageDetails

    route = UsageDetails(requested_model="alias", route_companies=("aws", "anthropic"))
    for key, cost in [("hidden-1", 0.0), ("hidden-2", 0.38), ("unrelated", 99.0)]:
        record_usage_attempt(
            attempt(
                tmp_path,
                key,
                app=owner,
                usage=RunUsage(
                    source="provider", scope="invocation", reported_cost_usd=cost, details=route
                ),
            )
        )
    payload = dict(
        version=1,
        owner=owner,
        segment=segment,
        run=5,
        revision=33,
        membership="complete",
        frozen=True,
        scope="invocation",
        source="owner",
        returned=2,
        uncertain=0,
        metrics={"reported_cost_usd": dict(amount="0.38", reported=2, unit="USD")},
        members=[
            dict(attempt_id="hidden-1", status="succeeded", reported_cost_usd="0"),
            dict(attempt_id="hidden-2", status="succeeded", reported_cost_usd="0.38"),
        ],
    )
    report = tmp_path / "owner.json"

    def read(data, by="route", project=tmp_path):
        report.write_text(json.dumps({"usage_summary_v1": data}))
        args = [
            "stats",
            "--all-projects",
            "--project",
            str(project),
            "--reconcile",
            str(report),
            "--json",
            "--group-by",
            by,
        ]
        result = CliRunner().invoke(app, args)
        assert result.exit_code == 0, result.output
        assert "hidden-" not in result.output
        return json.loads(result.stdout)

    r = read(payload)
    assert r["status"] == "matched" and r["reported_cost_usd"] == "0.38"
    (row,) = r["groups"]
    assert row["key"] == "aws → anthropic" and row["attempts"] == 2
    assert row["metrics"]["reported_cost_usd"]["reported"] == 2
    assert read(payload, "requested_model")["groups"][0]["key"] == "alias"
    assert read(payload, "provider")["groups"][0]["key"] is None
    assert read(payload, project=tmp_path / "other")["status"] == "missing_history"
    assert read(dict(payload, membership="partial"))["status"] == "incomplete"
    assert read(dict(payload, frozen=False))["status"] == "incomplete"
    assert read(dict(payload, uncertain=1))["status"] == "incomplete"
    assert read({"withheld": True}) == {"status": "withheld"}
    a, b = payload["members"]
    for members in (
        [a, a],
        [b, a, b],
        [dict(a, reported_cost_usd="0.38"), dict(b, reported_cost_usd="0")],
    ):
        gap = read(dict(payload, members=members))
        assert gap["status"] == "disagreement" and gap["reported_cost_usd"] == "0.38"
        assert "groups" not in gap


def test_insights_allocate_before_filtering_and_keep_zero(tmp_path):
    root = Path(tmp_path.anchor) / "usage-fixtures"
    for idx, (project, tokens, usd) in enumerate(
        [("p", 100, None), ("other", 300, 0.0), ("pytest-99/p", 200, None)]
    ):
        record_usage_attempt(
            attempt(
                root / project,
                str(idx),
                usage=RunUsage(
                    scope="invocation", source="test", total_tokens=tokens, reported_cost_usd=usd
                ),
            )
        )
    path = tmp_path / "plans.json"
    plan = dict(tool="codex", start="2026-12-01", end="2027-01-01", fee_usd=20, used_percent=50)
    path.write_text(json.dumps([plan]))
    args = ["stats", "--all-projects", "--insights", "--plans", str(path), "--json"]
    runner = CliRunner()
    output = runner.invoke(app, args)
    assert output.exit_code == 0, output.output
    data = json.loads(output.stdout)
    assert "estimates" not in data and data["excluded_tests"] == 1
    [row] = data["groups"]
    assert (
        float(row["estimated_usd"]) == 2.5 and row["metrics"]["reported_cost_usd"]["reported"] == 1
    )
    output = runner.invoke(app, [*args, "--project", str(root / "p"), "--estimate-members"])
    [link] = json.loads(output.stdout)["estimates"]
    assert link["attempt_id"] == "0" and float(link["estimated_usd"]) == 2.5
    assert link["method"] == "plan_tokens"
    for invalid in (
        [plan, plan],
        [dict(plan, used_percent=101)],
        [dict(plan, fee_usd=True)],
        [dict(plan, pool_key="p")],
    ):
        path.write_text(json.dumps(invalid))
        assert runner.invoke(app, args).exit_code == 2


def test_quota_window_and_peers_are_separate(tmp_path):
    from crossby.api import UsageDetails
    from crossby.services.usage_insights import estimates

    charges = [
        dict(
            pool_key="pool",
            window_id=k,
            unit="percentage_points",
            quantity=value,
            source="account_delta",
            observed_from=START,
            observed_to=START + timedelta(minutes=2),
        )
        for k, value in (("week", 30), ("month", 3))
    ]
    row = attempt(tmp_path, "x", quota_charges=charges)
    plan = dict(
        tool="codex",
        start="2026-12-01",
        end="2027-01-01",
        fee_usd=20,
        used_percent=50,
        pool_key="pool",
        window_id="month",
    )
    result = estimates([row], json.dumps([plan]).encode())
    assert float(result["x"]["estimated_usd"]) == 0.6
    peer = attempt(tmp_path, "late")
    assert estimates([row], json.dumps([plan]).encode(), history=(row, peer)) == {}
    native = attempt(tmp_path, "native", quota_charges=[dict(charges[1], source="native_charge")])
    assert "native" in estimates([native, peer], json.dumps([plan]).encode())
    records = [
        attempt(
            tmp_path,
            str(i),
            usage=RunUsage(
                scope="invocation",
                source="test",
                reported_cost_usd=i,
                details=UsageDetails(cost_basis="list"),
            ),
        )
        for i in range(5)
    ]
    assert estimates([row, *records[:-1]], b"[]") == {}
    assert estimates([row, *records], b"[]")["x"]["estimated_usd"] == "2.0"
    assert estimates([attempt(tmp_path, "y", outcome="failed"), *records], b"[]") == {}


def test_subscription_labels_and_weights(tmp_path, monkeypatch):
    from crossby.ai_tools import account_usage

    def unexpected(*args):
        pytest.fail("offline reports must never query accounts")

    monkeypatch.setattr(account_usage, "read_account_usage", unexpected)
    root = Path(tmp_path.anchor) / "usage-fixtures"
    for name, counters in (
        ("a", dict(input_tokens=60, output_tokens=40, cached_tokens=45)),
        ("b", dict(total_tokens=200, input_tokens=1, output_tokens=1)),
        ("c", dict(total_tokens=100, reported_cost_usd=0)),
    ):
        record_usage_attempt(
            attempt(root, name, usage=RunUsage(scope="invocation", source="test", **counters))
        )
    path = tmp_path / "plans.json"
    plan = dict(tool="codex", start="2026-12-01", end="2027-01-01", plan="Plus", used_percent=40)
    path.write_text(json.dumps([plan]))
    args = ["stats", "--all-projects", "--insights", "--plans", str(path)]
    runner = CliRunner()
    result = runner.invoke(app, [*args, "--json", "--estimate-members"])
    assert result.exit_code == 0, result.output
    data = json.loads(result.stdout)
    [group] = data["groups"]
    assert {k: float(v) for k, v in group["cost_sources"].items()} == {
        "provider": 0,
        "calculated_public": 6,
    }
    assert group["methods"] == {"plan_tokens": 2}
    first, second = sorted(data["estimates"], key=lambda r: r["attempt_id"])
    assert float(first["estimated_usd"]) == 2 and float(second["estimated_usd"]) == 4
    assert first["cost_source"] == "calculated" and first["price_source"] == "public"
    assert first["plan_source"] == "manual" and first["fee_usd"] == "20"
    assert first["price_url"] == "https://help.openai.com/en/articles/6950777-what-is-chatgpt-plus"
    text = runner.invoke(app, args).output
    assert "[Provider]" in text and "[Calculated · public price]" in text
    for fee in (0, 10):
        path.write_text(json.dumps([dict(plan, fee_usd=fee)]))
        out = runner.invoke(app, [*args, "--detect-plans", "--json", "--estimate-members"])
        override = json.loads(out.stdout)
        assert all(x["price_source"] == "manual" for x in override["estimates"])
        assert float(override["groups"][0]["cost_sources"]["calculated_manual"]) == fee * 0.3
        assert "calculated_public" not in override["groups"][0]["cost_sources"]


def test_plan_lookup_uses_exact_provider_tiers_and_matching_cycle(tmp_path, monkeypatch):
    from crossby.ai_tools import account_usage
    from crossby.models.usage import AccountUsage, QuotaWindow
    from crossby.services.plan_prices import lookup
    from crossby.services.usage_insights import estimates

    assert lookup("codex", "ProLite").usd == 100
    assert lookup("codex", "plus").usd == 20
    assert lookup("grok", "Plus").usd == 8
    assert lookup("copilot", "pro+").usd == 39
    assert lookup("copilot", "pro").usd == 10
    assert lookup("codex", "self_serve_business_prolite") is None
    assert lookup("unknown", "Plus") is None
    start = datetime.now(UTC).replace(day=1)
    end = (start + timedelta(days=32)).replace(day=1)
    call = attempt(tmp_path, "x", started_at=start, finished_at=start + timedelta(minutes=1))
    plan = dict(tool="codex", start=str(start.date()), end=str(end.date()), used_percent=10)
    seen = []
    windows = [QuotaWindow(name="weekly", plan="prolite", used_percent=92)]

    def read(tools):
        seen.append([t.value for t in tools])
        return [(tools[0], AccountUsage(source="test", status="available", windows=windows))]

    monkeypatch.setattr(account_usage, "read_account_usage", read)

    def estimate(**kwargs):
        return estimates([call], json.dumps([dict(plan, **kwargs)]).encode(), detect_plans=True)[
            "x"
        ]

    with pytest.raises(ValueError, match="detect-plans"):
        estimates([call], json.dumps([plan]).encode())
    with pytest.raises(ValueError, match="current period"):
        estimate(start="2001-01-01", end="2001-02-01")
    with pytest.raises(ValueError, match="monthly cycle"):
        estimate(end=str((start + timedelta(days=7)).date()))
    with pytest.raises(ValueError, match="monthly cycle"):
        estimate(pool_key="p", window_id="weekly")
    with pytest.raises(ValueError, match="fee_usd"):
        estimate(plan="enterprise")
    assert not seen
    result = estimate()
    assert result["plan_source"] == "provider" and result["price_source"] == "public"
    assert float(result["estimated_usd"]) == 10
    assert seen == [["codex"]]
    reading = CliRunner().invoke(app, ["usage", "--tool", "codex", "--json"])
    assert json.loads(reading.stdout)[0]["plan_price"]["monthly_usd"] == "100"
    windows.append(QuotaWindow(name="daily", plan="Plus"))
    with pytest.raises(ValueError, match="unambiguous"):
        estimate()
    assert float(estimate(fee_usd=42)["estimated_usd"]) == 4.2


@pytest.mark.parametrize(
    ("tool", "tier", "usd"),
    [
        ("opencode", "Go", 10),
        ("opencode", "OpenCode Go+", 40),
        ("copilot", "Copilot Pro+", 39),
        ("vscode", "Copilot Pro", 10),
        ("antigravity", "Google AI Ultra 20x", 199.99),
        ("antigravity-cli", "Ultra 5x", 99.99),
        ("antigravity-cli", "Google AI Pro", 19.99),
        ("antigravity-cli", "Plus", 7.99),
        ("grok", "Premium", 30),
        ("cursor", "Super", 100),
        ("cursor", "Pro+", 60),
        ("cursor", "Pro", 20),
        ("cursor", "Ultra", 200),
        ("codex", "ChatGPT Go", 8),
        ("codex", "pro", 200),
        ("codex", "promax", 500),
        ("claude", "Max 5x", 100),
        ("claude", "Max 20x", 200),
    ],
)
def test_price_catalog(tool, tier, usd):
    from crossby.services.plan_prices import lookup

    price = lookup(tool, tier)
    assert price and float(price.usd) == usd and price.url.startswith("https://")
    assert lookup(tool, tier + " Enterprise") is None
    assert lookup("antigravity-cli", "Ultra") is None


@pytest.mark.parametrize(
    ("tool", "model", "source", "expected"),
    [
        ("codex", "gpt-6.2-sol", "codex result", "1.05"),
        ("codex", "gpt-6.2-sol", "crossby.implementation_transcript", "2.05"),
        ("antigravity-cli", "gemini-4-neon", "test", "3.075"),
        ("grok", "grok-4.7", "test", "1.25"),
        ("antigravity-cli", "claude-sonnet-5-5-high", "test", "2.05"),
        ("claude", "claude-sonnet-5.6", "test", "2.05"),
    ],
)
def test_token_prices_and_disjoint_cache(tmp_path, tool, model, source, expected):
    from decimal import Decimal

    from crossby.api import UsageDetails
    from crossby.services.usage_insights import estimates

    usage = RunUsage(
        scope="invocation",
        source=source,
        input_tokens=1000000,
        output_tokens=0,
        cached_tokens=500000,
        total_tokens=1000000,
        details=UsageDetails(reasoning_tokens=8888),
    )
    call = attempt(tmp_path, "call", tool=tool, model=model, usage=usage)
    entry = estimates([call], b"[]")["call"]
    assert entry["basis"] == "api_equivalent" and entry["price_source"] == "api"
    assert Decimal(entry["estimated_usd"]) == Decimal(expected)
    assert entry["price_url"].startswith("https://") and entry["price_checked"]


def test_token_pricing_missing_mixed_manual_and_reported(tmp_path):
    from crossby.api import ModelUsage, UsageDetails
    from crossby.services.usage_insights import estimates

    def quote(model="gpt-6.3-astra", raw=b"[]", **changes):
        fields = dict(scope="invocation", source="codex result", input_tokens=100, output_tokens=50)
        call = attempt(tmp_path, "call", model=model, usage=RunUsage(**(fields | changes)))
        return estimates([call], raw)

    assert not quote(reported_cost_usd=0)
    assert not quote(scope="session")
    assert not quote(input_tokens=None)
    assert not quote(input_tokens=0, output_tokens=0)
    assert not quote(cached_tokens=101)
    assert not quote(model="gpt-6.3-astra-unknown")
    assert not quote(model=None)
    first = ModelUsage(model="gpt-6.2-sol")
    assert not quote(details=UsageDetails(models=(first, ModelUsage(model="gpt-6.3-astra"))))
    observed = quote(details=UsageDetails(models=(first,)))["call"]
    assert observed["rate_model"] == "gpt-6.2-sol"
    assert float(observed["estimated_usd"]) == 0.0007
    override = b'{"rates":{"local":{"input":0,"output":0,"cached":0}}}'
    manual = quote("local", override)["call"]
    assert manual["price_source"] == "manual_api" and float(manual["estimated_usd"]) == 0
    with pytest.raises(ValueError):
        quote("local", override.replace(b"0", b"-1"))


def test_live_backfill_across_apps_is_read_only(tmp_path, local_history, monkeypatch):
    from crossby.api import usage_insights
    from crossby.services.usage_insights import pricing_path

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    root = Path(tmp_path.anchor) / "usage-fixtures"
    usage = RunUsage(scope="invocation", source="test", input_tokens=1000000, output_tokens=0)
    for key, name in [("a", "magoo"), ("b", "comitia")]:
        record_usage_attempt(attempt(root, key, app=name, model="gpt-6.2-sol", usage=usage))
    record_usage_attempt(attempt(root, "c", app="other"))
    before = local_history.read_bytes()
    data = usage_insights(members=True)
    assert len(data["estimates"]) == 2
    assert data["groups"][0]["coverage"]["counts"] == dict(provider=0, calculated=2, unknown=1)
    assert data["groups"][0]["coverage"]["percentages"]["calculated"] == 66.7
    plan = dict(tool="codex", start="2026-12-01", end="2027-01-01", fee_usd=30, used_percent=50)
    pricing_path().parent.mkdir(parents=True)
    pricing_path().write_text(json.dumps([plan]))
    filtered = usage_insights(app="magoo", members=True)
    assert float(filtered["groups"][0]["cost_sources"]["calculated_manual"]) == 5
    assert [e["attempt_id"] for e in filtered["estimates"]] == ["a"]
    assert local_history.read_bytes() == before


def test_saved_current_tier_repeats_offline(tmp_path, monkeypatch):
    from crossby.ai_tools import account_usage
    from crossby.models.usage import AccountUsage
    from crossby.services.usage_insights import estimates, pricing_path

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    current = datetime.now(UTC).replace(day=1)
    plan = dict(
        tool="codex",
        start=str(current.date()),
        end=str((current + timedelta(days=32)).date().replace(day=1)),
        used_percent=25,
        repeat_monthly=True,
    )
    data = tmp_path / "plans.json"
    data.write_text(json.dumps([plan]))

    def detect(tools):
        return [(tools[0], AccountUsage(source="test", status="available", plan="Plus"))]

    monkeypatch.setattr(account_usage, "read_account_usage", detect)
    args = [
        "stats",
        "--all-projects",
        "--insights",
        "--plans",
        str(data),
        "--detect-plans",
        "--save-pricing",
        "--json",
    ]
    runner = CliRunner()
    result = runner.invoke(app, args)
    assert result.exit_code == 0, result.output
    raw = pricing_path().read_bytes()
    assert runner.invoke(app, args).exit_code == 2 and pricing_path().read_bytes() == raw
    monkeypatch.setattr(account_usage, "read_account_usage", lambda tools: pytest.fail("offline"))
    later = current + timedelta(days=99)
    call = attempt(tmp_path, "later", started_at=later, finished_at=later)
    row = estimates([call], raw)["later"]
    assert row["plan_source"] == "provider" and float(row["estimated_usd"]) == 5
    if os.name == "posix":
        assert S_IMODE(pricing_path().stat().st_mode) == 0o600


def test_monthly_anchor_survives_short_month(tmp_path):
    from crossby.services.usage_insights import estimates

    base = dict(
        tool="codex",
        start="2026-01-31",
        end="2026-02-28",
        fee_usd=10,
        used_percent=100,
        repeat_monthly=True,
    )
    calls = []
    for day in ("2026-01-30", "2026-02-27", "2026-02-28", "2026-03-30", "2026-03-31"):
        start = datetime.fromisoformat(day).replace(tzinfo=UTC)
        calls.append(attempt(tmp_path, day, started_at=start, finished_at=start))
    result = estimates(calls, json.dumps([base]).encode())
    assert {d: float(e["estimated_usd"]) for d, e in result.items()} == {
        "2026-02-27": 10,
        "2026-02-28": 5,
        "2026-03-30": 5,
        "2026-03-31": 10,
    }
    with pytest.raises(ValueError, match="Overlapping"):
        estimates(
            calls, json.dumps([base, dict(base, start="2026-05-01", end="2026-06-01")]).encode()
        )


@pytest.mark.parametrize("source", ["grok result", "crossby.headless_session", "grok usage"])
def test_grok_native_cache_is_a_subset_even_for_bound_result(tmp_path, source):
    from decimal import Decimal

    from crossby.services.usage_insights import estimates

    sample = json.loads(
        (Path(__file__).parents[1] / "fixtures/transcripts/grok_usage.json").read_text()
    )["turns"][0]
    usage = RunUsage(
        scope="invocation",
        source=source,
        input_tokens=sample["inputTokens"],
        output_tokens=sample["outputTokens"],
        cached_tokens=sample["cachedReadTokens"],
        total_tokens=sample["totalTokens"],
    )
    call = attempt(tmp_path, "grok", model="grok-4.7", tool="grok", usage=usage)

    def price(u):
        result = estimates([call.model_copy(update={"usage": u})], b"[]")
        return Decimal(result["grok"]["estimated_usd"])

    assert price(usage) == Decimal("0.017296")
    separate = usage.model_copy(update={"input_tokens": 7139})
    assert price(separate) == price(usage)
    if source != "grok usage":
        assert price(separate.model_copy(update={"total_tokens": None})) == price(usage)
