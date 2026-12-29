"""Inspect CLI readiness without launching a model or changing setup."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import TypedDict

import typer

from crossby.config.skills import SKILLS_DIR
from crossby.models.ai import AIToolID
from crossby.sync.skill_install import BUNDLED_SKILLS, bundled_skill_root
from crossby.utils.versioning import (
    BinaryVersion,
    VersionProbe,
    VersionProbeStatus,
    parse_semver,
    probe_binary_version,
)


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
        if not file.resolve().is_relative_to(project):
            return "external link"
        if file.resolve() != file:
            return "linked"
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
    from crossby.ai_tools.cursor_family import select_binary
    from crossby.models.usage import UsageStatus

    rows: dict[AIToolID, _Row] = {}

    deadline = time.monotonic() + 10
    probes: dict[str, VersionProbe] = {}

    def check(binary: str) -> VersionProbe:
        if binary not in probes:
            budget = min(3.0, deadline - time.monotonic())
            probes[binary] = probe_binary_version(binary, timeout_seconds=budget)
        return probes[binary]

    candidates: list[VersionProbe] = []

    def version(path: str) -> BinaryVersion | None:
        result = check(path)
        candidates.append(result)
        return result.version

    for tool in AIToolID:
        adapter = AbstractAITool.for_metadata(tool)
        caps = adapter.capabilities()
        if not caps.supports_managed_headless_session:
            continue
        candidates.clear()
        binary = caps.binary
        if tool in (AIToolID.GROK, AIToolID.CURSOR):
            binary = select_binary(tool, probe=version) or ""
        if binary:
            probe = check(binary)
        else:
            # The shared aliases can belong to a different product.
            probe = VersionProbe(VersionProbeStatus.NOT_INSTALLED)
            for result in candidates:
                if result.status != VersionProbeStatus.FOUND:
                    probe = result
                    break
        minimum = adapter.HEADLESS_READ_ONLY_VERIFIED_VERSION or caps.headless.verified_version
        floor = parse_semver(minimum or "")
        status = probe.status.value
        if probe.version and floor and probe.version.normalized < floor:
            status = "outdated"
        directory = SKILLS_DIR.get(tool)
        account = "unchecked"
        if accounts:
            account = "unsupported" if tool not in USAGE_TOOLS else "skipped"
        fallback = "grok" if tool == AIToolID.GROK else "cursor-agent"
        rows[tool] = {
            "binary": Path(binary).name if binary else fallback,
            "version": probe.version.text if probe.version else None,
            "minimum": minimum,
            "status": status,
            "account": account,
            "skills": {name: _skill(path, directory, name) for name in BUNDLED_SKILLS}
            if directory
            else {},
        }
    if accounts:
        selected = [
            tool for tool in USAGE_TOOLS if tool in rows and rows[tool]["status"] == "found"
        ]
        for tool, usage in read_account_usage(selected) if selected else []:
            partial = "partial usage" if usage.windows or usage.paid_usage else "plan only"
            rows[tool]["account"] = {
                UsageStatus.NOT_SIGNED_IN: "sign-in required",
                UsageStatus.AVAILABLE: "usage available",
                UsageStatus.PARTIAL: partial,
            }.get(usage.status, usage.status.value)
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
    if any("missing" in row["skills"].values() for row in rows.values()):
        typer.echo("For missing skills run crossby setup --tool TOOL.")
