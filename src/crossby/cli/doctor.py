"""Inspect CLI readiness without launching a model or changing setup."""

from __future__ import annotations

import json
from pathlib import Path

import typer

from crossby.prerequisites import format_setup, inspect_setup


def doctor(
    path: Path = typer.Option(Path("."), "--path", exists=True, file_okay=False, resolve_path=True),
    accounts: bool = typer.Option(
        False, "--accounts", help="Also query supported account usage for sign-in signals."
    ),
    as_json: bool = typer.Option(False, "--json", help="Print machine-readable results."),
) -> None:
    """Check tool versions and project skill files. Account checks are opt-in."""
    report = inspect_setup(path, product="crossby", accounts=accounts)
    if as_json:
        typer.echo(json.dumps(report))
        return
    typer.echo(format_setup(report))
    for tool, row in report["tools"].items():
        if skills := row["skills"]:
            typer.echo(
                f"  {tool}  " + ", ".join(f"{name} {state}" for name, state in skills.items())
            )
    if any("missing" in row["skills"].values() for row in report["tools"].values()):
        typer.echo("For missing skills run crossby setup --tool TOOL.")
