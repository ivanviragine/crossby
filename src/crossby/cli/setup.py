"""Install Crossby's user-facing skills independently of project configuration."""

import json
from pathlib import Path

import typer

from crossby.cli.suite import confirm_suite, plan_suite, run_companions
from crossby.config.skills import SKILLS_DIR
from crossby.models.ai import AIToolID
from crossby.prerequisites import format_setup, inspect_setup
from crossby.sync.skill_install import BUNDLED_SKILLS, install_bundle
from crossby.sync.skills_provenance import has_pristine_setup_skills, record_setup_skills
from crossby.ui.console import console


def setup(
    path: Path = typer.Option(Path("."), "--path", help="Project root directory."),
    tool: str = typer.Option(
        "all",
        "--tool",
        "-t",
        help="Install for claude, codex, cursor, grok, copilot, antigravity-cli, or all.",
    ),
    force: bool = typer.Option(False, "--force", help="Replace files from an existing bundle."),
    check: bool = typer.Option(False, "--check", "--preview", help="Inspect without writing."),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable --check output."),
    accounts: bool = typer.Option(False, "--accounts", help="Opt in to account and gh queries."),
    suite: bool = typer.Option(False, "--suite", help="Set up all four tools in one environment."),
    register_wade: bool = typer.Option(
        False, "--register-wade", help="Also run wade repo add . --no-hooks."
    ),
    yes: bool = typer.Option(
        False, "--yes", help="Accept the suite plan. WADE consent is separate."
    ),
) -> None:
    """Check prerequisites and install project skills."""
    if as_json and not check:
        raise typer.BadParameter("Use --json with --check.")
    if not suite and (yes or register_wade):
        raise typer.BadParameter("--register-wade and --yes require --suite.")
    if force and (check or suite):
        raise typer.BadParameter("--force is for individual CROSSBY installs only.")
    project = path.resolve()
    if not project.is_dir():
        console.error(f"Project directory does not exist: {project}")
        raise typer.Exit(1)

    tools = {tool_id.value: directory for tool_id, directory in SKILLS_DIR.items()}
    choice = tool.strip().lower()
    if choice == "antigravity":
        choice = AIToolID.ANTIGRAVITY_CLI.value
    if choice != "all" and choice not in tools:
        console.error(f"Unknown skill host {tool!r}. Choose from: {', '.join(tools)}, all.")
        raise typer.Exit(1)

    report = inspect_setup(
        project, product="suite" if suite else "crossby", accounts=accounts, versions=check
    )
    if suite:
        report["plan"] = plan_suite(project, choice, register_wade, report)
    typer.echo(json.dumps(report) if as_json else format_setup(report))
    if suite and not as_json:
        confirm_suite(report["plan"], check=check, yes=yes)
    if check:
        return
    directories = tools.values() if choice == "all" else [tools[choice]]
    try:
        targets = dict.fromkeys((project / directory).resolve() for directory in directories)
        for target in targets:
            for name in BUNDLED_SKILLS:
                skill_dir = target / name
                if not target.is_relative_to(project) or skill_dir.is_symlink():
                    console.error(f"Cannot install a skill through {skill_dir}.")
                    raise typer.Exit(1)
                if force and any(entry.is_symlink() for entry in skill_dir.rglob("*")):
                    console.error(f"Cannot update a skill containing symlinks: {skill_dir}.")
                    raise typer.Exit(1)
        for target in targets:
            record = not target.exists() or has_pristine_setup_skills(target)
            for name in BUNDLED_SKILLS:
                result = install_bundle(target, name=name, force=force)
                relative = result.target_dir.relative_to(project)
                if result.action == "preserved":
                    console.info(f"Preserved {relative}. Use --force to replace bundled files.")
                else:
                    console.info(f"Skill {result.action}: {relative}")
            if record:
                record_setup_skills(target, BUNDLED_SKILLS, project_root=project)
    except (OSError, RuntimeError, ValueError) as exc:
        console.error(f"Could not install skills: {exc}")
        raise typer.Exit(1) from exc
    if suite:
        run_companions(report["plan"])
