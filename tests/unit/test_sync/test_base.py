"""Tests for writer registration and target grouping."""

from __future__ import annotations

from pathlib import Path

from crossby.models.ai import AIToolID
from crossby.sync.base import AbstractSyncWriter, SyncConcern, SyncData, SyncRegistry, SyncResult


class _FakeWriter(AbstractSyncWriter):
    """Minimal writer for registry lookups."""

    def __init__(self, tool_id: AIToolID, concern: SyncConcern) -> None:
        self.tool_id = tool_id
        self.concern = concern

    def sync(
        self,
        data: SyncData,
        project_root: Path,
        *,
        dry_run: bool = False,
        force: bool = False,
    ) -> SyncResult:
        raise AssertionError("A registry lookup should not write files")


class TestSyncRegistry:
    def test_filters_select_the_registered_writers(self) -> None:
        reg = SyncRegistry()
        assert reg.get_writers() == []
        claude = _FakeWriter(AIToolID.CLAUDE, SyncConcern.PERMISSIONS)
        cursor = _FakeWriter(AIToolID.CURSOR, SyncConcern.PERMISSIONS)
        rules = _FakeWriter(AIToolID.CLAUDE, SyncConcern.RULES)
        for writer in (claude, cursor, rules):
            reg.register(writer)

        assert set(reg.get_writers()) == {claude, cursor, rules}
        assert set(reg.get_writers(tool_id=AIToolID.CLAUDE)) == {claude, rules}
        assert set(reg.get_writers(concern=SyncConcern.PERMISSIONS)) == {claude, cursor}
        assert reg.get_writers(tool_id=AIToolID.CLAUDE, concern=SyncConcern.PERMISSIONS) == [claude]

    def test_register_overwrites_same_key(self) -> None:
        reg = SyncRegistry()
        w1 = _FakeWriter(AIToolID.CLAUDE, SyncConcern.PERMISSIONS)
        w2 = _FakeWriter(AIToolID.CLAUDE, SyncConcern.PERMISSIONS)
        reg.register(w1)
        reg.register(w2)
        writers = reg.get_writers()
        assert writers == [w2]


class TestTargetPath:
    """Whole-file ownership opt-in used by run_sync's target grouping."""

    def test_default_writer_returns_none(self, tmp_path: Path) -> None:
        # A writer that never opted in (default ``_owns_whole_file = False``).
        w = _FakeWriter(AIToolID.CLAUDE, SyncConcern.PERMISSIONS)
        assert w.target_path(tmp_path) is None

    def test_rules_writer_returns_display_path(self, tmp_path: Path) -> None:
        from crossby.sync.rules import CodexRulesWriter

        assert CodexRulesWriter().target_path(tmp_path) == tmp_path / "AGENTS.md"

    def test_rules_writers_share_agents_md(self, tmp_path: Path) -> None:
        from crossby.sync.rules import AntigravityCLIRulesWriter, CodexRulesWriter

        assert (
            CodexRulesWriter().target_path(tmp_path)
            == AntigravityCLIRulesWriter().target_path(tmp_path)
            == tmp_path / "AGENTS.md"
        )

    def test_skills_writers_share_agents_skills(self, tmp_path: Path) -> None:
        from crossby.sync.skills import AntigravityCLISkillsWriter, CodexSkillsWriter

        assert (
            CodexSkillsWriter().target_path(tmp_path)
            == AntigravityCLISkillsWriter().target_path(tmp_path)
            == tmp_path / ".agents" / "skills"
        )

    def test_agents_writers_have_distinct_paths(self, tmp_path: Path) -> None:
        from crossby.sync.agents import (
            AntigravityCLIAgentsWriter,
            ClaudeAgentsWriter,
            CodexAgentsWriter,
            CopilotAgentsWriter,
            CursorAgentsWriter,
        )

        paths = [
            w().target_path(tmp_path)
            for w in (
                ClaudeAgentsWriter,
                CursorAgentsWriter,
                CopilotAgentsWriter,
                CodexAgentsWriter,
                AntigravityCLIAgentsWriter,
            )
        ]
        assert all(p is not None for p in paths)
        assert len(set(paths)) == len(paths)  # no accidental collisions

    def test_merge_writers_return_none(self, tmp_path: Path) -> None:
        # Merge writers co-write shared files (.claude/settings.json,
        # .codex/config.toml) by key — they must NEVER be grouped, so every one
        # returns None regardless of any _target_rel it may carry internally.
        from crossby.sync.hooks import (
            AntigravityCLIHooksWriter,
            ClaudeHooksWriter,
            CodexHooksWriter,
            CopilotHooksWriter,
            CursorHooksWriter,
        )
        from crossby.sync.mcp import (
            AntigravityCLIMCPWriter,
            ClaudeMCPWriter,
            CodexMCPWriter,
            CopilotMCPWriter,
            CursorMCPWriter,
        )
        from crossby.sync.permissions import ClaudePermissionWriter, CursorPermissionWriter

        merge_writers = [
            ClaudePermissionWriter(),
            CursorPermissionWriter(scope="project"),
            ClaudeMCPWriter(),
            CursorMCPWriter(),
            CopilotMCPWriter(),
            CodexMCPWriter(),
            AntigravityCLIMCPWriter(),
            ClaudeHooksWriter(),
            CursorHooksWriter(),
            CopilotHooksWriter(),
            CodexHooksWriter(),
            AntigravityCLIHooksWriter(),
        ]
        for w in merge_writers:
            assert w.target_path(tmp_path) is None, f"{type(w).__name__} must not be grouped"
