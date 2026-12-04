"""Read unified Grok Build sessions through typed ACP replay."""

from __future__ import annotations

import io
import json
import os
import subprocess
import time
from collections import deque
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from crossby.ai_tools.plan_process import JsonRpcProcess
from crossby.handoff._utils import safe_resolve
from crossby.handoff.models import ConversationTranscript, ConversationTurn, Role, SessionRef
from crossby.models.ai import AIToolID

_REPLAY_TIMEOUT_SECONDS = 30
_REPLAY_BYTE_LIMIT = 8 * 1024 * 1024
_REPLAY_TURN_LIMIT = 4096
_ROLES: dict[str, Role] = {"user_message_chunk": "user", "agent_message_chunk": "assistant"}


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
            activity_ms = data.get("updatedAtMs", data["createdAtMs"])
            started = datetime.fromtimestamp(activity_ms / 1000, tz=UTC)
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


def read_session(
    ref: SessionRef,
    command: list[str],
    authentication_params: Callable[[dict[str, Any]], dict[str, Any]],
) -> ConversationTranscript:
    deadline = time.monotonic() + _REPLAY_TIMEOUT_SECONDS
    turns: deque[tuple[ConversationTurn, int]] = deque()
    byte_count = 0
    truncated = False
    cwd = ref.cwd or Path.cwd()
    active_key: tuple[Role, str | None] | None = None
    active_text = io.StringIO()
    active_bytes = 0

    def finish_message() -> None:
        nonlocal active_key, active_text, active_bytes, byte_count, truncated
        if active_key is None:
            return
        text = active_text.getvalue()
        if text.strip():
            turns.append((ConversationTurn(role=active_key[0], content=text), active_bytes))
            byte_count += active_bytes
            while byte_count > _REPLAY_BYTE_LIMIT or len(turns) > _REPLAY_TURN_LIMIT:
                byte_count -= turns.popleft()[1]
                truncated = True
        active_key, active_text, active_bytes = None, io.StringIO(), 0

    try:
        with JsonRpcProcess(command, cwd=cwd, deadline=deadline) as rpc:

            def reply(request_id: int) -> dict[str, Any]:
                nonlocal active_key, active_text, active_bytes, truncated
                while True:
                    frame = rpc.read(timeout=deadline - time.monotonic())
                    if "id" in frame:
                        if "method" in frame:
                            raise ValueError("Grok Build requested an interaction during replay.")
                        if frame["id"] != request_id:
                            continue
                        result = frame.get("result")
                        if "error" in frame or not isinstance(result, dict):
                            raise ValueError("Grok Build rejected the transcript replay request.")
                        return result
                    if request_id != 3 or frame.get("method") != "session/update":
                        continue
                    update = _replay_update(frame.get("params"), ref.session_id)
                    if update.get("sessionUpdate") == "tool_call":
                        finish_message()
                    chunk = _replay_chunk(update)
                    if chunk is None:
                        continue
                    role, message_id, text = chunk
                    key = (role, message_id)
                    if key != active_key:
                        finish_message()
                        active_key = key
                    active_text.write(text)
                    active_bytes += len(text.encode("utf-8"))
                    if active_bytes > _REPLAY_BYTE_LIMIT:
                        # Keep the newest part of an oversized message with space for new chunks.
                        suffix = active_text.getvalue().encode("utf-8")[-_REPLAY_BYTE_LIMIT // 2 :]
                        text = suffix.decode("utf-8", errors="ignore")
                        active_text = io.StringIO()
                        active_text.write(text)
                        active_bytes = len(text.encode("utf-8"))
                        truncated = True

            rpc.request(1, "initialize", {"protocolVersion": 1, "clientCapabilities": {}})
            rpc.request(2, "authenticate", authentication_params(reply(1)))
            reply(2)
            rpc.request(
                3,
                "session/load",
                {"sessionId": ref.session_id, "cwd": str(cwd.resolve()), "mcpServers": []},
            )
            state = reply(3)
            finish_message()
            meta = state.get("_meta")
            if isinstance(meta, dict) and meta.get("sessionId", ref.session_id) != ref.session_id:
                raise ValueError("Grok Build loaded a different session.")
            rpc.request(4, "session/close", {"sessionId": ref.session_id})
            reply(4)
    except TimeoutError as exc:
        raise OSError("Grok Build timed out while replaying session history.") from exc
    except (OSError, subprocess.SubprocessError, ValueError, EOFError) as exc:
        raise OSError("Grok Build could not load the session history through ACP.") from exc

    return ConversationTranscript(
        session_ref=ref, turns=[turn for turn, _ in turns], truncated=truncated
    )


def _replay_update(params: Any, session_id: str) -> dict[str, Any]:
    if not isinstance(params, dict) or params.get("sessionId") != session_id:
        raise ValueError("Grok Build replayed an update for a different session.")
    update = params.get("update")
    if not isinstance(update, dict):
        raise ValueError("Grok Build replayed a malformed session update.")
    return update


def _replay_chunk(update: dict[str, Any]) -> tuple[Role, str | None, str] | None:
    kind = update.get("sessionUpdate")
    role = _ROLES.get(kind) if isinstance(kind, str) else None
    content = update.get("content")
    if role is None or not isinstance(content, dict) or content.get("type") != "text":
        return None
    text = content.get("text")
    if not isinstance(text, str) or not text:
        return None
    message_id = update.get("messageId")
    return role, message_id if isinstance(message_id, str) else None, text
