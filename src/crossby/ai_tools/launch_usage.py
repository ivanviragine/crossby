"""Opt-in session binding for one synchronous interactive launch."""

from __future__ import annotations

import os
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from uuid import UUID, uuid4

from crossby.models.ai import AIToolID, TokenUsage

_ENV = "CROSSBY_CODEX_LAUNCH"


def record_codex_start(session_id: object, cwd: object, source: object) -> None:
    """Call from an existing native SessionStart hook. Never grant authority."""
    token = os.environ.get(_ENV)
    if not token or not isinstance(session_id, str) or not isinstance(cwd, str):
        return
    with suppress(OSError, ValueError, RuntimeError):
        if str(UUID(token)) != token:
            return
        root = Path(tempfile.gettempdir()) / ("crossby-launch-" + token)
        if root.is_symlink() or not root.is_dir():
            return
        name = "ambiguous"
        if (
            source == "startup"
            and str(UUID(session_id)) == session_id
            and Path(cwd).is_absolute()
            and Path(cwd).resolve() == Path.cwd().resolve()
        ):
            name = session_id
        (root / name).touch(mode=0o600, exist_ok=False)


class InteractiveUsage:
    """One launch. After exit, usage is a cumulative session snapshot only."""

    def __init__(self) -> None:
        self.usage: TokenUsage | None = None
        self._used = False

    @contextmanager
    def bind(
        self, tool: AIToolID, cwd: Path, cmd: list[str], env: dict[str, str] | None
    ) -> Iterator[dict[str, str] | None]:
        from crossby.ai_tools.session_usage import read_session_usage

        if self._used:
            raise ValueError("Interactive usage capture cannot be reused")
        self._used = True
        token = str(uuid4())
        folder = None
        identity = None
        if tool == AIToolID.CLAUDE:
            identity = token
            cmd[1:1] = ["--session-id", identity]
        elif tool == AIToolID.CODEX:
            with suppress(OSError):
                path = Path(tempfile.gettempdir()) / ("crossby-launch-" + token)
                path.mkdir(mode=0o700)
                folder = path
                env = {**(env if env is not None else os.environ), _ENV: token}
        try:
            yield env
        finally:
            if folder:
                with suppress(OSError):
                    entries = list(folder.iterdir())
                    if len(entries) == 1 and entries[0].name != "ambiguous":
                        identity = entries[0].name
                    for entry in entries:
                        entry.unlink()
                    folder.rmdir()
            if identity:
                usage = read_session_usage(tool, "", identity, cwd)
                if usage.session_id == identity:
                    self.usage = usage
