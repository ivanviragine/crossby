"""Read unified Grok Build sessions through the CLI's transcript export."""

from __future__ import annotations

import json
import os
import re
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import structlog

from crossby.ai_tools.plan_process import run_captured
from crossby.handoff._utils import safe_resolve
from crossby.handoff.models import ConversationTranscript, ConversationTurn, Role, SessionRef
from crossby.models.ai import AIToolID

logger = structlog.get_logger()
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")


def locate_sessions(project_path: Path) -> list[SessionRef]:
    grok_home = Path(os.environ.get("GROK_HOME") or Path.home() / ".grok").expanduser()
    project = safe_resolve(project_path)
    refs = []
    for metadata in (grok_home / "agent-host" / "sessions").glob("*/meta.json"):
        database = metadata.with_name("session.sqlite")
        if not database.is_file():
            continue
        try:
            data = json.loads(metadata.read_text(encoding="utf-8"))
            session_id = data["sessionId"]
            if str(UUID(session_id)) != metadata.parent.name or session_id != metadata.parent.name:
                continue
            workspaces = data["workspacePaths"]
            if not isinstance(workspaces, list) or not any(
                isinstance(path, str) and safe_resolve(Path(path)) == project for path in workspaces
            ):
                continue
            started = datetime.fromtimestamp(data["createdAtMs"] / 1000, tz=UTC)
        except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError):
            continue
        refs.append(
            SessionRef(
                tool_id=AIToolID.CURSOR,
                session_id=session_id,
                path=database,
                started_at=started,
                cwd=project,
            )
        )
    return refs


def read_session(ref: SessionRef, binary: str) -> ConversationTranscript:
    try:
        result = run_captured([binary, "export", ref.session_id], cwd=Path.cwd(), timeout=10)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        logger.warning(
            "handoff.grok_build.export_failed", session_id=ref.session_id, error=type(exc).__name__
        )
        return ConversationTranscript(session_ref=ref, turns=[])
    if result.returncode != 0:
        logger.warning(
            "handoff.grok_build.export_failed",
            session_id=ref.session_id,
            exit_code=result.returncode,
        )
        return ConversationTranscript(session_ref=ref, turns=[])
    return ConversationTranscript(session_ref=ref, turns=_export_turns(result.stdout))


def _export_turns(markdown: str) -> list[ConversationTurn]:
    headings: dict[str, Role | None] = {
        "## User": "user",
        "## Assistant": "assistant",
        "## Tools": None,
    }
    role: Role | None = None
    turns: list[ConversationTurn] = []
    lines: list[str] = []
    fence = ""
    for line in markdown.splitlines():
        match = _FENCE.match(line)
        if match:
            marker = match[1]
            if not fence:
                fence = marker
            elif marker.startswith(fence) and not match[2].strip():
                fence = ""
        if not fence and line in headings:
            content = "\n".join(lines).strip()
            if role is not None and content:
                turns.append(ConversationTurn(role=role, content=content))
            role = headings[line]
            lines.clear()
        elif role is not None:
            lines.append(line)
    content = "\n".join(lines).strip()
    if role is not None and content:
        turns.append(ConversationTurn(role=role, content=content))
    return turns
