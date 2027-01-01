"""Inspect CLI readiness without launching a model or changing setup."""

from __future__ import annotations

import shutil
import time
from pathlib import Path
from typing import TypedDict

from crossby.config.skills import SKILLS_DIR
from crossby.models.ai import AIToolID
from crossby.services.installation import install_guides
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
    install: dict[str, str]
    version: str | None
    minimum: str | None
    status: str
    account: str
    skills: dict[str, str]
    schema: bool
    detected: bool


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


def tool_inventory(
    path: Path,
    *,
    system: str,
    accounts: bool,
    selected_tools: tuple[str, ...],
    include_skills: bool,
    versions: bool,
) -> dict[AIToolID, _Row]:
    """Inventory all CLI adapters, querying accounts only for requested tools."""
    from crossby.ai_tools import AbstractAITool
    from crossby.ai_tools.account_usage import USAGE_TOOLS, read_account_usage
    from crossby.ai_tools.cursor_family import select_binary
    from crossby.models.usage import UsageStatus

    rows: dict[AIToolID, _Row] = {}
    guides = install_guides(system)

    deadline = time.monotonic() + 10
    probes: dict[str, VersionProbe] = {}

    def check(binary: str) -> VersionProbe:
        if not versions:
            # Some CLI launchers unpack hundreds of MB even for --version.
            return VersionProbe(
                VersionProbeStatus.UNPARSEABLE
                if shutil.which(binary)
                else VersionProbeStatus.NOT_INSTALLED
            )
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
        if not versions and probe.status != VersionProbeStatus.NOT_INSTALLED:
            status = "unchecked" if binary else "unverified alias"
        if probe.version and floor and probe.version.normalized < floor:
            status = "outdated"
        directory = SKILLS_DIR.get(tool) if include_skills else None
        account = "unchecked"
        if accounts:
            account = "unsupported" if tool not in USAGE_TOOLS else "skipped"
        fallback = "grok" if tool == AIToolID.GROK else "cursor-agent"
        rows[tool] = {
            "install": guides[tool.value],
            "binary": Path(binary).name if binary else fallback,
            "version": probe.version.text if probe.version else None,
            "minimum": minimum,
            "status": status,
            "account": account,
            "schema": caps.headless.supports_response_schema,
            "detected": bool(binary) and status != "not_installed",
            "skills": {name: _skill(path, directory, name) for name in BUNDLED_SKILLS}
            if directory
            else {},
        }
    if accounts:
        selected = [
            tool
            for tool in USAGE_TOOLS
            if tool in rows
            and rows[tool]["status"] == "found"
            and (not selected_tools or tool.value in selected_tools)
        ]
        try:
            readings = read_account_usage(selected) if selected else []
        except (OSError, RuntimeError, ValueError):
            # A shared transport or temp directory failure is not a failed login.
            for tool in selected:
                rows[tool]["account"] = "unavailable"
            return rows
        for tool, usage in readings:
            partial = "partial usage" if usage.windows or usage.paid_usage else "plan only"
            rows[tool]["account"] = {
                UsageStatus.NOT_SIGNED_IN: "sign-in required",
                UsageStatus.AVAILABLE: "usage available",
                UsageStatus.PARTIAL: partial,
            }.get(usage.status, usage.status.value)
    return rows
