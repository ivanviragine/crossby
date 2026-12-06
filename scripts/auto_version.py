#!/usr/bin/env python3
"""crossby version bump — deterministic semver version management.

Usage: python scripts/auto_version.py <patch|minor|major> [--dry-run] [--push]

Updates __version__ in src/crossby/__init__.py and version in pyproject.toml
to the next semver value. Optionally commits and tags the release.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
INIT_FILE = ROOT_DIR / "src" / "crossby" / "__init__.py"
PYPROJECT_FILE = ROOT_DIR / "pyproject.toml"
LOCK_FILE = ROOT_DIR / "uv.lock"


def read_version() -> str:
    """Read the current version from __init__.py."""
    content = INIT_FILE.read_text()
    match = re.search(r'__version__\s*=\s*"(\d+\.\d+\.\d+)"', content)
    if not match:
        print(f"Could not read __version__ from {INIT_FILE}", file=sys.stderr)
        sys.exit(1)
    return match.group(1)


def bump_version(current: str, bump_type: str) -> str:
    """Compute the next version based on bump type."""
    major, minor, patch = (int(x) for x in current.split("."))
    if bump_type == "major":
        major += 1
        minor = 0
        patch = 0
    elif bump_type == "minor":
        minor += 1
        patch = 0
    elif bump_type == "patch":
        patch += 1
    return f"{major}.{minor}.{patch}"


def update_init_file(current: str, new: str) -> None:
    """Update __version__ in __init__.py."""
    content = INIT_FILE.read_text()
    updated = content.replace(f'__version__ = "{current}"', f'__version__ = "{new}"')
    INIT_FILE.write_text(updated)


def update_pyproject(current: str, new: str) -> None:
    """Update version in pyproject.toml."""
    content = PYPROJECT_FILE.read_text()
    updated = content.replace(f'version = "{current}"', f'version = "{new}"', 1)
    PYPROJECT_FILE.write_text(updated)


def update_lockfile() -> bool:
    """Re-lock so ``uv.lock`` records the new project version.

    The bump used to touch only ``pyproject.toml`` and ``__init__.py``, so
    every release left the lockfile asserting the *previous* version and the
    next contributor to run ``uv sync`` picked up an unrelated diff.

    A failure here is reported but not fatal — a stale lockfile shouldn't
    abort a release.
    """
    if not LOCK_FILE.exists():
        return False
    before = LOCK_FILE.read_bytes()
    try:
        result = subprocess.run(
            ["uv", "lock"], cwd=ROOT_DIR, capture_output=True, text=True, check=False
        )
    except OSError as exc:
        print(f"warning: could not run `uv lock` ({exc}); {LOCK_FILE.name} left unchanged")
        return False
    if result.returncode != 0:
        print(f"warning: `uv lock` failed; {LOCK_FILE.name} left unchanged:")
        print(result.stderr.strip())
        return False
    return LOCK_FILE.read_bytes() != before


def is_git_repo() -> bool:
    """Check if we're inside a git repo."""
    result = subprocess.run(
        ["git", "rev-parse", "--is-inside-work-tree"],
        capture_output=True,
        text=True,
    )
    return result.returncode == 0


def main() -> None:
    if (ROOT_DIR / "release-please-config.json").exists():
        raise SystemExit(
            "Releases are prepared in reviewed PRs. Use the Prepare Release workflow; "
            "see docs/releases.md. This legacy script no longer edits versions or tags."
        )
    args = sys.argv[1:]
    dry_run = "--dry-run" in args
    push = "--push" in args
    args = [a for a in args if a not in ("--dry-run", "--push")]

    if not args or args[0] not in ("patch", "minor", "major"):
        print("Usage: python scripts/auto_version.py <patch|minor|major> [--dry-run] [--push]")
        print()
        print("Bump types (semver):")
        print("  patch  — bug fixes, docs, minor tweaks          (0.1.0 → 0.1.1)")
        print("  minor  — new features, non-breaking changes     (0.1.0 → 0.2.0)")
        print("  major  — breaking changes, major rework         (0.1.0 → 1.0.0)")
        print()
        print("Options:")
        print("  --dry-run  Preview the version bump without making any changes")
        print("  --push     Push commit and tag to origin after bumping")
        sys.exit(1)

    bump_type = args[0]
    current = read_version()
    new = bump_version(current, bump_type)

    print(f"Version: {current} → {new} ({bump_type})")

    if dry_run:
        print("(dry run — no changes made)")
        return

    update_init_file(current, new)
    print(f"Updated __version__ in {INIT_FILE.relative_to(ROOT_DIR)}")

    update_pyproject(current, new)
    print(f"Updated version in {PYPROJECT_FILE.relative_to(ROOT_DIR)}")

    staged = [str(INIT_FILE), str(PYPROJECT_FILE)]
    if update_lockfile():
        staged.append(str(LOCK_FILE))
        print(f"Updated {LOCK_FILE.relative_to(ROOT_DIR)}")

    if is_git_repo():
        subprocess.run(
            ["git", "add", *staged],
            cwd=ROOT_DIR,
            check=True,
        )
        subprocess.run(
            ["git", "commit", "-m", f"chore: bump version to v{new}"],
            cwd=ROOT_DIR,
            check=True,
        )
        subprocess.run(
            ["git", "tag", "-a", f"v{new}", "-m", f"Release v{new}"],
            cwd=ROOT_DIR,
            check=True,
        )
        print(f"Committed and tagged v{new}")

        if push:
            subprocess.run(
                ["git", "push", "--atomic", "origin", "HEAD", f"refs/tags/v{new}"],
                cwd=ROOT_DIR,
                check=True,
            )
            print(f"Pushed v{new}")
        else:
            print()
            print("To publish:")
            print(f"  git push --atomic origin HEAD refs/tags/v{new}")
    else:
        print("Not in a git repo — skipped commit/tag")


if __name__ == "__main__":
    main()
