"""Install Crossby's user-facing skills independently of project configuration."""

from pathlib import Path

import typer

from crossby.config.skills import SKILLS_DIR
from crossby.models.ai import AIToolID
from crossby.sync.skill_install import BUNDLED_SKILLS, install_bundle
from crossby.sync.skills_provenance import has_pristine_setup_skills, record_setup_skills
from crossby.ui.console import console


def setup(
    path: Path = typer.Option(Path("."), "--path", help="Project root directory."),
    tool: str = typer.Option(
        "all",
        "--tool",
        "-t",
        help="Install for claude, codex, cursor, copilot, antigravity-cli, or all.",
    ),
    force: bool = typer.Option(False, "--force", help="Replace files from an existing bundle."),
) -> None:
    """Install Crossby's ask, handoff, and sync skills in a project."""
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
