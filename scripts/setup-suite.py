"""Install a private suite environment, then let CROSSBY plan and run setup."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

# The first releases with the common setup contract. Let the resolver select
# compatible versions of all four packages in a single transaction.
PACKAGES = {
    "crossby": ("crossby", "0.99.0"),
    "wade": ("wade-cli", "2.9.0"),
    "comitia": ("comitia", "2.8.0"),
    "magoo": ("magoo-pr", "0.36.0"),
}


def requirements(sources: Path | None) -> list[str]:
    import tomllib

    if sources is None:
        return [f"{package}>={minimum}" for package, minimum in PACKAGES.values()]
    result = []
    for directory, (package, _) in PACKAGES.items():
        root = sources.resolve() / directory
        if not root.exists() and directory != package:
            root = sources.resolve() / package
        manifest = root / "pyproject.toml"
        if (
            not manifest.is_file()
            or tomllib.loads(manifest.read_text("utf-8")).get("project", {}).get("name") != package
        ):
            raise SystemExit(f"Expected a {package} checkout at {root}.")
        result.append(str(root))
    return result


def main() -> int:
    if sys.version_info < (3, 11):  # noqa: UP036 - bootstrap runs before installation
        raise SystemExit(
            "Suite setup requires Python 3.11+. Run with uv run --no-project --python 3.13 "
            "followed by the script path and the same arguments."
        )
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sources", type=Path, help="Parent of four trusted source checkouts")
    parser.add_argument(
        "--env-dir",
        type=Path,
        default=Path.home() / ".crossby" / "suite",
        help="Dedicated virtual environment (default ~/.crossby/suite)",
    )
    parser.add_argument("--path", type=Path, default=Path.cwd(), help="Project root")
    parser.add_argument("--tool", required=True, help="Skill host ID, or all")
    parser.add_argument("--accounts", action="store_true", help="Allow account queries")
    parser.add_argument(
        "--register-wade", action="store_true", help="Request personal registration"
    )
    parser.add_argument("--yes", action="store_true", help="Accept install and skill plan")
    parser.add_argument("--preview", action="store_true", help="Print installation plan only")
    args = parser.parse_args()
    project = args.path.resolve()
    target = Path(os.path.abspath(args.env_dir.expanduser()))
    if not project.is_dir():
        parser.error("Choose an existing project with --path.")
    if target.is_symlink() or target.resolve().is_relative_to(project):
        parser.error("Choose an environment outside the project, without a symlink at --env-dir.")
    marker = target / ".crossby-suite"
    scripts = target / ("Scripts" if os.name == "nt" else "bin")
    python = scripts / ("python.exe" if os.name == "nt" else "python")
    crossby = scripts / ("crossby.exe" if os.name == "nt" else "crossby")
    if target.exists() and not (marker.is_file() and python.is_file()):
        parser.error("Refusing to reuse an unrelated folder. Choose a new --env-dir.")
    packages = requirements(args.sources)
    command = [str(crossby), "setup", "--suite", "--path", str(project), "--tool", args.tool]
    if args.accounts:
        command.append("--accounts")
    if args.register_wade:
        command.append("--register-wade")
    if args.yes:
        command.append("--yes")
    print(f"Install into {target}", *packages, sep="\n  ")
    print("Then run", subprocess.list2cmdline(command), flush=True)
    if args.preview:
        return 0
    uv = shutil.which("uv")
    if not uv:
        parser.error("Install uv and put it on PATH to create the suite environment.")
    if not args.yes and input("Install these packages? [y/N] ").strip().lower() not in {"y", "yes"}:
        return 1
    if not target.exists():
        subprocess.run(
            [uv, "venv", "--no-project", "--python", sys.executable, str(target)], check=True
        )
        marker.touch(exist_ok=False)
    refresh = []
    if args.sources:
        # Source edits can change a wheel without changing the package version.
        for package, _ in PACKAGES.values():
            refresh.extend(["--reinstall-package", package])
    subprocess.run(
        [uv, "pip", "install", "--python", str(python), *refresh, *packages],
        check=True,
    )
    print(f"Use the commands in {scripts}. Add this directory to your host's PATH.", flush=True)
    return subprocess.run(
        command, env={**os.environ, "PATH": str(scripts) + os.pathsep + os.environ.get("PATH", "")}
    ).returncode


if __name__ == "__main__":
    try:
        sys.exit(main())
    except subprocess.CalledProcessError as error:
        sys.exit(error.returncode)
    except (OSError, ValueError, EOFError) as error:
        sys.exit(f"Suite installation stopped. {error}")
