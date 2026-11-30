"""Per-tool session readers.

Each module implements two free functions — ``locate_sessions(project_path)``
and ``read_session(ref)`` — that the adapter's methods delegate to. Keeping
readers out of the adapter files keeps the adapter classes focused on
launch/capabilities concerns.

Readers return user messages and visible assistant responses. The Antigravity
CLI reader also returns tool calls and results. Filter reasoning, source
instructions, and empty turns before summarization applies the token budget.
"""
