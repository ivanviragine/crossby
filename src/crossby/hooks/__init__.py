"""Runtime hook I/O contract.

The counterpart to ``crossby.sync.hooks`` (which *writes* per-tool hook config):
this package parses a tool's hook stdin into a normalized :class:`HookEvent` and
serializes a :class:`HookDecision` back into each tool's stdout/exit dialect.

This package is supported API, like :mod:`crossby.api` and :mod:`crossby.ai_tools`,
and it stays import-light on purpose: a hook runs on every tool call, so importing it
must not load the adapters or services.
"""

from __future__ import annotations

from crossby.hooks.runtime import (
    READ_TOOL_NAMES,
    SHELL_TOOL_NAMES,
    HookDecision,
    HookEmission,
    HookEvent,
    detect_tool_id,
    emit_decision,
    emit_stop_decision,
    output_dialect_for,
    parse_event,
    stop_dialect_for,
)
from crossby.models.ai import AIToolID, HookOutputDialect, HookStopDialect

__all__ = [
    "READ_TOOL_NAMES",
    "SHELL_TOOL_NAMES",
    "AIToolID",
    "HookDecision",
    "HookEmission",
    "HookEvent",
    "HookOutputDialect",
    "HookStopDialect",
    "detect_tool_id",
    "emit_decision",
    "emit_stop_decision",
    "output_dialect_for",
    "parse_event",
    "stop_dialect_for",
]
