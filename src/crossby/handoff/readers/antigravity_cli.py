"""Read Antigravity CLI's local JSONL conversation logs."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TypeGuard

from crossby.handoff._utils import mtime_as_utc, safe_resolve, visible_text
from crossby.handoff.models import ConversationTranscript, ConversationTurn, SessionRef, ToolCall
from crossby.models.ai import AIToolID

_LOG_NAMES = ("transcript_full.jsonl", "transcript.jsonl")
_USER_REQUEST_END = re.compile(r"</USER_REQUEST>\s*<ADDITIONAL_METADATA>")
_TASK_STARTED = re.compile(r"^Tool is running as a background task with task id: (\S+)", re.M)
_TASK_COMPLETED = re.compile(
    r"^<SYSTEM_MESSAGE>\r?\n\[Message\] timestamp=\S+ sender=(?P<task_id>\S+) "
    r'priority=\S+ content=Task id "(?P=task_id)" finished with result:(?P<output>.*)',
    re.M | re.S,
)
_CONTROL_TOOLS = {"finish", "enter_plan_mode", "exit_plan_mode"}
_RESULT_TIMESTAMPS = re.compile(r"\A(?:(?:Created|Completed) At: [^\r\n]*\r?\n|[ \t]*\r?\n)+")
_CONTROL_TEXT = (
    "Task is complete. Summarize what you did and do not call any more tools.",
    "Plan mode is on.",
    "Plan mode is off.",
)


def _storage_root() -> Path:
    return Path.home() / ".gemini" / "antigravity-cli"


def locate_sessions(project_path: Path) -> list[SessionRef]:
    """List sessions whose conversation ID has a verified project match."""
    root = _storage_root()
    target = project_path.resolve()
    refs: list[SessionRef] = []
    for session_id, cwd in _workspaces(root).items():
        if cwd == target:
            ref = _session_ref(root, session_id, cwd)
            if ref is not None:
                refs.append(ref)
    return refs


def locate_session(project_path: Path, session_id: str) -> SessionRef | None:
    """Find an exact ID, allowing a conversation with no verified workspace."""
    if not _is_session_id(session_id):
        return None
    root = _storage_root()
    cwd = _workspaces(root).get(session_id)
    if cwd is not None and cwd != project_path.resolve():
        return None
    return _session_ref(root, session_id, cwd)


def _is_session_id(value: object) -> TypeGuard[str]:
    return (
        isinstance(value, str)
        and value not in ("", ".", "..")
        and "\x00" not in value
        and Path(value).name == value
    )


def _workspaces(root: Path) -> dict[str, Path | None]:
    # Native history explicitly associates workspaces with conversation IDs.
    # Relative paths and conflicting associations cannot verify project membership.
    workspaces: dict[str, Path | None] = {}
    try:
        with (root / "history.jsonl").open("rb") as history:
            for entry in _records(history):
                session_id = entry.get("conversationId")
                workspace = entry.get("workspace")
                if not _is_session_id(session_id) or not isinstance(workspace, str):
                    continue
                path = Path(workspace)
                if not path.is_absolute() or "\x00" in workspace:
                    continue
                cwd = safe_resolve(path)
                workspaces[session_id] = cwd if workspaces.get(session_id, cwd) == cwd else None
    except OSError:
        return {}
    return workspaces


def _session_ref(root: Path, session_id: str, cwd: Path | None) -> SessionRef | None:
    logs = root / "brain" / session_id / ".system_generated" / "logs"
    for name in _LOG_NAMES:
        path = logs / name
        try:
            if not path.is_file():
                continue
            with path.open("rb") as transcript:
                for record in _records(transcript):
                    started_at = _timestamp(record.get("created_at"))
                    if started_at is not None:
                        break
                else:
                    started_at = mtime_as_utc(path)
        except OSError:
            continue
        return SessionRef(
            tool_id=AIToolID.ANTIGRAVITY_CLI,
            session_id=session_id,
            path=path,
            cwd=cwd,
            started_at=started_at,
        )
    return None


def read_session(ref: SessionRef) -> ConversationTranscript:
    turns: list[ConversationTurn] = []
    pending: dict[str, ToolCall] = {}
    background_tasks: dict[str, str] = {}
    with ref.path.open("rb") as transcript:
        for record in _records(transcript):
            kind = record.get("type")
            source = record.get("source")
            timestamp = _timestamp(record.get("created_at"))
            step_index = record.get("step_index")
            content = visible_text(record.get("content")).strip()
            if kind == "USER_INPUT" and source in (None, "USER_EXPLICIT"):
                content = _user_request(content)
                if content:
                    turns.append(
                        ConversationTurn(role="user", content=content, timestamp=timestamp)
                    )
            elif kind == "PLANNER_RESPONSE" and source in (None, "MODEL"):
                calls = _tool_calls(record.get("tool_calls"), step_index)
                pending = {call.call_id: call for call in calls if call.call_id is not None}
                if content or calls:
                    turns.append(
                        ConversationTurn(
                            role="assistant", content=content, tool_calls=calls, timestamp=timestamp
                        )
                    )
            elif kind == "GENERIC" and source in (None, "MODEL"):
                call = pending.pop(f"step-{step_index}", None) if type(step_index) is int else None
                status = record.get("status")
                content = _tool_result(content, status, call, record.get("error"))
                if not content:
                    continue
                call_id = call.call_id if call is not None else None
                if status == "RUNNING" and call_id is not None:
                    started = _TASK_STARTED.search(content)
                    if started:
                        background_tasks[started[1]] = call_id
                turns.append(
                    ConversationTurn(
                        role="tool", content=content, tool_call_id=call_id, timestamp=timestamp
                    )
                )
            elif kind == "SYSTEM_MESSAGE" and source in (None, "SYSTEM"):
                completed = _TASK_COMPLETED.search(content)
                if completed:
                    task_id = completed["task_id"]
                    output = completed["output"].partition("\n</SYSTEM_MESSAGE>")[0].strip()
                    turns.append(
                        ConversationTurn(
                            role="tool",
                            content=f"Background task {task_id} finished:\n{output}".rstrip(),
                            tool_call_id=background_tasks.pop(task_id, None),
                            timestamp=timestamp,
                        )
                    )
    return ConversationTranscript(session_ref=ref, turns=turns)


def _records(lines: Iterable[bytes]) -> Iterator[dict[str, Any]]:
    # A writer can be appending the last row while we read.
    for line in lines:
        try:
            record = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(record, dict):
            yield record


def _timestamp(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def _user_request(content: str) -> str:
    if not content.startswith("<USER_REQUEST>"):
        return content
    request = content.removeprefix("<USER_REQUEST>")
    end = _USER_REQUEST_END.search(request)
    if end:
        return request[: end.start()].strip()
    # The short log can end inside either wrapper.
    return request.rsplit("</USER_REQUEST>", 1)[0].strip()


def _tool_calls(value: Any, step_index: Any) -> list[ToolCall]:
    if not isinstance(value, list):
        return []
    calls: list[ToolCall] = []
    # agy records the corresponding GENERIC steps after the planner step in call order.
    for offset, item in enumerate(value, start=1):
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        if not isinstance(name, str) or not name.strip():
            continue
        args = item.get("args")
        calls.append(
            ToolCall(
                name=name,
                arguments=args if isinstance(args, dict) else {},
                call_id=f"step-{step_index + offset}" if type(step_index) is int else None,
            )
        )
    return calls


def _tool_result(content: str, status: Any, call: ToolCall | None, error: Any) -> str:
    if status == "ERROR":
        return content or (error.strip() if isinstance(error, str) else "")
    if call is not None and call.name in _CONTROL_TOOLS:
        return ""
    # Short transcripts may omit the corresponding call.
    if call is None and _RESULT_TIMESTAMPS.sub("", content).startswith(_CONTROL_TEXT):
        return ""
    return content
