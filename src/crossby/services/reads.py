"""Choose native reads, optional session tools or snapshots for a single ask."""

from __future__ import annotations

import shlex
import shutil
import tempfile
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from crossby.services.inspection import is_checkout, save_git
from pydantic import BaseModel, ConfigDict, Field

from crossby.ai_tools.base import AbstractAITool
from crossby.models.ai import AIToolID, RestrictionChannel, RestrictionState
from crossby.scenes.versioning import detect_tool_version
from crossby.utils.project_files import write_project_inventory
from crossby.utils.versioning import parse_semver

if TYPE_CHECKING:
    from crossby.services.ask import AskRequest


class Inspection(BaseModel):
    """How this session can inspect the project. Temporary paths live for the ask."""

    model_config = ConfigDict(frozen=True)
    root: Path | None
    git: Literal["native", "mcp", "snapshot", "unavailable"] = "unavailable"
    search: Literal["native", "mcp", "inventory", "unavailable"] = "unavailable"
    server: str | None = None
    output_dir: Path | None = None
    mapped_dirs: dict[Path, Path] = Field(default_factory=dict)
    warnings: tuple[str, ...] = ()


def read_strategy(tool: AIToolID) -> Literal["native", "grant", "copy"]:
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
        version = detect_tool_version(tool)
        if version is None or version >= (parse_semver(floor) or ()):
            return "grant"
    return "copy"


def _copy_tree(source: Path, target: Path, warnings: list[str]) -> None:
    """Copy into a disposable session, retaining files that can be read."""

    def skip(folder: str, names: list[str]) -> set[str]:
        # A user can select a parent of the temporary workspace.
        return {name for name in names if name == ".git" or Path(folder) / name == target}

    try:
        shutil.copytree(source, target, symlinks=True, ignore=skip)
    except shutil.Error as error:
        warnings.extend(f"Skipped {path}: {reason}" for path, _, reason in error.args[0])
    except OSError as error:
        warnings.append(f"Could not copy {source}: {error}")


@contextmanager
def prepare_ask(request: AskRequest) -> Iterator[AskRequest]:
    """Keep one mapping alive across optional preflight, sizing and execution."""
    from crossby.services.ask import AskRequestError, ProjectWorkspace, has_search_tool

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
    strategy = read_strategy(tool) if dirs else "native"
    if strategy != "copy" and request.inspection_root is None:
        yield request.model_copy(update={"readable_dirs": tuple(dirs)})
        return
    mapped = {path: path for path in dirs}
    notes: list[str] = []
    server = None
    output_dir = None
    git_mode: Literal["native", "mcp", "snapshot", "unavailable"] = "unavailable"
    search_mode: Literal["native", "mcp", "inventory", "unavailable"] = "unavailable"
    with ExitStack() as stack:
        folder = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="crossby-reads-")))
        if strategy == "copy":
            # Never add files to an already sealed persona or the user's checkout.
            staged = folder / "workspace"
            _copy_tree(workspace.path.resolve(), staged, warnings)
            instructions = (
                workspace.instructions if isinstance(workspace, ProjectWorkspace) else None
            )
            workspace = ProjectWorkspace(path=staged, instructions=instructions)
            for path in dirs:
                target = (
                    Path(stack.enter_context(tempfile.TemporaryDirectory(dir=staged))) / path.name
                )
                _copy_tree(path, target, warnings)
                mapped[path] = target
                notes.append(f"Read-only snapshot of {path} at {target}.")
            dirs = []
        if root is not None:
            checkout = is_checkout(root)
            visible = mapped.get(root, root)
            notes.append(f"Inspect the project at {visible}.")
            if request.inspection_range:
                notes.append(f"Review range: {request.inspection_range}.")
            if checkout and tool is AIToolID.CODEX:
                git_mode = "native"
                notes.append(
                    f"Use git --no-optional-locks -C {shlex.quote(str(visible))} status"
                    ", diff, log and show."
                )
            elif checkout and not isolated:
                git_mode = "snapshot"
            if has_search_tool(tool, search_commands=request.allow_search_commands):
                search_mode = "native"
            elif not isolated:
                search_mode = "inventory"
            if git_mode == "snapshot" or search_mode == "inventory":
                output = folder
                if strategy == "copy":
                    output = Path(
                        stack.enter_context(tempfile.TemporaryDirectory(dir=workspace.path))
                    )
                if output == folder:
                    dirs.append(output)
                if git_mode == "snapshot":
                    path = output / "git-snapshot.txt"
                    try:
                        with path.open("x", encoding="utf-8") as stream:
                            warnings.extend(save_git(root, stream, request.inspection_range))
                        notes.append(f"Saved Git snapshot: {path}.")
                    except OSError as error:
                        git_mode = "unavailable"
                        warnings.append(f"Git snapshot unavailable: {error}")
                if search_mode == "inventory":
                    path = output / "inventory.txt"
                    try:
                        write_project_inventory(root, path)
                        notes.append(
                            f"Read the complete inventory at {path}, then open files directly."
                        )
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
            git=git_mode,
            search=search_mode,
            server=server,
            mapped_dirs=mapped,
            output_dir=output_dir,
            warnings=tuple(warnings),
        )
        yield prepared
