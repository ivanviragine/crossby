"""Skills sync writers — distribute skills from a canonical source to each tool's directory.

An empty target, a sync-managed directory, or an untouched directory created by
``crossby setup`` can be synced without ``--force``.

Strategies:
- ``symlink`` (default): the source skills tree is symlinked into the tool's path so
  edits propagate everywhere. Requires every tool to accept the same SKILL.md shape.
- ``copy``: physical copy of the tree. No content rewriting.
- ``translate``: per-skill copy that runs each ``SKILL.md`` through
  :func:`crossby.sync.agent_models.translate_skill_for_target`, appending a
  ``crossby:manual-fix`` block when the source declares fields the target tool
  doesn't natively honour (e.g. Claude ``allowed-tools`` for a Codex target).
  Support directories (``scripts/``, ``references/``, ``assets/``) are copied
  verbatim.
"""

from __future__ import annotations

import hashlib
import os
import shutil
from pathlib import Path
from typing import Literal

import structlog

from crossby.config.linker import create_symlink
from crossby.config.skills import SKILLS_DIR
from crossby.models.ai import AIToolID
from crossby.sync.agent_models import (
    parse_markdown_skill,
    render_markdown_skill,
    translate_skill_for_target,
)
from crossby.sync.base import AbstractSyncWriter, SyncConcern, SyncData, SyncResult
from crossby.sync.file_utils import (
    MANAGED_MARKER_NAME,
    backup_path,
    clear_conflicting_type,
    has_managed_marker,
    is_same_path,
    mirror_tree,
    write_if_different,
    write_managed_marker,
)
from crossby.sync.gitignore_utils import update_managed_block
from crossby.sync.safe_write import ProjectScope, safe_copy, safe_rmtree, safe_write_text
from crossby.sync.skills_provenance import (
    PROVENANCE_NAME,
    SETUP_MARKER_NAME,
    has_pristine_setup_skills,
    read_provenance,
    skill_fingerprint,
    write_provenance,
)

logger = structlog.get_logger()

_GITIGNORE_BLOCK_ID = "skills sync"


def update_skills_gitignore(
    data: SyncData,
    project_root: Path,
    *,
    dry_run: bool = False,
    installed_tools: list[AIToolID] | None = None,
) -> SyncResult | None:
    """Write/update the crossby-managed block in .gitignore.

    Returns a SyncResult if a change was made (or would be in dry-run), else None.
    The source directory itself is never gitignored.
    """
    if data.skills_source is None or not data.skills_gitignore:
        return None

    if installed_tools is not None:
        entries = [SKILLS_DIR[t] for t in installed_tools if t in SKILLS_DIR]
    else:
        entries = list(SKILLS_DIR.values())

    # Never gitignore the canonical source directory itself.
    source_dir = Path(data.skills_source)
    try:
        source_entry = source_dir.relative_to(project_root).as_posix()
    except ValueError:
        source_entry = source_dir.as_posix()
    entries = [entry for entry in entries if Path(entry).as_posix() != source_entry]

    if not entries:
        return None

    gitignore_path = project_root / ".gitignore"
    action: Literal["created", "updated"] = "updated" if gitignore_path.is_file() else "created"

    changed = update_managed_block(project_root, _GITIGNORE_BLOCK_ID, entries, dry_run=dry_run)
    if not changed:
        return None

    return SyncResult(
        tool_id=None,
        concern=SyncConcern.SKILLS,
        action=action,
        file_path=gitignore_path,
        message="gitignore",
    )


def _is_managed_skills_dir(directory: Path) -> bool:
    """Return True if the directory is empty, sync-owned, or untouched since setup.

    The shape check (every child is a ``<name>/SKILL.md``-bearing subdir) is
    indistinguishable from a hand-curated native skills tree, so it can no
    longer stand alone — without the explicit ``.crossby-managed`` marker,
    a user's natively-organized skills directory would be wiped on copy
    strategy. Setup records the original fingerprints instead of taking
    permanent ownership of the directory.
    """
    contents = [c for c in directory.iterdir() if c.name != MANAGED_MARKER_NAME]
    if not contents:
        return True
    return has_managed_marker(directory) or has_pristine_setup_skills(directory)


class _BaseSkillsWriter(AbstractSyncWriter):
    """Common sync logic for all skills writers (directory-level symlinks).

    Each concrete writer sets ``_target_rel`` to the tool-specific skills path from SKILLS_DIR.
    All five tools use directory-level symlinks — there is no per-file variant (unlike agents).
    """

    concern = SyncConcern.SKILLS
    _owns_whole_file = True  # whole-file overwrite → grouped by target path
    _target_rel: str

    def sync(
        self,
        data: SyncData,
        project_root: Path,
        *,
        dry_run: bool = False,
        force: bool = False,
    ) -> SyncResult:
        if data.skills_source is None:
            return SyncResult(
                tool_id=self.tool_id,
                concern=self.concern,
                action="skipped",
                message="no skills source detected",
            )

        source_dir = project_root / data.skills_source
        if not source_dir.exists():
            return SyncResult(
                tool_id=self.tool_id,
                concern=self.concern,
                action="error",
                message=f"source directory not found: {data.skills_source}",
            )
        if not source_dir.is_dir():
            return SyncResult(
                tool_id=self.tool_id,
                concern=self.concern,
                action="error",
                message=f"source path is not a directory: {data.skills_source}",
            )

        target_dir = project_root / self._target_rel

        # Circular source/target guard — skip when source and target are literally the same
        # real directory (e.g. syncing claude → claude). See :func:`is_same_path` for why an
        # existing symlinked target isn't a collision.
        if is_same_path(source_dir, target_dir):
            return SyncResult(
                tool_id=self.tool_id,
                concern=self.concern,
                action="skipped",
                message="source and target resolve to the same path; nothing to do",
            )

        # Refuse a symlinked *ancestor* (any parent between the project root and
        # the target) for every strategy — the final target component is guarded
        # separately below.
        ancestor_err = self.contained_or_error(project_root, target_dir)
        if ancestor_err is not None:
            return ancestor_err

        if (
            data.skills_strategy == "translate"
            and force
            and (target_dir.is_dir() or target_dir.is_symlink())
        ):
            # Validate/render the selected inventory before backing up or unlinking.
            # A forced preview sees the same prospective empty target as execution.
            preview = self._sync_translate(
                source_dir,
                target_dir,
                project_root=project_root,
                dry_run=True,
                source_tools=data.skills_source_tools,
                replacing_target=True,
            )
            if preview.action == "error" or dry_run:
                return preview

        # For copy/translate strategies, guard against following a symlinked target
        # directory — writes would land in the symlink's destination, potentially
        # outside the project.
        target_removed = False
        if data.skills_strategy in {"copy", "translate"} and target_dir.is_symlink():
            if not force:
                return SyncResult(
                    tool_id=self.tool_id,
                    concern=self.concern,
                    action="error",
                    message=(
                        f"{self._target_rel} is a symlinked directory. "
                        "Refusing to write skills into a symlink target. "
                        "Remove the symlink or re-run with --force to replace it."
                    ),
                )
            if not dry_run:
                target_dir.unlink()
                target_removed = True
                logger.info("skills.symlink_replaced", target=str(target_dir))

        # Existing real directory — may need to error, proceed, or back up.
        dir_was_cleared = False
        if target_dir.is_dir() and not target_dir.is_symlink():
            if not force:
                if not _is_managed_skills_dir(target_dir):
                    return SyncResult(
                        tool_id=self.tool_id,
                        concern=self.concern,
                        action="error",
                        message=(
                            f"{self._target_rel} exists as a directory. "
                            f"Migrate its contents to {data.skills_source} first, "
                            "or use --force to back it up and replace it."
                        ),
                    )
                # Managed fallback directory: re-sync via the configured strategy
                # so subsequent runs preserve translate/copy semantics.
                if data.skills_strategy == "translate":
                    return self._sync_translate(
                        source_dir,
                        target_dir,
                        project_root=project_root,
                        dry_run=dry_run,
                        source_tools=data.skills_source_tools,
                    )
                return self._sync_copy(
                    source_dir, target_dir, project_root=project_root, dry_run=dry_run
                )
            dir_was_cleared = True
            if not dry_run:
                bak = backup_path(target_dir)
                scope = ProjectScope(project_root)
                safe_copy(scope, bak, target_dir)
                safe_rmtree(scope, target_dir)
                target_removed = True
                logger.info("skills.dir_backed_up", original=str(target_dir), backup=str(bak))

        if data.skills_strategy == "translate":
            result = self._sync_translate(
                source_dir,
                target_dir,
                project_root=project_root,
                dry_run=dry_run,
                source_tools=data.skills_source_tools,
            )
            if target_removed and result.action == "skipped":
                result.action = "updated"
                result.message = "target removed; no skills to translate"
                result.revoked = 1
            return result

        if data.skills_strategy == "copy":
            return self._sync_copy(
                source_dir, target_dir, project_root=project_root, dry_run=dry_run
            )

        return self._sync_symlink(
            source_dir,
            target_dir,
            project_root=project_root,
            dry_run=dry_run,
            force=force,
            dir_was_cleared=dir_was_cleared,
        )

    def _sync_symlink(
        self,
        source_dir: Path,
        target_dir: Path,
        *,
        project_root: Path,
        dry_run: bool,
        force: bool,
        dir_was_cleared: bool = False,
    ) -> SyncResult:
        if dir_was_cleared and dry_run:
            return SyncResult(
                tool_id=self.tool_id,
                concern=self.concern,
                action="created",
                file_path=target_dir,
                message="(dry-run: would replace existing directory)",
            )
        try:
            created = create_symlink(source_dir, target_dir, force=force, dry_run=dry_run)
        except OSError as exc:
            logger.warning("skills.symlink_failed", tool=str(self.tool_id), error=str(exc))
            # Mark the copy-fallback output so the next sync recognizes its own
            # work and doesn't refuse the dir as "not crossby-managed".
            try:
                if dry_run:
                    # Compare-only via the SAME _copy_skills_dir logic (no writes),
                    # so the reported action matches what the real copy fallback
                    # would do — no drift on modes or dest symlinks.
                    target_existed = target_dir.is_dir()
                    # OR the marker would-change in: an existing dir whose content
                    # matches but is missing the ``.crossby-managed`` marker is a
                    # real change (the marker would be written), not a skip.
                    would_change = _copy_skills_dir(
                        source_dir, target_dir, project_root=project_root, dry_run=True
                    ) or write_managed_marker(target_dir, project_root=project_root, dry_run=True)
                    if target_existed and not would_change:
                        return SyncResult(
                            tool_id=self.tool_id,
                            concern=self.concern,
                            action="skipped",
                            file_path=target_dir,
                            message="copy (symlink failed, dry-run)",
                        )
                    return SyncResult(
                        tool_id=self.tool_id,
                        concern=self.concern,
                        action="updated" if target_existed else "created",
                        file_path=target_dir,
                        message="copy (symlink failed, dry-run)",
                    )
                target_existed = target_dir.is_dir()
                wrote = _copy_skills_dir(source_dir, target_dir, project_root=project_root)
                # Writing the marker into a managed dir that lacked one is itself a
                # change — fold it into ``wrote`` so the skip check below matches
                # the dry-run's would-change.
                marker_wrote = write_managed_marker(target_dir, project_root=project_root)
                if not wrote and not marker_wrote and target_existed:
                    # A repeated copy-fallback run that changed nothing is an
                    # honest skip, not a phantom "created".
                    return SyncResult(
                        tool_id=self.tool_id,
                        concern=self.concern,
                        action="skipped",
                        file_path=target_dir,
                        message="copy (symlink failed)",
                    )
                return SyncResult(
                    tool_id=self.tool_id,
                    concern=self.concern,
                    action="updated" if target_existed else "created",
                    file_path=target_dir,
                    message="copy (symlink failed)",
                )
            except Exception as copy_exc:
                return SyncResult(
                    tool_id=self.tool_id,
                    concern=self.concern,
                    action="error",
                    message=str(copy_exc),
                )

        if not created:
            if target_dir.is_symlink() and target_dir.resolve() != source_dir.resolve():
                return SyncResult(
                    tool_id=self.tool_id,
                    concern=self.concern,
                    action="error",
                    file_path=target_dir,
                    message="symlink points to a different location; use --force to replace",
                )
            if target_dir.exists() and not target_dir.is_symlink():
                return SyncResult(
                    tool_id=self.tool_id,
                    concern=self.concern,
                    action="error",
                    file_path=target_dir,
                    message=(
                        f"{self._target_rel} already exists as a regular file or directory; "
                        "use --force to replace with a symlink"
                    ),
                )
            return SyncResult(
                tool_id=self.tool_id,
                concern=self.concern,
                action="skipped",
                file_path=target_dir,
                message="already linked",
            )
        return SyncResult(
            tool_id=self.tool_id,
            concern=self.concern,
            action="created",
            file_path=target_dir,
        )

    def _sync_copy(
        self, source_dir: Path, target_dir: Path, *, project_root: Path, dry_run: bool
    ) -> SyncResult:
        target_existed = target_dir.is_dir()
        action: Literal["created", "updated"] = "updated" if target_existed else "created"
        if dry_run:
            # Compare-only so an unchanged re-sync reports skipped, matching the
            # real run below (not an unconditional created/updated). The marker
            # would-change is OR'd in so an existing dir with matching content but
            # no ``.crossby-managed`` marker is reported as a change, not a skip.
            would_write = _copy_skills_dir(
                source_dir, target_dir, project_root=project_root, dry_run=True
            ) or write_managed_marker(target_dir, project_root=project_root, dry_run=True)
            return SyncResult(
                tool_id=self.tool_id,
                concern=self.concern,
                action="skipped" if not would_write and target_existed else action,
                file_path=target_dir,
                message="copy (dry-run)",
            )
        wrote = _copy_skills_dir(source_dir, target_dir, project_root=project_root)
        marker_wrote = write_managed_marker(target_dir, project_root=project_root)
        if not wrote and not marker_wrote and target_existed:
            return SyncResult(
                tool_id=self.tool_id,
                concern=self.concern,
                action="skipped",
                file_path=target_dir,
                message="already copied",
            )
        return SyncResult(
            tool_id=self.tool_id,
            concern=self.concern,
            action=action,
            file_path=target_dir,
        )

    def _sync_translate(
        self,
        source_dir: Path,
        target_dir: Path,
        *,
        project_root: Path,
        dry_run: bool,
        source_tools: tuple[AIToolID, ...] | None = None,
        replacing_target: bool = False,
    ) -> SyncResult:
        """Per-skill copy with target-aware SKILL.md rewriting.

        For each ``<skill>/`` under ``source_dir``: parse SKILL.md, run it
        through :func:`translate_skill_for_target` for ``self.tool_id``, render
        with any manual-fix block appended, and write to
        ``<target_dir>/<skill>/SKILL.md``. Support directories (``scripts/``,
        ``references/``, ``assets/``) are copied verbatim. Hash-based
        idempotency. Stale skill subdirectories whose source disappeared are
        removed.

        When a selected source tool has a slash-command primitive (Claude /
        Cursor today) and lives in the project and ``self.tool_id`` is
        different, each of that tool's commands is wrapped as a single-file
        skill named ``<source>-command-<slug>`` so the prompt body survives
        the migration. See :mod:`crossby.sync.slash_commands` for the
        per-tool runtime caveats.
        """
        from crossby.sync.slash_commands import iter_command_skills

        command_skills: list[tuple[str, str]] = []
        owners: dict[str, str] = {}
        for _src_path, source_tool, definition in iter_command_skills(
            project_root, source_tools=source_tools
        ):
            if source_tool == self.tool_id:
                # Don't wrap a tool's own commands into skills for itself.
                continue
            rendered = render_markdown_skill(definition)
            if definition.name in owners:
                return SyncResult(
                    tool_id=self.tool_id,
                    concern=self.concern,
                    action="error",
                    message=f"command skill name collision: {definition.name}",
                )
            command_skills.append((definition.name, rendered))
            owners[definition.name] = f"command:{source_tool}"

        skill_dirs = [
            child
            for child in sorted(source_dir.iterdir())
            if child.is_dir() and (child / "SKILL.md").is_file()
        ]
        native_owner = f"skills:{Path(os.path.relpath(source_dir, project_root)).as_posix()}"
        native_rendered: dict[str, str] = {}
        for skill_dir in skill_dirs:
            if skill_dir.name in owners:
                return SyncResult(
                    tool_id=self.tool_id,
                    concern=self.concern,
                    action="error",
                    message=f"native/command skill name collision: {skill_dir.name}",
                )
            owners[skill_dir.name] = native_owner
            definition = parse_markdown_skill(
                (skill_dir / "SKILL.md").read_text(encoding="utf-8"),
                fallback_name=skill_dir.name,
            )
            native_rendered[skill_dir.name] = render_markdown_skill(
                translate_skill_for_target(definition, self.tool_id)
            )

        if replacing_target:
            from crossby.sync.manual_fix import has_manual_fix_block

            rendered_skills = list(native_rendered.values()) + [
                rendered for _, rendered in command_skills
            ]
            manual_fix_count = sum(has_manual_fix_block(text) for text in rendered_skills)
            if not rendered_skills:
                return SyncResult(
                    tool_id=self.tool_id,
                    concern=self.concern,
                    action="updated",
                    file_path=target_dir,
                    message="target removed (dry-run; no skills to translate)",
                    revoked=1,
                )
            return SyncResult(
                tool_id=self.tool_id,
                concern=self.concern,
                action="created",
                file_path=target_dir,
                message=f"translated (dry-run, {manual_fix_count} manual-fix)",
            )

        try:
            provenance = read_provenance(target_dir)
        except (OSError, ValueError) as exc:
            return SyncResult(
                tool_id=self.tool_id,
                concern=self.concern,
                action="error",
                message=str(exc),
            )

        # A sync-managed tree marker cannot prove which source owns a child.
        # A pristine setup inventory proves the existing files are replaceable
        # bundled copies. Other scoped writes require per-skill ownership.
        pristine_setup = has_pristine_setup_skills(target_dir)
        if source_tools is not None and not pristine_setup:
            for name, owner in owners.items():
                child = target_dir / name
                if not child.exists() and not child.is_symlink():
                    continue
                entry = provenance.get(name)
                if (
                    entry is None
                    or entry["source"] != owner
                    or skill_fingerprint(child) != entry["fingerprint"]
                ):
                    return SyncResult(
                        tool_id=self.tool_id,
                        concern=self.concern,
                        action="error",
                        message=f"skill target collision: {name}; preserving existing content",
                    )

        selected_owners = {native_owner} | {f"command:{tool}" for tool in (source_tools or ())}

        def stale_in_scope(child: Path) -> bool:
            if child.name in owners or child.name in {
                MANAGED_MARKER_NAME,
                PROVENANCE_NAME,
                SETUP_MARKER_NAME,
            }:
                return False
            entry = provenance.get(child.name)
            if entry is None:
                # Preserve the legacy whole-tree cleanup for unscoped API flows.
                return source_tools is None
            return (
                source_tools is None or entry["source"] in selected_owners
            ) and skill_fingerprint(child) == entry["fingerprint"]

        target_existed = target_dir.is_dir()
        # Even when there's nothing to translate, an existing target may have
        # stale entries from a previous run; we still want to walk it once.
        nothing_to_write = not skill_dirs and not command_skills
        if nothing_to_write and not target_existed:
            return SyncResult(
                tool_id=self.tool_id,
                concern=self.concern,
                action="skipped",
                file_path=target_dir,
                message="no skills to translate",
            )

        action: Literal["created", "updated"] = "updated" if target_existed else "created"

        if dry_run:
            # Render in memory so manual-fix blocks are visible to plan
            # summarization (without this, --plan undercounts the manual review
            # surface for translate dry-runs).
            from crossby.sync.manual_fix import has_manual_fix_block

            manual_fix_count = 0
            would_change = False
            for skill_dir in skill_dirs:
                rendered = native_rendered[skill_dir.name]
                if has_manual_fix_block(rendered):
                    manual_fix_count += 1
                target_skill = target_dir / skill_dir.name
                # A symlinked skill *dir* is replaced by the real run, so it is a
                # change even if SKILL.md content would match through the link.
                if (
                    target_skill.is_symlink()
                    or _translate_skill_md_would_change(target_skill / "SKILL.md", rendered)
                    or _refresh_skill_support_dirs(
                        skill_dir, target_skill, project_root=project_root, dry_run=True
                    )
                ):
                    would_change = True
            for name, rendered in command_skills:
                if has_manual_fix_block(rendered):
                    manual_fix_count += 1
                target_command_skill = target_dir / name
                # A symlinked command-skill *dir* is unlinked by the real loop
                # below, so it is a change even when the linked SKILL.md would
                # match — mirror the translated-skill guard above.
                if target_command_skill.is_symlink() or _translate_skill_md_would_change(
                    target_command_skill / "SKILL.md", rendered
                ):
                    would_change = True
            if target_dir.is_dir():  # stale skill *dirs* whose source is gone
                for child in target_dir.iterdir():
                    if not stale_in_scope(child):
                        continue
                    # Mirror the real stale-cleanup predicate: a real dir, a live
                    # dir-symlink, or a broken symlink is removed; a real file or
                    # a file-symlink is left. A broken symlink fails is_dir(), so
                    # check is_symlink() first or the dry-run misreports skipped.
                    if child.is_symlink():
                        if not child.is_file():
                            would_change = True
                    elif child.is_dir():
                        would_change = True
            would_change |= any(
                entry["source"] != owner
                and (target_dir / name).exists()
                and skill_fingerprint(target_dir / name) == entry["fingerprint"]
                for name, owner in owners.items()
                if (entry := provenance.get(name)) is not None
            )
            would_change |= write_provenance(
                target_dir, provenance, project_root=project_root, dry_run=True
            )
            # The real run (re)writes the ``.crossby-managed`` marker; an existing
            # managed dir missing one is a change even when every SKILL.md matches.
            would_change |= write_managed_marker(
                target_dir, project_root=project_root, dry_run=True
            )
            message = (
                f"translated (dry-run, {manual_fix_count} manual-fix)"
                if manual_fix_count
                else "translated (dry-run)"
            )
            return SyncResult(
                tool_id=self.tool_id,
                concern=self.concern,
                action="skipped" if not would_change and target_existed else action,
                file_path=target_dir,
                message=message,
            )

        target_dir.mkdir(parents=True, exist_ok=True)
        # Marker (re)write folds into the skip decision below: writing it into a
        # managed dir that lacked one is a real change, so an otherwise-idempotent
        # translate is reported ``updated`` (matching the dry-run's would-change).
        marker_wrote = write_managed_marker(target_dir, project_root=project_root)
        # Stale cleanup — only stale skill *directories* are removed; unrelated
        # top-level files are left alone.
        removed_any = False
        if target_dir.is_dir():
            for child in target_dir.iterdir():
                if not stale_in_scope(child):
                    continue
                if child.is_symlink():
                    # A stale skill-dir symlink — live (points to a dir) or broken
                    # (its source skill was deleted). ``rmtree`` raises on a
                    # symlink and a broken link fails ``is_dir()``, so unlink it
                    # here. A symlink to a real *file* is left alone.
                    if child.is_file():
                        continue
                    child.unlink()
                elif child.is_dir():
                    shutil.rmtree(child)
                else:
                    continue  # a real file — out of scope
                provenance.pop(child.name, None)
                logger.info("skills.stale_removed", path=str(child))
                removed_any = True

        skipped_all = True
        before_writes: dict[str, str | None] = {}
        completed_names: set[str] = set()
        try:
            for skill_dir in skill_dirs:
                target_skill = target_dir / skill_dir.name
                before_writes[target_skill.name] = (
                    skill_fingerprint(target_skill)
                    if target_skill.exists() or target_skill.is_symlink()
                    else None
                )
                # A symlinked target skill dir must be replaced, never written
                # through: ``mkdir(exist_ok=True)`` silently succeeds on a
                # symlink-to-a-directory (``is_dir()`` follows it) without replacing
                # it, so the direct ``SKILL.md`` write below would land at the
                # symlink's destination — outside the project root for
                # ``.agents/skills/demo -> /outside``. Support dirs guard their own
                # symlinks in ``_refresh_skill_support_dirs``; the skill dir itself
                # is guarded here.
                if target_skill.is_symlink():
                    target_skill.unlink()
                    skipped_all = False
                target_skill.mkdir(parents=True, exist_ok=True)

                target_skill_md = target_skill / "SKILL.md"
                # A *leaf* SKILL.md symlink (inside an otherwise real dir) must be
                # replaced, not read/written through — write_text/read_text follow it
                # to the link's destination, which may be outside the project root.
                if target_skill_md.is_symlink():
                    target_skill_md.unlink()
                    skipped_all = False
                rendered = native_rendered[skill_dir.name]

                if target_skill_md.is_file() and (
                    hashlib.sha256(
                        target_skill_md.read_text(encoding="utf-8").encode("utf-8")
                    ).hexdigest()
                    == hashlib.sha256(rendered.encode("utf-8")).hexdigest()
                ):
                    # SKILL.md unchanged — but support dirs may still need a refresh.
                    # A support-dir change means this skill was not a no-op, so a
                    # re-sync that only touched (or should touch) scripts/references/
                    # assets is reported as ``updated`` rather than ``skipped``.
                    if _refresh_skill_support_dirs(
                        skill_dir, target_skill, project_root=project_root
                    ):
                        skipped_all = False
                    completed_names.add(target_skill.name)
                    continue

                skipped_all = False
                safe_write_text(
                    ProjectScope(project_root), target_skill_md, rendered, leaf_policy="replace"
                )
                _refresh_skill_support_dirs(skill_dir, target_skill, project_root=project_root)
                completed_names.add(target_skill.name)

            for name, rendered in command_skills:
                target_skill = target_dir / name
                before_writes[name] = (
                    skill_fingerprint(target_skill)
                    if target_skill.exists() or target_skill.is_symlink()
                    else None
                )
                # Same symlink guard as the translated-skill loop above — a
                # symlinked target skill dir would redirect the SKILL.md write
                # outside the project root.
                if target_skill.is_symlink():
                    target_skill.unlink()
                    skipped_all = False
                target_skill.mkdir(parents=True, exist_ok=True)
                target_skill_md = target_skill / "SKILL.md"
                # Same leaf-symlink guard as the translated-skill loop above.
                if target_skill_md.is_symlink():
                    target_skill_md.unlink()
                    skipped_all = False
                if target_skill_md.is_file() and (
                    hashlib.sha256(
                        target_skill_md.read_text(encoding="utf-8").encode("utf-8")
                    ).hexdigest()
                    == hashlib.sha256(rendered.encode("utf-8")).hexdigest()
                ):
                    completed_names.add(name)
                    continue
                skipped_all = False
                safe_write_text(
                    ProjectScope(project_root), target_skill_md, rendered, leaf_policy="replace"
                )
                completed_names.add(name)

        finally:
            # Record actual mutations, including partial generated writes. An
            # unscoped caller can encounter human content: never adopt that tree
            # just because mkdir succeeded or a later read failed.
            for name, before in before_writes.items():
                entry = provenance.get(name)
                adopt_setup_skill = pristine_setup and entry is None
                if (
                    before is not None
                    and not adopt_setup_skill
                    and (entry is None or entry["fingerprint"] != before)
                ):
                    continue
                child = target_dir / name
                if not child.exists() and not child.is_symlink():
                    provenance.pop(name, None)
                    continue
                after = skill_fingerprint(child)
                if after != before or (
                    name in completed_names
                    and (
                        adopt_setup_skill or (entry is not None and entry["source"] != owners[name])
                    )
                ):
                    provenance[name] = {"source": owners[name], "fingerprint": after}
            provenance_wrote = write_provenance(target_dir, provenance, project_root=project_root)
        if (
            skipped_all
            and target_existed
            and not removed_any
            and not marker_wrote
            and not provenance_wrote
        ):
            return SyncResult(
                tool_id=self.tool_id,
                concern=self.concern,
                action="skipped",
                file_path=target_dir,
                message="already translated",
            )

        return SyncResult(
            tool_id=self.tool_id,
            concern=self.concern,
            action=action,
            file_path=target_dir,
            message="translated",
        )


def _copy_skills_dir(
    source_dir: Path, target_dir: Path, *, project_root: Path, dry_run: bool = False
) -> bool:
    """Copy the skills tree from source to target (one subdir per skill).

    Compare-then-write, not ``rmtree`` + ``copytree``: the previous
    implementation wiped the whole target on every run, so anything a user kept
    alongside the synced skills was destroyed on a re-sync and an interrupted
    copy left the tool with no skills at all.

    Cleanup is targeted the same way :meth:`_BaseSkillsWriter._sync_translate`
    targets it — a skill *directory* whose source disappeared is removed, while
    unrelated top-level files (and the crossby marker) are left alone. Inside a
    skill directory crossby owns everything, so those are mirrored exactly.

    Returns True when any file was written or removed (or, under ``dry_run``,
    *would* be — nothing is touched on disk, so the dry-run copy fallback can
    report an honest ``skipped`` using the SAME logic as the real run, no
    drift). ``dry_run`` defaults False, so existing callers are unaffected.
    """
    if not dry_run:
        target_dir.mkdir(parents=True, exist_ok=True)
    changed = False
    source_names: set[str] = set()

    for child in sorted(source_dir.iterdir()):
        if child.name == SETUP_MARKER_NAME:
            continue
        source_names.add(child.name)
        dest = target_dir / child.name
        if child.is_dir() and not child.is_symlink():
            changed |= clear_conflicting_type(dest, want_dir=True, dry_run=dry_run)
            if mirror_tree(child, dest, project_root=project_root, dry_run=dry_run):
                changed = True
        elif child.is_file():
            changed |= clear_conflicting_type(dest, want_dir=False, dry_run=dry_run)
            if write_if_different(
                dest, child.read_bytes(), project_root=project_root, dry_run=dry_run
            ):
                changed = True

    if target_dir.is_dir():  # may not exist yet under dry-run
        for child in target_dir.iterdir():
            if child.name in source_names or child.name == MANAGED_MARKER_NAME:
                continue
            if child.is_symlink():
                # A stale skill-dir symlink (live directory link) or a broken
                # link — remove it, matching the translate path's cleanup. A live
                # *directory* symlink fails ``not is_symlink()`` and a broken one
                # fails ``is_dir()``, so without this both slip through and the
                # copy returns ``skipped`` while a stale link lingers. ``rmtree``
                # raises on a symlink, so unlink it. A symlink to a real *file* is
                # left alone — only stale skill directories are cleaned.
                if child.is_file():
                    continue
                if not dry_run:
                    child.unlink()
                    logger.info("skills.stale_removed", path=str(child))
                changed = True
            elif child.is_dir():
                if not dry_run:
                    shutil.rmtree(child)
                    logger.info("skills.stale_removed", path=str(child))
                changed = True

    return changed


def _translate_skill_md_would_change(target_md: Path, rendered: str) -> bool:
    """True when a translate write would change *target_md* (a leaf symlink is
    replaced; a missing or byte-different SKILL.md is rewritten; an identical
    regular file is left untouched). Mirrors ``_sync_translate``'s write decision
    so a dry-run reports ``skipped`` honestly."""
    if target_md.is_symlink():
        return True
    try:
        return not target_md.is_file() or target_md.read_text(encoding="utf-8") != rendered
    except OSError:
        return True


_SUPPORT_DIRS = ("scripts", "references", "assets")


def _refresh_skill_support_dirs(
    source_skill: Path, target_skill: Path, *, project_root: Path, dry_run: bool = False
) -> bool:
    """Mirror ``scripts/``, ``references/``, ``assets/`` from source to target.

    Compare-then-write via :func:`mirror_tree` instead of ``rmtree`` +
    ``copytree``: an unchanged support tree is left completely untouched, so a
    translate re-sync no longer rewrites those files on disk every run (and the
    lack of churn is reported honestly by the returned flag). ``mirror_tree``
    also preserves the executable bit, so ``scripts/`` stay runnable. A symlinked
    target support dir is replaced outright, never followed. Missing source
    subdirs are removed from the target so deleted support dirs propagate.

    Returns True when any support file was written, chmod'd, or removed (or,
    under ``dry_run``, *would* be — nothing is touched). ``dry_run`` defaults
    False, so existing callers keep the exact prior behavior.
    """
    changed = False
    for subdir in _SUPPORT_DIRS:
        source_sub = source_skill / subdir
        target_sub = target_skill / subdir
        # Never write through a symlinked target — replace it outright so the
        # mirror lands under the project root, not the symlink's destination.
        if target_sub.is_symlink():
            if not dry_run:
                target_sub.unlink()
            changed = True
        if source_sub.is_dir():
            # A target of the wrong type (a file where a dir belongs) would make
            # mirror_tree's mkdir fail — clear it first.
            if target_sub.exists() and not target_sub.is_dir():
                if not dry_run:
                    target_sub.unlink()
                changed = True
            if mirror_tree(source_sub, target_sub, project_root=project_root, dry_run=dry_run):
                changed = True
        elif target_sub.is_dir():
            if not dry_run:
                shutil.rmtree(target_sub)
            changed = True
        elif target_sub.exists():
            if not dry_run:
                target_sub.unlink()
            changed = True
    return changed


# ---------------------------------------------------------------------------
# Concrete writers — one per tool, _target_rel sourced directly from SKILLS_DIR
# ---------------------------------------------------------------------------


class ClaudeSkillsWriter(_BaseSkillsWriter):
    """Sync skills → .claude/skills/"""

    tool_id = AIToolID.CLAUDE
    _target_rel = SKILLS_DIR[AIToolID.CLAUDE]


class CursorSkillsWriter(_BaseSkillsWriter):
    """Sync skills → .cursor/skills/"""

    tool_id = AIToolID.CURSOR
    _target_rel = SKILLS_DIR[AIToolID.CURSOR]


class GrokSkillsWriter(_BaseSkillsWriter):
    """Sync skills to .grok/skills/."""

    tool_id = AIToolID.GROK
    _target_rel = SKILLS_DIR[AIToolID.GROK]


class CodexSkillsWriter(_BaseSkillsWriter):
    """Sync skills → .agents/skills/.

    Codex and Antigravity CLI intentionally share this directory. They are
    **not** idempotent against each other under ``translate`` — each renders
    target-specific ``SKILL.md`` content — so whichever ran second used to
    churn the tree every sync. ``run_sync`` now groups writers by physical
    target path and lets a single winner write ``.agents/skills/``;
    registration order in ``sync/__init__.py`` (Codex before Antigravity CLI)
    is the documented, stable ownership precedence. ``detect_skills_source()``'s
    scan order (`config/skills.py:_SCAN_ORDER`) separately decides which
    `AIToolID` a shared *source* directory is attributed to.
    """

    tool_id = AIToolID.CODEX
    _target_rel = SKILLS_DIR[AIToolID.CODEX]


class AntigravityCLISkillsWriter(_BaseSkillsWriter):
    """See :class:`CodexSkillsWriter` — shares `.agents/skills/` with Codex.

    ``run_sync`` grouping resolves the shared path; Codex wins when both are
    installed (registration order), and this writer runs standalone when Codex
    is absent (e.g. ``--to antigravity-cli``).
    """

    tool_id = AIToolID.ANTIGRAVITY_CLI
    _target_rel = SKILLS_DIR[AIToolID.ANTIGRAVITY_CLI]


class CopilotSkillsWriter(_BaseSkillsWriter):
    """Sync skills → .github/skills/"""

    tool_id = AIToolID.COPILOT
    _target_rel = SKILLS_DIR[AIToolID.COPILOT]
