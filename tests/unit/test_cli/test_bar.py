"""Tests for ``crossby bar install``."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from crossby.cli import bar
from crossby.cli.main import app


def test_bar_install_rejects_non_macos(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bar.sys, "platform", "linux")
    result = CliRunner().invoke(app, ["bar", "install"])

    assert result.exit_code == 1
    assert "only available on macOS" in result.output


def test_bar_install_rejects_older_macos(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bar.sys, "platform", "darwin")
    monkeypatch.setattr(bar, "_macos_version", lambda: "13.6.1")
    result = CliRunner().invoke(app, ["bar", "install"])

    assert result.exit_code == 1
    assert "macOS 14 or newer" in result.output


def test_bar_install_requires_swift(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bar.sys, "platform", "darwin")
    monkeypatch.setattr(bar, "_macos_version", lambda: "26.5")
    monkeypatch.setattr(
        bar.shutil, "which", lambda name: None if name == "swift" else f"/bin/{name}"
    )
    result = CliRunner().invoke(app, ["bar", "install"])

    assert result.exit_code == 1
    assert "xcode-select --install" in result.output


@pytest.mark.parametrize("bad_ref", ["--upload-pack=evil", "../main", "a b", ""])
def test_bar_install_rejects_unsafe_ref(bad_ref: str) -> None:
    result = CliRunner().invoke(app, ["bar", "install", "--ref", bad_ref])

    assert result.exit_code == 2
    assert "Invalid git ref" in result.output


def test_bar_install_builds_from_local_source_and_replaces_app(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "source"
    source.mkdir()
    (source / "build-app.sh").write_text("#!/usr/bin/env bash\n")
    dest = tmp_path / "Applications"
    dest.mkdir()
    existing = dest / bar.APP_NAME / "Contents"
    existing.mkdir(parents=True)
    (existing / "marker.txt").write_text("old")

    calls: list[list[str]] = []

    def fake_run(
        cmd: list[str], *, cwd: Path | None = None, **kwargs: Any
    ) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        if cmd[0] == "bash":
            assert cwd is not None
            built = cwd / "dist" / bar.APP_NAME / "Contents"
            built.mkdir(parents=True)
            (built / "marker.txt").write_text("new")
        if cmd[0] == "pkill":
            return subprocess.CompletedProcess(cmd, 1)
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(bar.sys, "platform", "darwin")
    monkeypatch.setattr(bar, "_macos_version", lambda: "26.5")
    monkeypatch.setattr(bar.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(bar.subprocess, "run", fake_run)

    result = CliRunner().invoke(
        app, ["bar", "install", "--source", str(source), "--dest", str(dest), "--no-open"]
    )

    assert result.exit_code == 0, result.output
    assert (dest / bar.APP_NAME / "Contents" / "marker.txt").read_text() == "new"
    assert not any(cmd[0] == "open" for cmd in calls)


def test_bar_install_fetches_sparse_repo_and_launches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dest = tmp_path / "Applications"
    calls: list[list[str]] = []

    def fake_run(
        cmd: list[str], *, cwd: Path | None = None, **kwargs: Any
    ) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        if cmd[:2] == ["git", "clone"]:
            repo = Path(cmd[-1])
            (repo / bar.BAR_SUBDIR).mkdir(parents=True)
            (repo / bar.BAR_SUBDIR / "build-app.sh").write_text("#!/usr/bin/env bash\n")
        elif cmd[0] == "bash":
            assert cwd is not None
            (cwd / "dist" / bar.APP_NAME / "Contents").mkdir(parents=True)
        elif cmd[0] == "pkill":
            return subprocess.CompletedProcess(cmd, 1)
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(bar.sys, "platform", "darwin")
    monkeypatch.setattr(bar, "_macos_version", lambda: "15.2")
    monkeypatch.setattr(bar.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(bar.subprocess, "run", fake_run)

    result = CliRunner().invoke(app, ["bar", "install", "--ref", "v0.91.0", "--dest", str(dest)])

    assert result.exit_code == 0, result.output
    clone_cmd = calls[0]
    assert clone_cmd[:9] == [
        "git",
        "clone",
        "--depth",
        "1",
        "--filter=blob:none",
        "--sparse",
        "--branch",
        "v0.91.0",
        "--",
    ]
    assert calls[1][-2:] == ["set", bar.BAR_SUBDIR]
    assert calls[-1] == ["open", "-a", str(dest / bar.APP_NAME)]


def test_bar_install_preserves_existing_app_when_build_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "source"
    source.mkdir()
    (source / "build-app.sh").write_text("#!/usr/bin/env bash\n")
    dest = tmp_path / "Applications"
    existing = dest / bar.APP_NAME / "Contents"
    existing.mkdir(parents=True)
    (existing / "marker.txt").write_text("keep")

    def fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if cmd[0] == "bash":
            raise subprocess.CalledProcessError(2, cmd)
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(bar.sys, "platform", "darwin")
    monkeypatch.setattr(bar, "_macos_version", lambda: "26.5")
    monkeypatch.setattr(bar.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(bar.subprocess, "run", fake_run)

    result = CliRunner().invoke(
        app, ["bar", "install", "--source", str(source), "--dest", str(dest)]
    )

    assert result.exit_code == 1
    assert (existing / "marker.txt").read_text() == "keep"
