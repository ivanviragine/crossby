"""Guard against starting an agent from inside one Crossby already started."""

from __future__ import annotations

import os

DEPTH_ENV = "CROSSBY_CONVERSE_DEPTH"
# Agents started by ``ask``/``converse`` may not start another one: the depth
# counter is inherited by child processes, so this stops agents from consulting
# each other in an unbounded chain.
MAX_DEPTH = 1

# Preflight validates each side as the resumed session every turn after its
# first will be: the adapter then refuses a build whose resume is unverified.
# Only the ID's shape is checked (some tools require a UUID); nothing is opened.
PREFLIGHT_RESUME_ID = "00000000-0000-4000-8000-000000000000"


class DepthLimitError(RuntimeError):
    """An agent started by Crossby tried to start another session."""


def current_depth() -> int:
    raw = os.environ.get(DEPTH_ENV, "").strip()
    try:
        return max(int(raw), 0) if raw else 0
    except ValueError:
        return 0


def check_depth() -> None:
    """Refuse to start agents from inside an agent that crossby started."""
    if current_depth() >= MAX_DEPTH:
        raise DepthLimitError(
            "crossby ask/converse was called from an agent that crossby itself started "
            f"({DEPTH_ENV}={current_depth()}). Nested consultations are disabled to "
            "prevent agents from calling each other in a loop."
        )


def child_environment() -> dict[str, str]:
    """The variables that mark an agent crossby starts as one level deeper.

    They travel in each session request, so only that agent's process gets
    them: the caller's own environment never changes, and concurrent
    consultations in one process cannot see or undo each other's.
    """
    return {DEPTH_ENV: str(current_depth() + 1)}
