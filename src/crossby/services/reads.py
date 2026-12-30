"""Choose native reads, optional session tools or snapshots for a single ask."""

from __future__ import annotations

import shlex
import shutil
import sys
import tempfile
from collections.abc import Iterator, Mapping
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict, Field

from crossby.ai_tools.base import AbstractAITool
from crossby.models.ai import AIToolID, RestrictionChannel, RestrictionState
from crossby.models.config import MCPServerConfig
from crossby.scenes.versioning import detect_tool_version
from crossby.services.inspection import is_checkout, save_git
from crossby.services.workspaces import (
    OwnedWorkspace,
    OwnedWorkspaceSpec,
    WorkspaceError,
    cleanup,
    provision,
    workspace_unchanged,
)
from crossby.utils.git_worktree import ReadBudget
from crossby.utils.project_files import write_project_inventory
from crossby.utils.versioning import parse_semver

if TYPE_CHECKING:
    from crossby.services.ask import AskRequest, Workspace


class Inspection(BaseModel):
    """How this session can inspect the project. Temporary paths live for the ask."""

    model_config = ConfigDict(frozen=True)
    root: Path | None
    working_dir: Path
    git: Literal["native", "mcp", "snapshot", "unavailable"] = "unavailable"
    search: Literal["native", "mcp", "inventory", "unavailable"] = "unavailable"
    server: str | None = None
    output_dir: Path | None = None
    mapped_dirs: dict[Path, Path] = Field(default_factory=dict)
    warnings: tuple[str, ...] = ()


def _version(tool: AIToolID, budget: ReadBudget) -> tuple[int, int, int] | None:
    if budget.deadline is None:
        return detect_tool_version(tool)
    from crossby.ai_tools.headless import HeadlessPreflightError

    budget.remaining()
    try:
        return (
            AbstractAITool.get(tool)
            ._detect_headless_version_bounded(
                deadline=budget.deadline, cancel_event=budget.cancel, allow_below_floor=True
            )
            .normalized
        )
    except HeadlessPreflightError:
        # A missing probe only removes the optional helper. Respect a caller stop.
        budget.remaining()
        return None


def read_strategy(
    tool: AIToolID, *, probe_build: bool = True, budget: ReadBudget = ReadBudget()
) -> Literal["native", "grant", "copy"]:
    adapter = AbstractAITool.get(tool)
    declared = adapter.HEADLESS_READ_ONLY_RESTRICTIONS.get(
        RestrictionChannel.READS_OUTSIDE_WORKSPACE
    )
    if declared and declared[0] is RestrictionState.NOT_ENFORCED:
        return "native"
    if adapter.capabilities().supports_trusted_dirs:
        return "grant"
    floor = adapter.HEADLESS_READ_DIRS_VERIFIED_VERSION
    if floor:
        version = _version(tool, budget) if probe_build else None
        if version is None or version >= (parse_semver(floor) or ()):
            return "grant"
    return "copy"


def inspection_server(root: Path, output: Path | None = None) -> MCPServerConfig:
    # Resolve the same Crossby package even if the client changes directories.
    return MCPServerConfig(
        command=sys.executable,
        env={"PYTHONPATH": str(Path(__file__).resolve().parents[2])},
        args=[
            "-P",
            "-m",
            "crossby.services.inspection",
            str(root.resolve()),
            *([str(output)] if output else []),
        ],
    )


def _supported(tool: AIToolID, budget: ReadBudget = ReadBudget()) -> bool:
    layout = AbstractAITool.get(tool).OWNED_WORKSPACE_LAYOUT
    if layout is None or layout.mcp_verified_version is None or not Path(sys.executable).is_file():
        return False
    version = _version(tool, budget)
    return version is not None and version >= (parse_semver(layout.mcp_verified_version) or ())


def inspection_servers(
    tool: AIToolID,
    root: Path,
    servers: Mapping[str, MCPServerConfig],
) -> dict[str, MCPServerConfig]:
    """Include the helper before provisioning an Antigravity persona, preserving user servers."""
    result = dict(servers)
    if tool is AIToolID.ANTIGRAVITY_CLI and root.is_dir() and _supported(tool):
        result.setdefault("crossby-inspect", inspection_server(root))
    return result


def _copy_tree(
    source: Path, target: Path, warnings: list[str], budget: ReadBudget, *, persona: bool = False
) -> None:
    """Copy into a disposable session, retaining files that can be read."""

    def skip(folder: str, names: list[str]) -> set[str]:
        budget.remaining()
        # A user can select a parent of the temporary workspace.
        return {
            name
            for name in names
            if (name == ".git" and not persona) or Path(folder) / name == target
        }

    def copy_file(src: str, dst: str) -> str:
        budget.remaining()
        return shutil.copy2(src, dst)

    try:
        shutil.copytree(source, target, symlinks=True, ignore=skip, copy_function=copy_file)
    except shutil.Error as error:
        warnings.extend(f"Skipped {path}: {reason}" for path, _, reason in error.args[0])
    except OSError as error:
        warnings.append(f"Could not copy {source}: {error}")


def _agy_workspace(
    request: AskRequest,
    root: Path,
    folder: Path,
    stack: ExitStack,
    warnings: list[str],
    budget: ReadBudget,
) -> Workspace:
    from crossby.services.ask import ProjectWorkspace

    workspace = request.workspace
    if not isinstance(workspace, ProjectWorkspace) or workspace.path.resolve() != root:
        return workspace
    # Antigravity routes by model. Keep the actual project if a new folder would
    # drop local tools, settings, skills or rules.
    if any(
        (workspace.path / name).exists() for name in (".agents", ".agent", ".gemini", "GEMINI.md")
    ):
        return workspace
    if not _supported(request.backend.tool, budget):
        return workspace
    servers = {"crossby-inspect": inspection_server(root)}
    try:
        marker = workspace.path / "AGENTS.md"
        instructions = marker.read_text() if marker.is_file() else ""
        instructions = "\n\n".join(filter(None, (instructions, workspace.instructions)))
        staged = provision(
            OwnedWorkspaceSpec(
                path=folder / "agent",
                tool=request.backend.tool,
                instructions=instructions.strip() or None,
                mcp_servers=servers,
            )
        )
    except (OSError, ValueError, WorkspaceError) as error:
        warnings.append(f"Using the project inventory instead of live search: {error}")
        return workspace
    stack.callback(cleanup, staged)
    return staged


@contextmanager
def prepare_ask(request: AskRequest, *, budget: ReadBudget = ReadBudget()) -> Iterator[AskRequest]:
    """Keep one mapping alive across optional preflight, sizing and execution."""
    from crossby.services.ask import AskRequestError, has_search_tool

    if request._inspection is not None or (
        not request.readable_dirs and request.inspection_root is None
    ):
        yield request
        return
    tool = request.backend.tool
    workspace = request.workspace
    isolated = RestrictionChannel.READS_OUTSIDE_WORKSPACE in request.require_blocked
    root = request.inspection_root
    dirs = list(dict.fromkeys(path.resolve() for path in request.readable_dirs))
    for path in dirs:
        if not path.is_dir():
            raise AskRequestError(f"readable_dirs: {path} is not an existing folder")
    warnings: list[str] = []
    if root is not None:
        root = root.resolve()
        if not root.is_dir():
            warnings.append(f"Inspection folder unavailable: {root}")
            root = None
        elif isolated and not root.is_relative_to(workspace.path.resolve()):
            warnings.append(f"Inspection outside the isolated workspace was skipped: {root}")
            root = None
        elif not root.is_relative_to(workspace.path.resolve()) and root not in dirs:
            dirs.append(root)
    strategy = (
        "native"
        if isolated
        else read_strategy(tool, probe_build=not request.allow_unverified_build, budget=budget)
    )
    if strategy != "copy" and request.inspection_root is None:
        yield request.model_copy(update={"readable_dirs": tuple(dirs)})
        return
    mapped = {} if strategy == "copy" else {path: path for path in dirs}
    notes: list[str] = []
    server = None
    output_dir = None
    git_mode: Literal["native", "mcp", "snapshot", "unavailable"] = "unavailable"
    search_mode: Literal["native", "mcp", "inventory", "unavailable"] = "unavailable"
    with ExitStack() as stack:
        folder = Path(
            stack.enter_context(tempfile.TemporaryDirectory(prefix="crossby-reads-"))
        ).resolve()
        staged = None
        if strategy == "copy":
            # Never add files to an already sealed persona or the user's checkout.
            staged = folder / "workspace"
            _copy_tree(
                workspace.path.resolve(),
                staged,
                warnings,
                budget,
                persona=isinstance(workspace, OwnedWorkspace),
            )
            incomplete = isinstance(workspace, OwnedWorkspace) and not workspace_unchanged(
                workspace.model_copy(update={"path": staged})
            )
            if incomplete:
                warnings.append("The copied persona was incomplete. Using the original workspace.")
            if incomplete or not staged.is_dir():
                # Keep the original workspace available when staging is impossible.
                prepared = request.model_copy(
                    update={"readable_dirs": (), "prompt": "\n\n".join([request.prompt, *warnings])}
                )
                prepared._inspection = Inspection(
                    root=root, working_dir=workspace.path, warnings=tuple(warnings)
                )
                yield prepared
                return
            # copytree preserves an original read-only mode. Make only our
            # disposable root writable for adding the extra readable folders.
            staged.chmod(staged.stat().st_mode | 0o700)
            # Keep the original workspace and its persona metadata intact. Only
            # the session cwd changes. The user can still verify the original.
            if root is not None and root.is_relative_to(workspace.path.resolve()):
                mapped[root] = staged / root.relative_to(workspace.path.resolve())
            containers: dict[Path, Path] = {}
            for path in dirs:
                # Preserve relative links between selected sibling directories.
                if path.parent not in containers:
                    containers[path.parent] = Path(
                        stack.enter_context(tempfile.TemporaryDirectory(dir=staged))
                    )
                target = containers[path.parent] / path.name
                _copy_tree(path, target, warnings, budget)
                if target.is_dir():
                    mapped[path] = target
                    notes.append(f"Read-only snapshot of {path} at {target}.")
            dirs = []
        if root is not None:
            checkout = is_checkout(root, budget)
            helper = (
                staged is None
                and not isolated
                and RestrictionChannel.MCP_TOOLS not in request.require_blocked
            )
            if helper and tool is AIToolID.ANTIGRAVITY_CLI and not request.allow_search_commands:
                workspace = _agy_workspace(request, root, folder, stack, warnings, budget)
                if isinstance(workspace, OwnedWorkspace) and workspace.mcp_servers.get(
                    "crossby-inspect"
                ) == inspection_server(root):
                    server = "crossby-inspect"
            if (
                helper
                and tool is AIToolID.CLAUDE
                and checkout
                and _supported(tool, budget)
                and (
                    not isinstance(workspace, OwnedWorkspace)
                    or "crossby-inspect" not in workspace.mcp_servers
                )
            ):
                server = "crossby-inspect"
                output_dir = folder
                dirs.append(folder)
            visible = mapped.get(root, root)
            accessible = staged is None or root in mapped
            if accessible:
                notes.append(
                    f"Inspect the project at {visible}. Resolve project-relative paths there."
                )
            else:
                warnings.append(f"The project copy is unavailable: {root}")
            if request.inspection_range:
                notes.append(f"Review range: {request.inspection_range}.")
            if server:
                notes.append(f"Use {server} for read-only inspection.")
            if checkout and tool is AIToolID.CODEX:
                git_mode = "native"
                notes.append(
                    f"Use git --no-optional-locks -C {shlex.quote(str(visible))} status"
                    ", diff, log and show."
                )
            elif checkout and server:
                git_mode = "mcp"
            elif checkout and not isolated:
                git_mode = "snapshot"
            if accessible and has_search_tool(tool, search_commands=request.allow_search_commands):
                search_mode = "native"
            elif server:
                search_mode = "mcp"
            elif not isolated and accessible:
                search_mode = "inventory"
            if git_mode == "snapshot" or search_mode == "inventory":
                output = folder
                if staged is not None:
                    output = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=staged)))
                if output == folder:
                    dirs.append(output)
                if git_mode == "snapshot":
                    path = output / "git-snapshot.txt"
                    try:
                        with path.open("x", encoding="utf-8") as stream:
                            warnings.extend(
                                save_git(root, stream, request.inspection_range, budget)
                            )
                        notes.append(f"Saved Git snapshot: {path}.")
                    except OSError as error:
                        git_mode = "unavailable"
                        warnings.append(f"Git snapshot unavailable: {error}")
                if search_mode == "inventory":
                    path = output / "inventory.txt"
                    try:
                        before = len(warnings)
                        write_project_inventory(root, path, warnings=warnings, budget=budget)
                        label = (
                            "complete inventory"
                            if len(warnings) == before
                            else "inventory with exclusions"
                        )
                        notes.append(f"Read the {label} at {path}, then open files directly.")
                    except OSError as error:
                        search_mode = "unavailable"
                        warnings.append(f"Inventory unavailable: {error}")
        prepared = request.model_copy(
            update={
                "workspace": workspace,
                "readable_dirs": tuple(dirs),
                "prompt": "\n\n".join([request.prompt, *notes, *warnings]),
            }
        )
        prepared._inspection = Inspection(
            root=root,
            working_dir=staged or workspace.path,
            git=git_mode,
            search=search_mode,
            server=server,
            mapped_dirs=mapped,
            output_dir=output_dir,
            warnings=tuple(warnings),
        )
        yield prepared
