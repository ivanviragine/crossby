"""``crossby bar`` — install or update the native macOS menu bar app."""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import typer

from crossby.ui.console import console

REPO_URL = "https://github.com/ivanviragine/crossby.git"
BAR_SUBDIR = "macos/CrossbyUsageBar"
APP_NAME = "Crossby Usage.app"
_SAFE_REF = re.compile(r"^[A-Za-z0-9._/-]{1,120}$")

bar_app = typer.Typer(
    name="bar",
    help="Manage the native macOS menu bar usage app.",
)


@bar_app.command("install")
def install(
    dest: Path = typer.Option(
        Path("/Applications"),
        "--dest",
        file_okay=False,
        resolve_path=True,
        help="Directory to install Crossby Usage.app into.",
    ),
    ref: str = typer.Option(
        "main",
        "--ref",
        help="Git branch or tag to fetch when installing from GitHub.",
    ),
    source: Path | None = typer.Option(
        None,
        "--source",
        exists=True,
        file_okay=False,
        resolve_path=True,
        help="Build from a local macos/CrossbyUsageBar directory instead of cloning.",
    ),
    open_app: bool = typer.Option(
        True,
        "--open/--no-open",
        help="Launch Crossby Usage after installing.",
    ),
) -> None:
    """Build, sign (ad-hoc), and install Crossby Usage.app on macOS."""
    if source is None and not _is_safe_ref(ref):
        raise typer.BadParameter(f"Invalid git ref {ref!r}.", param_hint="--ref")

    if sys.platform != "darwin":
        console.error("Crossby Usage is only available on macOS.")
        raise typer.Exit(1)

    version = _macos_version()
    major = _macos_major(version)
    if major is None or major < 14:
        detected = version or "unknown"
        console.error(f"Crossby Usage requires macOS 14 or newer (detected {detected}).")
        raise typer.Exit(1)

    if shutil.which("swift") is None:
        console.error("Swift Command Line Tools are required to build Crossby Usage.")
        console.hint("Run: xcode-select --install")
        raise typer.Exit(1)

    if source is None and shutil.which("git") is None:
        console.error("git is required to fetch Crossby Usage sources.")
        raise typer.Exit(1)

    if source is not None and not (source / "build-app.sh").is_file():
        console.error(f"Could not find build-app.sh in {source}")
        raise typer.Exit(1)

    with tempfile.TemporaryDirectory(prefix="crossby-bar-") as tmp:
        workdir = Path(tmp)
        try:
            build_dir = _prepare_source(workdir, source=source, ref=ref)
            console.info("Building Crossby Usage.app…")
            subprocess.run(["bash", str(build_dir / "build-app.sh")], cwd=build_dir, check=True)
        except subprocess.CalledProcessError as exc:
            console.error(f"Failed to build Crossby Usage.app (exit {exc.returncode}).")
            raise typer.Exit(1) from exc
        except OSError as exc:
            console.error(f"Failed to prepare build: {exc}")
            raise typer.Exit(1) from exc

        built_app = build_dir / "dist" / APP_NAME
        if not built_app.is_dir():
            console.error(f"Expected built app bundle not found at {built_app}")
            raise typer.Exit(1)

        try:
            target_app = _install_bundle(built_app, dest)
        except OSError as exc:
            console.error(f"Could not install {APP_NAME} to {dest}: {exc}")
            raise typer.Exit(1) from exc

    console.success(f"Installed {target_app}")
    if open_app:
        try:
            subprocess.run(["open", "-a", str(target_app)], check=True)
            console.info("Launched Crossby Usage.")
        except (OSError, subprocess.CalledProcessError) as exc:
            console.error(f"Installed, but failed to launch {target_app}: {exc}")
            raise typer.Exit(1) from exc


def _is_safe_ref(ref: str) -> bool:
    return bool(_SAFE_REF.fullmatch(ref)) and not ref.startswith("-") and ".." not in ref


def _macos_version() -> str:
    try:
        result = subprocess.run(
            ["sw_vers", "-productVersion"],
            capture_output=True,
            text=True,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return ""
    return result.stdout.strip()


def _macos_major(version: str) -> int | None:
    head = version.split(".", 1)[0]
    return int(head) if head.isdigit() else None


def _prepare_source(workdir: Path, *, source: Path | None, ref: str) -> Path:
    if source is not None:
        build_dir = workdir / "src"
        shutil.copytree(source, build_dir, ignore=shutil.ignore_patterns(".build", "dist"))
        return build_dir

    repo_dir = workdir / "repo"
    console.info(f"Fetching {BAR_SUBDIR} ({ref})…")
    subprocess.run(
        [
            "git",
            "clone",
            "--depth",
            "1",
            "--filter=blob:none",
            "--sparse",
            "--branch",
            ref,
            "--",
            REPO_URL,
            str(repo_dir),
        ],
        check=True,
    )
    subprocess.run(
        ["git", "-C", str(repo_dir), "sparse-checkout", "set", BAR_SUBDIR],
        check=True,
    )
    return repo_dir / BAR_SUBDIR


def _install_bundle(built_app: Path, dest: Path) -> Path:
    dest.mkdir(parents=True, exist_ok=True)
    target_app = dest / APP_NAME
    staged_app = dest / f".{APP_NAME}.installing"
    if staged_app.exists():
        shutil.rmtree(staged_app)
    shutil.copytree(built_app, staged_app, symlinks=True)

    # Stop only an instance running from target_app, and only after the new bundle is ready.
    target_bin = str(target_app / "Contents" / "MacOS" / "CrossbyUsageBar")
    stop_result = subprocess.run(
        ["pkill", "-fx", re.escape(target_bin)],
        capture_output=True,
        check=False,
    )
    if stop_result.returncode == 0:
        import time

        time.sleep(0.6)

    if target_app.exists():
        shutil.rmtree(target_app)
    staged_app.rename(target_app)
    return target_app
