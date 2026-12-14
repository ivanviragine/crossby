"""Read unified Grok Build sessions through typed ACP replay."""

from __future__ import annotations

import io
import json
import os
import re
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
_SANDBOX_PROFILE_FILENAME = "grok-sandbox-profile"
_SANDBOX_PROFILE_MAX_BYTES = 256
_SANDBOX_MISMATCH_RE = re.compile(r"was saved under sandbox profile '([^']+)'")
_ERROR_DETAIL_LIMIT = 240


class _SandboxMismatchError(ValueError):
    """Raised when Grok Build rejects session/load because of a sandbox profile mismatch."""

    def __init__(self, message: str, saved_profile: str | None) -> None:
        super().__init__(message)
        self.saved_profile = saved_profile


def _valid_sandbox_profile(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    profile = value.strip()
    if not profile or profile.startswith("-"):
        return None
    if len(profile.encode("utf-8")) > _SANDBOX_PROFILE_MAX_BYTES:
        return None
    if not all(ch.isprintable() and not ch.isspace() for ch in profile):
        return None
    return profile


def _session_sandbox_profile(ref: SessionRef) -> str | None:
    profile_path = ref.path.with_name(_SANDBOX_PROFILE_FILENAME)
    try:
        if profile_path.is_symlink() or not profile_path.is_file():
            return None
        with profile_path.open("rb") as stream:
            raw = stream.read(_SANDBOX_PROFILE_MAX_BYTES + 1)
        if len(raw) > _SANDBOX_PROFILE_MAX_BYTES:
            return None
        return _valid_sandbox_profile(raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError):
        return None


def _collapse_detail(text: Any) -> str | None:
    if not isinstance(text, str):
        return None
    collapsed = " ".join(text.split())
    if not collapsed:
        return None
    if len(collapsed) > _ERROR_DETAIL_LIMIT:
        return f"{collapsed[: _ERROR_DETAIL_LIMIT - 1]}…"
    return collapsed


def _rpc_error_detail(error: Any) -> tuple[str | None, str | None, str | None]:
    if not isinstance(error, dict):
        return None, None, None
    data = error.get("data")
    code: str | None = None
    raw_data_message: str | None = None
    if isinstance(data, dict):
        raw_code = data.get("code")
        if isinstance(raw_code, str) and raw_code:
            code = raw_code
        raw_msg = data.get("message")
        if isinstance(raw_msg, str) and raw_msg:
            raw_data_message = raw_msg
    display_detail = _collapse_detail(raw_data_message) or _collapse_detail(error.get("message"))
    return code, raw_data_message, display_detail


def _sandbox_mismatch_profile(raw_message: str | None) -> str | None:
    if not raw_message:
        return None
    match = _SANDBOX_MISMATCH_RE.search(raw_message)
    return _valid_sandbox_profile(match.group(1)) if match else None


def _replay_error(exc: BaseException) -> OSError:
    detail = _collapse_detail(str(exc))
    if detail:
        return OSError(f"Grok Build could not load the session history through ACP: {detail}")
    return OSError("Grok Build could not load the session history through ACP.")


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
                tool_id=AIToolID.GROK,
                session_id=session_id,
                path=database,
                started_at=started,
                cwd=project,
            )
        )
    return refs


def read_session(
    ref: SessionRef,
    command: list[str] | Callable[[str | None], list[str]],
    authentication_params: Callable[[dict[str, Any]], dict[str, Any]],
) -> ConversationTranscript:
    deadline = time.monotonic() + _REPLAY_TIMEOUT_SECONDS
    profile = _session_sandbox_profile(ref) if callable(command) else None
    retried = False
    while True:
        try:
            argv = command(profile) if callable(command) else command
            return _replay_once(ref, argv, authentication_params, deadline=deadline)
        except _SandboxMismatchError as exc:
            if (
                callable(command)
                and not retried
                and exc.saved_profile is not None
                and exc.saved_profile != profile
            ):
                retried = True
                profile = exc.saved_profile
                continue
            raise _replay_error(exc) from exc
        except TimeoutError as exc:
            raise OSError("Grok Build timed out while replaying session history.") from exc
        except (OSError, subprocess.SubprocessError, ValueError, EOFError) as exc:
            raise _replay_error(exc) from exc


def _replay_once(
    ref: SessionRef,
    command: list[str],
    authentication_params: Callable[[dict[str, Any]], dict[str, Any]],
    *,
    deadline: float,
) -> ConversationTranscript:
    if deadline - time.monotonic() <= 0:
        raise TimeoutError("Grok Build timed out while replaying session history.")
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

    with JsonRpcProcess(command, cwd=cwd, deadline=deadline) as rpc:
        try:

            def reply(request_id: int) -> dict[str, Any]:
                nonlocal active_key, active_text, active_bytes, truncated
                while True:
                    frame = rpc.read(timeout=max(0.0, deadline - time.monotonic()))
                    if "id" in frame:
                        if "method" in frame:
                            raise ValueError("Grok Build requested an interaction during replay.")
                        if frame["id"] != request_id:
                            continue
                        result = frame.get("result")
                        if "error" in frame or not isinstance(result, dict):
                            code, raw_data_message, detail = _rpc_error_detail(frame.get("error"))
                            if request_id == 3 and code == "sandbox_mismatch":
                                raise _SandboxMismatchError(
                                    detail
                                    or (
                                        "Grok Build rejected the transcript replay "
                                        "due to a sandbox mismatch."
                                    ),
                                    _sandbox_mismatch_profile(raw_data_message),
                                )
                            raise ValueError(
                                detail or "Grok Build rejected the transcript replay request."
                            )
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
        except EOFError as exc:
            stderr = rpc.stderr
            if isinstance(stderr, str):
                lines = [line.strip() for line in stderr.splitlines() if line.strip()]
                if lines:
                    prefix = f"{exc}: " if str(exc) else ""
                    raise EOFError(f"{prefix}{lines[-1]}") from exc
            raise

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
