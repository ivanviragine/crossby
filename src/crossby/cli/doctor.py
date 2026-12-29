"""Inspect CLI readiness without launching a model or changing setup."""

from __future__ import annotations

import json
from pathlib import Path
from typing import TypedDict

import typer

from crossby.config.skills import SKILLS_DIR
from crossby.sync.skill_install import BUNDLED_SKILLS, bundled_skill_root
from crossby.utils.versioning import parse_semver, probe_binary_version


class _Row(TypedDict):
    binary: str
    version: str | None
    minimum: str | None
    status: str
    account: str
    skills: dict[str, str]


def _skill(project: Path, directory: str, name: str) -> str:
    file = project / directory / name / "SKILL.md"
    try:
        if not file.resolve().is_relative_to(project) or file.is_symlink():
            return "external link"
        if not file.exists():
            return "missing"
        bundled = (bundled_skill_root(name) / "SKILL.md").read_bytes()
        if not file.is_file() or file.stat().st_size != len(bundled):
            return "different"
        return "present" if file.read_bytes() == bundled else "different"
    except (OSError, RuntimeError):
        return "unreadable"


def doctor(
    path: Path = typer.Option(Path("."), "--path", exists=True, file_okay=False, resolve_path=True),
    accounts: bool = typer.Option(
        False, "--accounts", help="Also query supported account usage for sign-in signals."
    ),
    as_json: bool = typer.Option(False, "--json", help="Print machine-readable results."),
) -> None:
    """Check tool versions and project skill files. Account checks are opt-in."""
    from crossby.ai_tools import AbstractAITool
    from crossby.ai_tools.account_usage import USAGE_TOOLS, read_account_usage
    from crossby.models.ai import AIToolID
    from crossby.models.usage import UsageStatus

    rows: dict[AIToolID, _Row] = {}
    for tool in AIToolID:
        caps = AbstractAITool.get(tool).capabilities()
        if not caps.supports_managed_headless_session:
            continue
        probe = probe_binary_version(caps.binary, timeout_seconds=3)
        floor = parse_semver(caps.headless.verified_version or "")
        status = probe.status.value
        if probe.version and floor and probe.version.normalized < floor:
            status = "outdated"
        directory = SKILLS_DIR.get(tool)
        rows[tool] = {
            "binary": caps.binary,
            "version": probe.version.text if probe.version else None,
            "minimum": caps.headless.verified_version,
            "status": status,
            "account": "unchecked",
            "skills": {name: _skill(path, directory, name) for name in BUNDLED_SKILLS}
            if directory
            else {},
        }
    if accounts:
        selected = [tool for tool in USAGE_TOOLS if tool in rows and rows[tool]["version"]]
        for tool, usage in read_account_usage(selected) if selected else []:
            rows[tool]["account"] = {
                UsageStatus.NOT_SIGNED_IN: "sign-in required",
                UsageStatus.AVAILABLE: "usage available",
                UsageStatus.PARTIAL: "partial usage",
            }.get(usage.status, "unknown")
    if as_json:
        typer.echo(json.dumps({"tools": rows}))
        return
    for tool, row in rows.items():
        typer.echo(
            f"{tool.value} ({row['binary']})  {row['version'] or '—'}  {row['status']}  "
            f"minimum {row['minimum'] or 'unknown'}  account {row['account']}"
        )
        if skills := row["skills"]:
            typer.echo("  " + ", ".join(f"{name} {state}" for name, state in skills.items()))
    typer.echo("For missing skills run crossby setup --tool TOOL.")
