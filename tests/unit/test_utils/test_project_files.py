"""``project_files``: the file list a caller can give a tool that cannot search."""

from __future__ import annotations

import subprocess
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


def test_paths_are_shallowest_first_then_alphabetical(repo: Path) -> None:
    files, _ = project_files(repo)
    assert files == sorted(files, key=lambda path: (path.count("/"), path))


def test_a_limit_returns_that_many_paths_and_the_full_total(repo: Path) -> None:
    files, total = project_files(repo, limit=2)
    assert files == [".gitignore", "gone.py"]
    assert total == 6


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


def test_a_nonzero_git_exit_falls_back_to_the_walk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A ".git" that is not a repository makes `git ls-files` fail; the ceiling keeps Git
    # from finding a repository further up, wherever the temporary folder is.
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    (tmp_path / ".git").mkdir()
    _write(tmp_path, "a.py")
    assert project_files(tmp_path) == (["a.py"], 1)


def test_the_walk_stops_after_fifty_files_per_wanted_path(tmp_path: Path) -> None:
    _write(tmp_path, *(f"f{i:03}.txt" for i in range(60)))
    files, total = project_files(tmp_path, limit=1)
    assert len(files) == 1
    assert total == 51
