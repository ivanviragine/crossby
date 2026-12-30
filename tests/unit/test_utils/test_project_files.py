"""``project_files``: the file list a caller can give a tool that cannot search."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from crossby.utils.project_files import project_files


def _write(root: Path, *names: str) -> None:
    for name in names:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(name, encoding="utf-8")


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


@pytest.fixture(autouse=True)
def _git_stays_in_the_temporary_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Git looks for a repository above ``tmp_path`` too; wherever it is, it must not find one."""
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "-q")
    _write(tmp_path, "z.py", "src/b.py", "src/deep/c.py", "ignored.txt", "new.txt", "gone.py")
    (tmp_path / ".gitignore").write_text("ignored.txt\n", encoding="utf-8")
    # Everything but new.txt is tracked; new.txt stays untracked and not ignored.
    _git(tmp_path, "add", "z.py", "src", "gone.py", ".gitignore")
    return tmp_path


def test_a_git_checkout_lists_tracked_and_untracked_files_but_not_ignored_ones(repo: Path) -> None:
    files, total = project_files(repo)
    assert files == [".gitignore", "gone.py", "new.txt", "z.py", "src/b.py", "src/deep/c.py"]
    assert total == 6
    assert "ignored.txt" not in files


def test_a_tracked_file_deleted_from_disk_is_not_listed(repo: Path) -> None:
    (repo / "gone.py").unlink()
    files, total = project_files(repo)
    assert "gone.py" not in files
    assert total == 5


def test_a_tracked_file_replaced_by_a_directory_lists_the_files_inside_not_the_directory(
    repo: Path,
) -> None:
    _write(repo, "config")
    _git(repo, "add", "config")
    (repo / "config").unlink()
    _write(repo, "config/settings.toml")
    files, total = project_files(repo)
    assert files == [
        ".gitignore",
        "gone.py",
        "new.txt",
        "z.py",
        "config/settings.toml",
        "src/b.py",
        "src/deep/c.py",
    ]
    assert total == 7
    # The directory does not take a slot of a limited list.
    assert project_files(repo, limit=4)[0] == [".gitignore", "gone.py", "new.txt", "z.py"]


@pytest.mark.skipif(sys.platform == "win32", reason="needs symlinks")
def test_a_tracked_symlink_is_listed(repo: Path) -> None:
    (repo / "link.py").symlink_to("z.py")
    _git(repo, "add", "link.py")
    assert "link.py" in project_files(repo)[0]


def _write_bytes_named(root: Path, name: bytes) -> str:
    """Create a file whose name is not valid UTF-8; skip where the file system refuses one."""
    try:
        with open(os.fsencode(root) + b"/" + name, "wb") as handle:
            handle.write(b"x")
    except OSError:
        pytest.skip("this file system does not allow a name that is not UTF-8")
    return os.fsdecode(name)


@pytest.mark.skipif(sys.platform == "win32", reason="Unix file names are bytes")
def test_a_git_file_name_that_is_not_utf8_is_listed(repo: Path) -> None:
    name = _write_bytes_named(repo, b"caf\xe9.py")
    files, total = project_files(repo)
    assert name in files
    assert total == 7
    assert (repo / name).exists()


@pytest.mark.skipif(sys.platform == "win32", reason="Unix file names are bytes")
def test_a_walked_file_name_that_is_not_utf8_is_listed(tmp_path: Path) -> None:
    name = _write_bytes_named(tmp_path, b"caf\xe9.py")
    assert project_files(tmp_path) == ([name], 1)


def test_paths_are_shallowest_first_then_alphabetical(repo: Path) -> None:
    files, _ = project_files(repo)
    assert files == sorted(files, key=lambda path: (path.count("/"), path))


def test_a_limit_returns_that_many_paths_and_the_full_total(repo: Path) -> None:
    files, total = project_files(repo, limit=2)
    assert files == [".gitignore", "gone.py"]
    assert total == 6


def test_a_folder_inside_a_checkout_lists_what_git_knows_under_it(repo: Path) -> None:
    # A monorepo package has no .git of its own: Git still decides, and paths stay relative to it.
    _write(repo, "app/.config.json", "app/a.py", "app/secret.txt", "app/sub/b.py")
    (repo / ".gitignore").write_text("ignored.txt\nsecret.txt\n", encoding="utf-8")
    _git(repo, "add", "app/.config.json", "app/a.py", "app/sub")
    files, total = project_files(repo / "app")
    assert files == [".config.json", "a.py", "sub/b.py"]
    assert total == 3
    assert "secret.txt" not in files


def test_a_plain_folder_skips_hidden_and_dependency_folders(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "a.py",
        "src/b.py",
        ".hidden",
        ".git-like/x.py",
        "node_modules/pkg/index.js",
        "src/__pycache__/b.pyc",
        "dist/out.js",
        "target/debug/x",
    )
    assert project_files(tmp_path) == (["a.py", "src/b.py"], 2)


def test_when_git_fails_it_falls_back_to_the_walk(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*_args: object, **_kwargs: object) -> None:
        raise subprocess.TimeoutExpired("git", 20)

    monkeypatch.setattr(subprocess, "run", fail)
    files, _ = project_files(repo)
    # The walk does not read .gitignore, so the ignored file shows, and hidden files do not.
    assert "ignored.txt" in files
    assert ".gitignore" not in files


def test_a_nonzero_git_exit_falls_back_to_the_walk(tmp_path: Path) -> None:
    # A ".git" that is not a repository makes `git ls-files` fail.
    (tmp_path / ".git").mkdir()
    _write(tmp_path, "a.py")
    assert project_files(tmp_path) == (["a.py"], 1)


def test_the_walk_stops_after_fifty_files_per_wanted_path(tmp_path: Path) -> None:
    _write(tmp_path, *(f"f{i:03}.txt" for i in range(60)))
    files, total = project_files(tmp_path, limit=1)
    assert len(files) == 1
    assert total == 51


def test_complete_inventory_includes_late_and_hidden_files(tmp_path: Path) -> None:
    from crossby.api import write_project_inventory

    root = tmp_path / "files"
    root.mkdir()
    (root / ".dot").write_text("hidden")
    for i in range(306):
        (root / f"file-{i}").touch()
    inventory = tmp_path / "inventory"
    assert write_project_inventory(root, inventory) == 307
    paths = inventory.read_text().splitlines()
    assert ".dot" in paths and "file-305" in paths
    assert "excludes" in paths[-1]
