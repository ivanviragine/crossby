"""Common setup contract. No credentials, provider network or model calls."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from crossby import prerequisites as checks
from crossby.ai_tools import account_usage
from crossby.cli import suite
from crossby.cli.main import app
from crossby.models.ai import AIToolID
from crossby.models.usage import AccountUsage, UsageStatus
from crossby.services import tool_inventory
from crossby.utils.versioning import BinaryVersion, VersionProbe, VersionProbeStatus


@pytest.fixture(autouse=True)
def empty(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for key in ("HOME", "USERPROFILE", "PATH", "CODEX_HOME", "CLAUDE_CONFIG_DIR"):
        monkeypatch.setenv(key, str(tmp_path))
    monkeypatch.delenv("WSL_DISTRO_NAME", raising=False)
    monkeypatch.setattr(account_usage, "read_account_usage", lambda _: pytest.fail("account call"))


def installed(monkeypatch: pytest.MonkeyPatch, *tools: str) -> None:
    def probe(binary: str, *, timeout_seconds: float) -> VersionProbe:
        if binary in tools:
            return VersionProbe(VersionProbeStatus.FOUND, BinaryVersion((99, 0, 0), "99.0.0"))
        return VersionProbe(VersionProbeStatus.NOT_INSTALLED)

    monkeypatch.setattr(tool_inventory, "probe_binary_version", probe)


def test_offline_suite_without_tools(tmp_path: Path) -> None:
    command = ["setup", "--suite", "--path", str(tmp_path), "--check", "--json"]
    result = CliRunner().invoke(app, command)
    assert result.exit_code == 0, result.output
    report = json.loads(result.output)
    assert report["github"] == "not_installed"
    assert all(row["account"] == "unchecked" for row in report["tools"].values())
    features = report["features"]
    assert features["crossby / ask"]["state"] == "blocked"
    assert features["crossby / validation"]["state"] == "available"
    assert features["wade / delivery"]["state"] == "blocked"
    assert features["comitia / human runs"]["state"] == "available"
    assert features["magoo / project skills"]["state"] == "available"
    assert features["magoo / local review"]["state"] == "blocked"
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    ("status", "state"),
    [
        (UsageStatus.NOT_SIGNED_IN, "blocked"),
        (UsageStatus.TIMED_OUT, "unknown"),
        (UsageStatus.PARTIAL, "unknown"),
        (UsageStatus.AVAILABLE, "available"),
    ],
)
def test_opt_in_signals_scoped_to_selection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, status: UsageStatus, state: str
) -> None:
    installed(monkeypatch, "claude", "codex")
    calls = []

    def usage(tools: list[AIToolID]) -> list[tuple[AIToolID, AccountUsage]]:
        calls.append(tools)
        return [(AIToolID.CODEX, AccountUsage(source="secret", status=status, plan="secret"))]

    monkeypatch.setattr(account_usage, "read_account_usage", usage)
    offline = checks.inspect_setup(tmp_path, product="crossby", tools=["codex"])
    assert not calls
    assert offline["features"]["ask"]["state"] == "unknown"
    report = checks.inspect_setup(tmp_path, product="crossby", tools=["codex"], accounts=True)
    assert calls == [[AIToolID.CODEX]]
    assert report["features"]["ask"]["state"] == state
    assert "secret" not in json.dumps(report)
    if status is UsageStatus.NOT_SIGNED_IN:
        assert "codex login" in checks.format_setup(report)


def test_any_cli_is_different_from_all_roles_or_schema(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    installed(monkeypatch, "opencode")
    report = checks.inspect_setup(tmp_path, product="suite", accounts=True)
    assert report["tools"]["opencode"]["account"] == "unsupported"
    assert report["features"]["crossby / ask"]["state"] == "unknown"
    assert report["features"]["wade / structured assessment"]["state"] == "blocked"
    assert report["features"]["magoo / interactive ask"]["state"] == "blocked"
    roles = checks.inspect_setup(tmp_path, product="comitia", tools=["opencode", "codex"])
    assert roles["features"]["AI recipes"]["state"] == "blocked"


@pytest.mark.parametrize("system", ["Windows", "Darwin", "Linux"])
def test_platform_matrix(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, system: str) -> None:
    monkeypatch.setattr(checks.platform, "system", lambda: system)
    monkeypatch.setattr(checks.platform, "release", lambda: "6.1")
    monkeypatch.setattr(checks, "_pty_available", lambda: True)
    installed(monkeypatch, "codex")
    report = checks.inspect_setup(tmp_path, product="suite")
    features = report["features"]
    windows = system == "Windows"
    assert report["platform"] == {"Darwin": "macOS"}.get(system, system)
    assert features["crossby / browser terminal"]["state"] == ("blocked" if windows else "unknown")
    assert features["comitia / browser"]["state"] == ("limited" if windows else "available")
    assert features["crossby / menu bar"]["state"] == (
        "limited" if system == "Darwin" else "blocked"
    )
    if windows:
        assert not report["directory_io"] and not report["pty"]
        assert features["wade / offline dashboard"]["state"] == "blocked"
        assert "directory-relative" in features["magoo / local review"]["detail"]


def test_wsl_is_linux_with_its_own_tools(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(checks.platform, "system", lambda: "Linux")
    monkeypatch.setenv("WSL_DISTRO_NAME", "Test")
    report = checks.inspect_setup(tmp_path, product="crossby")
    assert report["platform"] == "Linux (WSL)"
    assert "inside the distribution" in checks.format_setup(report)


def test_github_is_opt_in_and_private(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = []
    monkeypatch.setattr(checks.shutil, "which", lambda name: name if name == "gh" else None)

    def probe(path: Path, *args: str) -> str:
        calls.append(args)
        return "account secret"

    monkeypatch.setattr(checks, "_probe", probe)
    assert checks._github(tmp_path, False) == "unchecked"
    assert not calls
    assert checks._github(tmp_path, True) == "auth status passed"
    assert calls == [("gh", "auth", "status")]


def test_missing_fchmod_does_not_leave_partial_skills(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delattr(os, "fchmod", raising=False)
    command = ["setup", "--tool", "codex", "--path", str(tmp_path)]
    result = CliRunner().invoke(app, command)
    assert result.exit_code == 0, result.output
    assert (tmp_path / ".agents/skills/.crossby-setup-skills.json").is_file()


def test_suite_stops_before_writes_on_missing_packages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(suite, "_program", lambda name: tmp_path / name)
    command = ["setup", "--suite", "--path", str(tmp_path), "--yes"]
    result = CliRunner().invoke(app, command)
    assert result.exit_code == 1
    assert "Missing magoo" in result.output
    assert not list(tmp_path.iterdir())


def test_suite_never_writes_to_parent_checkout(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    child = tmp_path / "child"
    child.mkdir()
    result = CliRunner().invoke(app, ["setup", "--suite", "--path", str(child), "--yes"])
    assert result.exit_code == 1
    assert "checkout root" in result.output
    assert not list(child.iterdir())


def test_suite_skips_unavailable_host_and_never_forces(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tmp_path / "project"
    project.mkdir()
    for program in ("wade", "magoo", "comitia"):
        (tmp_path / program).touch()
    monkeypatch.setattr(suite, "_program", lambda name: tmp_path / name)
    calls = []

    def run(args: list[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        if "--help" not in args:
            calls.append(args)
            assert kwargs["cwd"] == str(project)
        return subprocess.CompletedProcess(args, 0, b"--accounts")

    monkeypatch.setattr(suite.subprocess, "run", run)
    command = ["setup", "--suite", "--path", str(project), "--tool", "copilot"]
    result = CliRunner().invoke(app, command, input="n\n")
    assert result.exit_code == 1
    assert not calls and not list(project.iterdir())
    result = CliRunner().invoke(app, [*command, "--yes"])
    assert result.exit_code == 0, result.output
    assert "no Copilot" in result.output
    assert calls == [
        [tmp_path / "magoo", "setup", "--skills-only", "--tool", "copilot", "--skip-checks"]
    ]
    assert (project / ".github/skills/crossby-ask/SKILL.md").is_file()


def test_account_reader_failure_is_not_a_logout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    installed(monkeypatch, "codex")

    def broken(*args: object) -> None:
        raise OSError("private data")

    monkeypatch.setattr(account_usage, "read_account_usage", broken)
    report = checks.inspect_setup(tmp_path, product="crossby", accounts=True)
    assert report["tools"]["codex"]["account"] == "unavailable"
    assert report["features"]["ask"]["state"] == "unknown"
    assert "private data" not in json.dumps(report)


def test_terminal_can_fail_while_http_and_skills_work(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(checks, "_platform", lambda: "Linux")
    monkeypatch.setattr(checks, "_pty_available", lambda: False)
    report = checks.inspect_setup(tmp_path, product="suite")
    features = report["features"]
    assert features["crossby / browser launcher"]["state"] == "blocked"
    assert features["crossby / project skills"]["state"] == "available"
    assert features["comitia / browser"]["state"] == "available"
    assert features["magoo / browser ask"]["state"] == "blocked"


def test_registration_is_separate_from_personal_skill_detection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "profile"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "none"))
    report = checks.inspect_setup(tmp_path, product="wade")
    assert report["wade_hosts"] == []
    (tmp_path / "profile").mkdir()
    report = checks.inspect_setup(tmp_path, product="wade")
    assert report["wade_hosts"] == ["codex"]
    assert report["features"]["registration"]["state"] == "blocked"


def test_bootstrap_preview_never_creates_environment(tmp_path: Path) -> None:
    import sys

    script = Path(__file__).parents[2] / "scripts/setup-suite.py"
    project = tmp_path / "project"
    project.mkdir()
    env = tmp_path / "suite"
    command = [
        sys.executable,
        str(script),
        "--path",
        str(project),
        "--tool",
        "codex",
        "--env-dir",
        str(env),
        "--preview",
    ]
    result = subprocess.run(command, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    for spec in ("crossby>=0.99.0", "wade-cli>=2.9.0", "comitia>=2.8.0", "magoo-pr>=0.36.0"):
        assert spec in result.stdout
    assert not env.exists() and not list(project.iterdir())
    env.mkdir()
    assert subprocess.run(command, capture_output=True).returncode != 0


def test_plain_setup_does_not_initialize_ai_clients(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def reject(*args: object, **kwargs: object) -> None:
        pytest.fail("plain setup launched an AI tool")

    monkeypatch.setattr(tool_inventory, "probe_binary_version", reject)
    monkeypatch.setattr(
        checks.shutil, "which", lambda name, **kw: name if name == "copilot" else None
    )
    report = checks.inspect_setup(tmp_path, product="suite", versions=False)
    assert report["tools"]["copilot"]["status"] == "unchecked"
    assert report["features"]["crossby / ask"]["state"] == "unknown"
    assert "initialize local caches" in checks.format_setup(report)
    result = CliRunner().invoke(app, ["setup", "--path", str(tmp_path), "--tool", "copilot"])
    assert result.exit_code == 0, result.exception


@pytest.mark.parametrize("system", ["macOS", "Linux", "Linux (WSL)", "Windows"])
def test_install_guides_cover_inventory_and_match_docs(
    system: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from crossby.services.installation import install_guides

    monkeypatch.setattr(checks, "_platform", lambda: system)
    report = checks.inspect_setup(tmp_path, product="suite", versions=False)
    guides = install_guides(system)
    assert guides.keys() == report["tools"].keys()
    text = (Path(__file__).parents[2] / "docs/install.md").read_text("utf-8").replace("\\|", "|")
    for name, guide in guides.items():
        assert report["tools"][name]["install"] == guide
        assert guide["url"].startswith("https://") and guide["url"] in text
        assert guide["login"]
        if name == "cursor" and system == "Windows":
            assert guide["command"] == ""
        else:
            assert guide["command"] and guide["command"] in text
    if system == "Windows":
        assert guides["claude"]["command"].startswith("winget ")
        assert guides["grok"]["command"].endswith(" | iex")
    else:
        assert guides["claude"]["command"].endswith(" | bash")


def test_install_guide_runs_no_client_or_installer(monkeypatch: pytest.MonkeyPatch) -> None:
    def unexpected(*args: object, **kwargs: object) -> None:
        pytest.fail("installation help must never run a subprocess")

    monkeypatch.setattr(checks, "_platform", lambda: "Linux")
    monkeypatch.setattr(subprocess, "Popen", unexpected)
    result = CliRunner().invoke(app, ["tools", "install-guide", "--tool", "codex"])
    assert result.exit_code == 0, result.exception
    assert "npm install -g @openai/codex" in result.output
    assert "codex login" in result.output and "https://github.com/openai/codex" in result.output
    assert "claude" not in result.output
    result = CliRunner().invoke(app, ["tools", "install-guide", "--tool", "unknown"])
    assert result.exit_code == 2


def test_install_help_addresses_the_missing_selected_tool(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    installed(monkeypatch, "codex")
    report = checks.inspect_setup(tmp_path, product="wade", tools=["claude"])
    summary = checks.format_setup(report)
    assert "https://code.claude.com/docs/en/quickstart" in summary
    assert "Install codex if needed" not in summary


def test_summary_answers_first_and_says_each_step_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(checks.platform, "system", lambda: "Linux")
    monkeypatch.setattr(checks, "_pty_available", lambda: True)
    installed(monkeypatch, "claude")
    report = checks.inspect_setup(tmp_path, product="magoo")
    summary = checks.format_setup(report)
    title, answer, *_ = summary.splitlines()
    assert title.startswith("Magoo setup · Linux")
    blocked = sum(f["state"] == "blocked" for f in report["features"].values())
    assert answer.startswith(f"{6 - blocked} of 6 features can run here.")
    assert summary.count("Check that you are signed in to claude.") == 1
    waiting = summary.split("signed in to claude.\n", 1)[1].splitlines()[0]
    assert "local review" in waiting and "browser ask" in waiting
    # One line names every tool that is absent, without a raw state.
    assert "Not installed: copilot, codex" in summary and "not_installed" not in summary
    assert "claude 99.0.0 · sign-in not checked" in summary
    assert "magoo setup --check --accounts" in summary
    assert "[unknown]" not in summary and "account unchecked" not in summary


def test_an_old_tool_and_a_failed_sign_in_name_their_fix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    installed(monkeypatch, "claude")
    report = checks.inspect_setup(tmp_path, product="comitia")
    report["tools"]["claude"] |= {"version": "1.0.0", "status": "outdated", "minimum": "2.1.0"}
    report["github"] = "auth status failed or unavailable"
    summary = checks.format_setup(report)
    assert "claude 1.0.0 · too old, update to 2.1.0 or later" in summary
    assert "gh · sign-in failed or GitHub did not answer" in summary
