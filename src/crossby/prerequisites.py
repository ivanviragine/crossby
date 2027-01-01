"""Public, read-only setup checks shared by the four CLI and browser front ends.

No consumer imports, configuration writes, model calls or automatic logins. A
positive account signal is evidence of access to usage data only. Feature states
describe prerequisites, not the result of running a workflow.
"""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from crossby.services.tool_inventory import tool_inventory
from crossby.utils.pty_support import pty_supported
from crossby.utils.versioning import parse_semver, probe_binary_version

PRODUCTS = ("crossby", "wade", "comitia", "magoo")
_USAGE = {"usage available", "partial usage"}
_CHAT = ("claude", "codex")


def _platform() -> str:
    system = platform.system()
    if system == "Darwin":
        return "macOS"
    if system == "Linux" and (
        "microsoft" in platform.release().lower() or os.getenv("WSL_DISTRO_NAME")
    ):
        return "Linux (WSL)"
    return system


def _pty_available() -> bool:
    """A POSIX Python may still be unable to allocate terminals in a container."""
    if not pty_supported() or not hasattr(os, "openpty"):
        return False
    try:
        master, slave = os.openpty()
    except OSError:
        return False
    os.close(master)
    os.close(slave)
    return True


def _probe(project: Path, *args: str) -> str | None:
    """Never prompt for input or include diagnostics, remotes or identities in the report."""
    try:
        result = subprocess.run(
            args,
            cwd=project,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=4,
            encoding="utf-8",
            errors="replace",
            env={**os.environ, "GH_PROMPT_DISABLED": "1", "GIT_TERMINAL_PROMPT": "0"},
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout.strip() if result.returncode == 0 else None


def _git(project: Path) -> dict[str, Any]:
    version = probe_binary_version("git", timeout_seconds=2)
    git: dict[str, Any] = {
        "status": version.status.value,
        "version": version.version.text if version.version else None,
        "checkout": False,
        "commit": False,
        "primary": False,
        "origin": False,
        "email": False,
        "root": False,
    }
    if version.status == "not_installed":
        return git
    top = _probe(project, "git", "rev-parse", "--show-toplevel")
    if top:
        folder = _probe(project, "git", "rev-parse", "--absolute-git-dir")
        common = _probe(project, "git", "rev-parse", "--path-format=absolute", "--git-common-dir")
        git.update(
            checkout=True,
            root=Path(top).resolve() == project,
            primary=bool(folder and folder == common),
            commit=bool(_probe(project, "git", "rev-parse", "--verify", "HEAD")),
            origin=bool(_probe(project, "git", "remote", "get-url", "origin")),
            email=bool(_probe(project, "git", "config", "--get", "user.email")),
        )
    return git


def _github(project: Path, accounts: bool) -> str:
    if not shutil.which("gh"):
        return "not_installed"
    if not accounts:
        return "unchecked"
    if _probe(project, "gh", "auth", "status") is not None:
        return "auth status passed"
    return "auth status failed or unavailable"


def _feature(state: str, detail: str) -> dict[str, str]:
    return {"state": state, "detail": detail}


def _ai(report: dict[str, Any], eligible: tuple[str, ...] = ()) -> dict[str, str]:
    """Check all explicitly selected roles, otherwise look for one candidate."""
    rows = report["tools"]
    selected = report["selected"]
    candidates = selected or eligible or tuple(rows)
    usable: list[str] = []
    unknown: list[str] = []
    blocked: list[str] = []
    sign_ins: list[str] = []
    for name in candidates:
        if name not in rows or (eligible and name not in eligible):
            blocked.append(f"{name} unsupported here")
            continue
        row = rows[name]
        if row["status"] in ("not_installed", "outdated"):
            blocked.append(f"install {name} {row['minimum'] or ''}".rstrip())
        elif row["status"] != "found":
            unknown.append(name)
        elif row["account"] == "sign-in required":
            sign_ins.append(f"{name} needs sign-in ({row['install']['login']})")
        elif row["account"] in _USAGE:
            usable.append(name)
        else:
            unknown.append(name)
    if selected and (blocked or sign_ins):
        return _feature("blocked", ", ".join(blocked + sign_ins) + ".")
    if usable and not (selected and unknown):
        return _feature("available", "Usage signal from " + ", ".join(usable) + ".")
    if unknown:
        if not selected and len(unknown) > 1:
            return _feature(
                "unknown", "Verify access for at least one of " + ", ".join(unknown) + "."
            )
        return _feature("unknown", "Verify version and access for " + ", ".join(unknown) + ".")
    if sign_ins:
        return _feature("blocked", " or ".join(sign_ins) + ".")
    if eligible:
        return _feature("blocked", "Requires a signed-in CLI from " + ", ".join(eligible) + ".")
    return _feature("blocked", "Install or update one supported AI CLI and sign in.")


def _require(*checks: dict[str, str], detail: str) -> dict[str, str]:
    failures = [item for item in checks if item["state"] != "available"]
    if failures:
        severity = next(
            s
            for s in ("blocked", "unknown", "limited")
            if any(item["state"] == s for item in failures)
        )
        return _feature(severity, " ".join([item["detail"] for item in failures] + [detail]))
    return _feature("available", detail)


def _features(report: dict[str, Any], product: str) -> dict[str, dict[str, str]]:
    windows = report["platform"] == "Windows"
    git = report["git"]
    ok = _feature("available", "")
    local = _feature("limited", "Native Windows support is partial.") if windows else ok
    skills = ok if report["writable"] else _feature("blocked", "Choose a writable project folder.")
    git_cli = _feature("blocked", "Install Git.") if git["status"] == "not_installed" else ok
    checkout = ok if git["checkout"] else _feature("blocked", "Open a Git checkout.")
    commit = ok if git["commit"] else _feature("blocked", "A commit is required.")
    pty = ok if report["pty"] else _feature("blocked", "Requires a POSIX pseudo-terminal.")
    ai = _ai(report)
    chat = _ai(report, _CHAT)
    github = {
        "not_installed": _feature("blocked", "Install gh and run gh auth login."),
        "unchecked": _feature("unknown", "Run gh auth status for the repository host."),
        "auth status passed": ok,
    }.get(report["github"], _feature("unknown", "Check gh auth status and network access."))

    if product == "crossby":
        detected = any(row["detected"] for row in report["tools"].values())
        if not detected:
            from crossby.ai_tools import AbstractAITool
            from crossby.models.ai import AIToolID

            detected = any(
                shutil.which(AbstractAITool.for_metadata(t).capabilities().binary)
                for t in AIToolID
                if t.value not in report["tools"]
            )
        sync = ok if detected else _feature("blocked", "Install a detectable coding tool.")
        if not detected and any(
            row["status"] == "unverified alias" for row in report["tools"].values()
        ):
            sync = _feature("unknown", "Verify the Cursor or Grok executable first.")
        return {
            "project skills": _require(
                skills, local, detail="File installation needs no AI login."
            ),
            "validation": _feature("available", "sync --validate-target works without an AI CLI."),
            "sync": _require(sync, local, detail="Plan and apply need detection only."),
            "ask": ai,
            "handoff": _require(
                ai, detail="Needs a transcript and an authorized summarizer even with --no-launch."
            ),
            "browser launcher": _require(pty, detail="Loopback server. The launcher can be empty."),
            "browser terminal": _require(
                pty, ai, detail="Use a terminal CLI with the server's PATH."
            ),
            "menu bar": _feature(
                "limited" if report["platform"] == "macOS" else "blocked",
                "Optional macOS 14+ app. Building requires Swift 6.",
            ),
        }

    if product == "wade":
        state = (
            ok
            if report["directory_io"]
            else _feature(
                "blocked", "Registry and jobs require POSIX directory-relative file operations."
            )
        )
        schema = tuple(name for name, row in report["tools"].items() if row["schema"])
        missing = [
            name
            for key, name in (
                ("primary", "primary checkout"),
                ("origin", "origin"),
                ("email", "Git user.email"),
            )
            if not git[key]
        ]
        config = _feature("blocked", "Requires " + ", ".join(missing) + ".") if missing else ok
        return {
            "registration": _require(
                state, checkout, detail="Review personal settings and hook preferences."
            ),
            "personal skills": _require(
                state,
                checkout,
                ok if report["wade_hosts"] else _feature("blocked", "No eligible host found."),
                detail="Uses detected Claude, Codex or Cursor profiles.",
            ),
            "offline dashboard": _require(
                state, detail="Local tracking needs a registered checkout, no AI or gh."
            ),
            "interactive ask": _require(
                state,
                ai,
                detail="One terminal agent. Offline summaries can use the existing conversation.",
            ),
            "browser jobs": _require(state, pty, ai, detail="Launches require online mode."),
            "ask drawer": _require(state, pty, chat, detail="Online Claude or Codex."),
            "structured assessment": _ai(report, schema),
            "delivery": _require(
                state,
                commit,
                config,
                github,
                _ai(report, schema),
                detail="Check tracker, all participants, project tests and GitHub"
                " read access. Publishing needs write access.",
            ),
        }

    if product == "comitia":
        return {
            "discuss skill": _require(skills, detail="Optional host files. No AI login needed."),
            "human runs": _feature(
                "available", "Custom human-only recipes and history need no AI CLI."
            ),
            "browser": _require(
                local,
                detail="HTTP, no PTY. Chat requires an agent. Windows has CLI smoke coverage only."
                if windows
                else "HTTP, no PTY. Chat requires an agent.",
            ),
            "AI recipes": _require(
                ai, detail="Every AI role needs access. Check comitia recipe list --details."
            ),
            "diff": _require(git_cli, checkout, commit, detail="Select a valid Git range."),
            "pull request": _require(github, detail="Verify access to read the requested PR."),
        }

    version = parse_semver(git["version"] or "")
    modern = (
        ok
        if version and version >= (2, 41, 0)
        else _feature("blocked" if version or git_cli != ok else "unknown", "Check Git 2.41+.")
    )
    evidence = (
        ok
        if report["directory_io"]
        else _feature(
            "limited", "Untracked snapshots and file evidence need directory-relative operations."
        )
    )
    return {
        "project skills": _require(skills, detail="No AI login. Check target root before writing."),
        "browser workspace": _require(checkout, local, detail="Browse reviews without AI or gh."),
        "local review": _require(
            modern,
            commit,
            evidence,
            ai,
            detail="Check every role, writable worktrees and external temporary storage.",
        ),
        "PR review": _require(
            modern,
            commit,
            evidence,
            ai,
            github,
            detail="Even drafts need gh and repository access.",
        ),
        "interactive ask": _require(checkout, chat, detail="Use --no-github for local context."),
        "browser ask": _require(checkout, pty, chat, detail="Claude or Codex terminal."),
    }


def inspect_setup(
    project: Path,
    *,
    product: str,
    accounts: bool = False,
    versions: bool = True,
    tools: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Inspect a product or the suite, once. Only opt-in account probes contact providers."""
    if product not in (*PRODUCTS, "suite"):
        raise ValueError(f"Unknown product {product!r}")
    project = project.resolve()
    selected = tuple(dict.fromkeys(tools or ()))
    versions = versions or accounts
    system = _platform()
    rows = tool_inventory(
        project,
        system=system,
        accounts=accounts,
        selected_tools=selected,
        include_skills=product in {"crossby", "suite"},
        versions=versions,
    )
    report: dict[str, Any] = {
        "schema_version": 1,
        "product": product,
        "platform": system,
        "python": platform.python_version(),
        "pty": system != "Windows" and _pty_available(),
        "directory_io": system != "Windows"
        and hasattr(os, "O_NOFOLLOW")
        and hasattr(os, "O_DIRECTORY")
        and os.open in os.supports_dir_fd,
        "writable": project.is_dir() and os.access(project, os.W_OK),
        "tools": rows,
        "selected": list(selected),
        "accounts": accounts,
        "versions": versions,
        "git": _git(project),
        "github": _github(project, accounts),
    }
    if product in {"suite", "wade"}:
        home = Path.home()
        profiles = {
            "claude": Path(os.getenv("CLAUDE_CONFIG_DIR") or home / ".claude"),
            "codex": Path(os.getenv("CODEX_HOME") or home / ".codex"),
            "cursor": home / ".cursor",
        }
        report["wade_hosts"] = [
            name
            for name, path in profiles.items()
            if path.is_dir() or report["tools"][name]["detected"]
        ]
    if product == "suite":
        report["features"] = {
            f"{name} / {key}": value
            for name in PRODUCTS
            for key, value in _features(report, name).items()
        }
    else:
        report["features"] = _features(report, product)
    return report


def format_setup(report: dict[str, Any]) -> str:
    """Return plain text suitable for a terminal or a browser text node."""
    git = report["git"]
    lines = [
        f"{report['product']} prerequisites · {report['platform']} · Python {report['python']} · "
        f"{git['version'] or 'Git ' + git['status']} · gh {report['github']}"
    ]
    if "wade_hosts" in report:
        lines.append("WADE host candidates  " + (", ".join(report["wade_hosts"]) or "none"))
    if report["selected"]:
        lines.append("Selected AI tools  " + ", ".join(report["selected"]))
    if report["platform"] == "Linux (WSL)":
        lines.append("WSL uses Linux tools and logins inside the distribution. WSL is unverified.")
    if report["platform"] == "Windows":
        lines.append("Native Windows has limited coverage. For POSIX features try Linux or WSL.")
    for name, row in report["tools"].items():
        message = f"{name} ({row['binary']})  {row['version'] or '—'}  {row['status']}"
        message += f"  minimum {row['minimum'] or 'unknown'}  account {row['account']}"
        if row["status"] == "found" and row["account"] not in _USAGE | {"unchecked", "skipped"}:
            message += f"  {row['install']['login']}"
        lines.append(message)
    if any(row["status"] in {"not_installed", "outdated"} for row in report["tools"].values()):
        if report["selected"] or not any(row["detected"] for row in report["tools"].values()):
            for name in report["selected"] or ["codex"]:
                missing = report["tools"].get(name)
                if missing and missing["status"] == "not_installed":
                    guide = missing["install"]
                    lines.append(f"Install {name} if needed  {guide['url']}")
        if report["product"] in {"suite", "crossby"} or shutil.which("crossby"):
            lines.append("CLI downloads and sign-in steps  crossby tools install-guide")
        else:
            lines.append(
                "CLI guide  https://github.com/ivanviragine/crossby/blob/main/docs/install.md"
            )
    for feature, entry in report["features"].items():
        lines.append(f"[{entry['state']}] {feature}  {entry['detail']}")
    if not report["accounts"]:
        command = {
            "crossby": "crossby setup --check",
            "wade": "wade init --check-only",
            "comitia": "comitia setup --check",
            "magoo": "magoo setup --check",
            "suite": "crossby setup --suite --check",
        }[report["product"]]
        if not report["versions"]:
            lines.append(
                f"Use {command} to probe CLI versions. Some tools initialize local caches."
            )
        lines.append(f"Verify sign-in signals with {command} --accounts. Check OpenCode manually.")
    lines.append("Account signals cannot confirm model access, quota or repository permissions.")
    return "\n".join(lines)
