"""Plan suite setup before any writes. Each project owns its own installer."""

from __future__ import annotations

import os
import subprocess
import sysconfig
from pathlib import Path
from typing import Any

import typer

from crossby.config.skills import SKILLS_DIR


def _program(name: str) -> Path:
    # Never run a different or older global installation found on PATH.
    return Path(sysconfig.get_path("scripts")) / (name + (".exe" if os.name == "nt" else ""))


def plan_suite(
    project: Path, choice: str, register: bool, report: dict[str, Any]
) -> dict[str, Any]:
    errors: list[str] = []
    skipped: list[str] = []
    commands: list[list[str]] = []
    git = report["git"]
    if not report["writable"]:
        errors.append("Choose a writable project folder.")
    if (git["checkout"] and not git["root"]) or (
        not (project / ".git").exists() and any((p / ".git").exists() for p in project.parents)
    ):
        errors.append("Use --path with the checkout root. Some tools install at the Git root.")
    # Older versions may have different overwrite defaults. Refuse before the first write.
    for name, subcommand in (("comitia", "setup"), ("magoo", "setup"), ("wade", "init")):
        if not _program(name).is_file():
            errors.append(
                f"Missing {name} in this environment. Run CROSSBY's scripts/setup-suite.py."
            )
            continue
        if name == "wade" and not register and not report["directory_io"]:
            continue
        try:
            result = subprocess.run(
                [_program(name), subcommand, "--help"],
                capture_output=True,
                timeout=20,
                env={**os.environ, "NO_COLOR": "1", "TERM": "dumb", "COLUMNS": "120"},
            )
            if not result.returncode and b"--accounts" in result.stdout:
                continue
        except (OSError, subprocess.SubprocessError):
            pass
        errors.append(f"Cannot verify {name} setup support. Install matching suite versions.")
    if choice == "copilot":
        skipped.append("Comitia has no Copilot discuss skill.")
    else:
        commands.append(["comitia", "setup", "--skill-only", "--host", choice, "--skip-checks"])
    commands.append(["magoo", "setup", "--skills-only", "--tool", choice, "--skip-checks"])
    if register:
        registration = report["features"]["wade / registration"]
        if registration["state"] == "blocked":
            errors.append("Cannot register WADE. " + registration["detail"])
        else:
            commands.append(["wade", "repo", "add", ".", "--no-hooks"])
    else:
        skipped.append("WADE personal registration is optional. Run wade repo add . --no-hooks.")
    directories = list(
        dict.fromkeys(
            directory for host, directory in SKILLS_DIR.items() if choice in ("all", host.value)
        )
    )
    return {
        "project": str(project),
        "tool": choice,
        "crossby_skills": directories,
        "commands": commands,
        "skipped": skipped,
        "errors": errors,
    }


def confirm_suite(plan: dict[str, Any], *, check: bool, yes: bool) -> None:
    typer.echo(f"Project  {plan['project']}")
    typer.echo("CROSSBY skills  " + ", ".join(plan["crossby_skills"]))
    for command in plan["commands"]:
        typer.echo("  " + " ".join(arg for arg in command if arg != "--skip-checks"))
        if command[0] == "wade":
            typer.echo("  WADE manages personal skills for detected profiles and hook preferences.")
    for reason in plan["skipped"]:
        typer.echo("Skipped  " + reason)
    for reason in plan["errors"]:
        typer.echo("Blocked  " + reason)
    if check:
        return
    if plan["errors"]:
        raise typer.Exit(1)
    if not yes and not typer.confirm("Install project skills with these settings?", default=False):
        raise typer.Exit(1)


def run_companions(plan: dict[str, Any]) -> None:
    """Run installers serially. Never add --force or bypass WADE's own consent."""
    for name, *args in plan["commands"]:
        try:
            status = subprocess.run([_program(name), *args], cwd=plan["project"]).returncode
        except OSError as exc:
            typer.echo(str(exc), err=True)
            status = 1
        if status:
            typer.echo(
                f"{name} setup stopped. Earlier changes remain. Fix the issue and rerun.", err=True
            )
            raise typer.Exit(1)
    typer.echo("Suite setup complete. Reload your coding host to discover the project skills.")
