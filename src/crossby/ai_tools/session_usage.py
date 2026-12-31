"""Read provider-reported accounting for an explicitly identified session.

Native session reads are cumulative snapshots, not usage deltas for a resumed
invocation. No reader selects a recent session or estimates usage from context.
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import subprocess
from collections.abc import Iterable, Iterator, Mapping
from io import StringIO
from itertools import islice
from pathlib import Path
from typing import Any, TypeGuard
from uuid import UUID

from crossby.ai_tools.headless_cli import optional_int
from crossby.ai_tools.plan_process import run_captured
from crossby.models.ai import AIToolID, TokenUsage

logger = logging.getLogger(__name__)
_FIELDS = ("total_tokens", "input_tokens", "output_tokens", "cached_tokens")


def reported_usd(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        result = float(value)
    except OverflowError:
        return None
    return result if math.isfinite(result) and result >= 0 else None


def _same_directory(stored: object, requested: Path) -> bool:
    if not isinstance(stored, str) or not stored:
        return False
    path = Path(stored)
    if not path.is_absolute():
        return False
    try:
        return path.resolve() == requested.resolve()
    except (OSError, RuntimeError, ValueError):
        return False


def _uuid(value: object) -> TypeGuard[str]:
    if not isinstance(value, str):
        return False
    try:
        return str(UUID(value)) == value
    except ValueError:
        return False


def _reported(
    values: Mapping[str, Any], names: tuple[str, str, str, str | None]
) -> TokenUsage | None:
    metrics: dict[str, Any] = {
        field: optional_int(values.get(name)) if name is not None else None
        for field, name in zip(_FIELDS, names, strict=True)
    }
    return TokenUsage(**metrics) if any(value is not None for value in metrics.values()) else None


def _sum_usage(usages: list[TokenUsage], session_id: str) -> TokenUsage | None:
    if not usages:
        return None
    metrics: dict[str, Any] = {}
    for field in (*_FIELDS, "reported_cost_usd"):
        values = [getattr(usage, field) for usage in usages if getattr(usage, field) is not None]
        value = sum(values) if len(values) == len(usages) else None
        metrics[field] = reported_usd(value) if field == "reported_cost_usd" else value
    return TokenUsage(**metrics, session_id=session_id)


def _jsonl(
    lines: str | Iterable[str], *, skip_non_objects: bool = False
) -> Iterator[dict[str, Any]]:
    for line in StringIO(lines) if isinstance(lines, str) else lines:
        if line.strip():
            record = json.loads(line)
            if not isinstance(record, dict):
                if skip_non_objects:
                    continue
                raise ValueError("Expected native JSONL objects")
            yield record


def claude_usage(
    text: str | Iterable[str],
    *,
    session_id: str | None = None,
    working_dir: Path | None = None,
    plan: bool = False,
) -> TokenUsage | None:
    supplied_id = session_id is not None
    snapshots: dict[str, TokenUsage] = {}
    for row in _jsonl(text, skip_non_objects=plan):
        if row.get("type") != "assistant" or row.get("isSidechain") is True:
            continue
        identity = row.get("sessionId")
        if not _uuid(identity):
            continue
        if session_id is None:
            session_id = identity
        if identity != session_id:
            if supplied_id:
                continue
            return None
        if working_dir is not None and not _same_directory(row.get("cwd"), working_dir):
            continue
        message = row.get("message")
        if not isinstance(message, dict) or not isinstance(message.get("id"), str):
            continue
        values = message.get("usage")
        if not message["id"]:
            continue
        usage = (
            _reported(
                values, ("total_tokens", "input_tokens", "output_tokens", "cache_read_input_tokens")
            )
            if isinstance(values, dict)
            else None
        )
        # Streaming revisions share a message ID; retain the last snapshot.
        if usage is not None or not plan:
            snapshots[message["id"]] = usage or TokenUsage()
    if not snapshots or session_id is None:
        return None
    if plan:
        # Plan accounting historically reports each available metric independently.
        counts = {}
        for field in _FIELDS:
            values = [getattr(item, field) for item in snapshots.values()]
            reported = [value for value in values if value is not None]
            counts[field] = sum(reported) if reported else None
        return TokenUsage(**counts, session_id=session_id)
    return _sum_usage(list(snapshots.values()), session_id)


def codex_usage(
    text: str | Iterable[str], *, session_id: str | None = None, working_dir: Path | None = None
) -> TokenUsage | None:
    identity = None
    latest = None
    for row in _jsonl(text):
        payload = row.get("payload")
        if row.get("type") == "session_meta":
            if not isinstance(payload, dict):
                return None
            current = payload.get("id")
            if not _uuid(current) or (session_id is not None and session_id != current):
                return None
            if identity is not None and identity != current:
                return None
            if working_dir is not None and not _same_directory(payload.get("cwd"), working_dir):
                return None
            identity = current
            continue
        if row.get("type") != "event_msg" or not isinstance(payload, dict):
            continue
        info = payload.get("info")
        if payload.get("type") != "token_count" or not isinstance(info, dict):
            continue
        values = info.get("total_token_usage")
        if isinstance(values, dict):
            latest = _reported(
                values, ("total_tokens", "input_tokens", "output_tokens", "cached_input_tokens")
            )
    if identity is None:
        return None
    if latest is not None:
        latest.session_id = identity
    return latest


def opencode_usage(
    text: str, *, session_id: str | None = None, working_dir: Path | None = None
) -> TokenUsage | None:
    document = json.loads(text)
    if not isinstance(document, dict) or not isinstance(document.get("info"), dict):
        return None
    identity = document["info"].get("id")
    if not isinstance(identity, str) or not re.fullmatch(r"ses_[A-Za-z0-9_-]+", identity):
        return None
    if session_id is not None and identity != session_id:
        return None
    if working_dir is not None and not _same_directory(
        document["info"].get("directory"), working_dir
    ):
        return None
    messages = document.get("messages")
    if not isinstance(messages, list):
        return None
    snapshots: dict[str, TokenUsage] = {}
    for message in messages:
        info = message.get("info") if isinstance(message, dict) else None
        if not isinstance(info, dict) or info.get("role") != "assistant":
            continue
        # Exclude foreign records. Forks that rewrite IDs retain inherited usage;
        # this is a native history snapshot, not a delta of new fork spend.
        if info.get("sessionID") != identity or not isinstance(info.get("id"), str):
            continue
        tokens = info.get("tokens")
        if not info["id"]:
            continue
        usage = (
            _reported(tokens, ("total", "input", "output", None))
            if isinstance(tokens, dict)
            else None
        )
        cache = tokens.get("cache") if isinstance(tokens, dict) else None
        cached = optional_int(cache.get("read")) if isinstance(cache, dict) else None
        reported_cost = reported_usd(info.get("cost"))
        usage = usage or TokenUsage()
        usage.cached_tokens = cached
        usage.reported_cost_usd = reported_cost
        snapshots[info["id"]] = usage
    return _sum_usage(list(snapshots.values()), identity)


def grok_usage(text: str, *, session_id: str | None = None) -> TokenUsage | None:
    document = json.loads(text)
    if not isinstance(document, dict):
        return None
    identity = document.get("sessionId")
    if not _uuid(identity) or (session_id is not None and identity != session_id):
        return None
    values = document.get("session")
    if not isinstance(values, dict):
        return None
    # Session totals already include every turn. Never also sum `turns`.
    usage = _reported(values, ("totalTokens", "inputTokens", "outputTokens", "cachedReadTokens"))
    if usage is not None:
        usage.session_id = identity
    return usage


def read_native_log(
    path: Path,
    tool: AIToolID,
    *,
    session_id: str | None = None,
    working_dir: Path | None = None,
    plan: bool = False,
) -> TokenUsage | None:
    """Stream one native JSONL file, never including transcript data in warnings."""
    try:
        if not path.is_file():
            raise OSError("not a file")
        with path.open(encoding="utf-8-sig") as lines:
            if tool is AIToolID.CLAUDE:
                return claude_usage(
                    lines, session_id=session_id, working_dir=working_dir, plan=plan
                )
            return codex_usage(lines, session_id=session_id, working_dir=working_dir)
    except (OSError, ValueError, TypeError):
        logger.warning("Could not read usage from %s", path)
        return None


def read_session_usage(
    tool: AIToolID, binary: str, session_id: str, working_dir: Path
) -> TokenUsage:
    """Read exactly one native session; absent or incompatible evidence is unknown."""
    empty = TokenUsage()
    try:
        if not session_id or not working_dir.is_dir():
            return empty
        cwd = working_dir.resolve()
        if tool in (AIToolID.GROK, AIToolID.OPENCODE):
            if tool is AIToolID.GROK:
                if not _uuid(session_id):
                    return empty
                command = [binary, "--no-auto-update", "usage", session_id]
            else:
                if not re.fullmatch(r"ses_[A-Za-z0-9_-]+", session_id):
                    return empty
                command = [binary, "export", session_id]
            if not binary:
                return empty
            result = run_captured(command, cwd=cwd, timeout=10)
            if result.returncode != 0:
                return empty
            usage = (
                grok_usage(result.stdout, session_id=session_id)
                if tool is AIToolID.GROK
                else opencode_usage(result.stdout, session_id=session_id, working_dir=cwd)
            )
            return usage or empty
        if tool not in (AIToolID.CLAUDE, AIToolID.CODEX) or not _uuid(session_id):
            return empty
        if tool is AIToolID.CLAUDE:
            root = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
            if not root.is_absolute():
                return empty
            paths = list(islice((root / "projects").glob(f"*/{session_id}.jsonl"), 2))
        else:
            root = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
            if not root.is_absolute():
                return empty
            paths = list(islice((root / "sessions").rglob(f"rollout-*-{session_id}.jsonl"), 2))
        if len(paths) != 1:
            return empty
        usage = read_native_log(paths[0], tool, session_id=session_id, working_dir=cwd)
        if usage is not None:
            usage.raw_transcript_path = paths[0]
        return usage or empty
    except (OSError, subprocess.SubprocessError, UnicodeError, ValueError, TypeError, RuntimeError):
        return empty


def parse_provider_transcript(path: Path, tool: AIToolID) -> TokenUsage:
    """Parse explicit native artifacts or a provider's recognized terminal summary."""
    from crossby.ai_tools.transcript import (
        _extract_claude_footer,
        _extract_codex_footer,
        _extract_copilot_summary,
        _extract_session_id,
        read_transcript_excerpt,
    )

    usage = None
    try:
        if not path.is_file():
            raise OSError("not a file")
        with path.open("rb") as stream:
            prefix = stream.read(4096).decode("utf-8-sig", errors="replace")
        if prefix.lstrip().startswith("{"):
            if tool in (AIToolID.CLAUDE, AIToolID.CODEX):
                usage = read_native_log(path, tool)
            elif tool is AIToolID.GROK:
                usage = grok_usage(path.read_text(encoding="utf-8-sig"))
            elif tool is AIToolID.OPENCODE:
                usage = opencode_usage(path.read_text(encoding="utf-8-sig"))
        else:
            text = read_transcript_excerpt(path)
            if tool is AIToolID.CLAUDE:
                usage = _extract_claude_footer(text)
                if usage is not None:
                    # Legacy status labels do not establish all cache categories.
                    usage.total_tokens = None
            elif tool is AIToolID.CODEX:
                usage = _extract_codex_footer(text)
            elif tool is AIToolID.COPILOT:
                # A terminal can redraw the whole summary. Read the last report,
                # not the sum of repeated per-model rows from earlier reports.
                headers = list(re.finditer(r"Total usage est\.?", text, re.IGNORECASE))
                if headers:
                    text = text[headers[-1].start() :]
                usage, _ = _extract_copilot_summary(text)
                if usage is not None:
                    usage.total_tokens = None
            if usage is not None:
                usage.session_id = _extract_session_id(text)
    except (OSError, UnicodeError, ValueError, TypeError):
        logger.warning("Could not read usage from %s", path)
    usage = usage or TokenUsage()
    usage.raw_transcript_path = path
    return usage
