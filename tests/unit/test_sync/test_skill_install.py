"""Tests for crossby-sync skill installation."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import yaml
from typer.testing import CliRunner

from crossby.cli.main import app
from crossby.models.ai import AIToolID
from crossby.sync.base import SyncData
from crossby.sync.skill_install import (
    BUNDLED_SKILLS,
    SKILL_NAME,
    bundled_skill_root,
    install_bundle,
    install_for_tools,
)
from crossby.sync.skills import CursorSkillsWriter
from crossby.sync.skills_provenance import SETUP_MARKER_NAME


class TestBundledSkillRoot:
    def test_bundle_contains_skill_md(self) -> None:
        root = bundled_skill_root()
        assert (root / "SKILL.md").is_file()

    def test_bundle_contains_references(self) -> None:
        root = bundled_skill_root()
        assert (root / "references" / "differences.md").is_file()

    def test_bundle_contains_agents_openai_yaml(self) -> None:
        # Required for the Agent Skills standard layout (and so Codex /
        # similar UIs can render the skill in lists and chips).
        root = bundled_skill_root()
        assert (root / "agents" / "openai.yaml").is_file()

    def test_bundles_have_parseable_frontmatter(self) -> None:
        for name in BUNDLED_SKILLS:
            text = (bundled_skill_root(name) / "SKILL.md").read_text(encoding="utf-8")
            frontmatter = yaml.safe_load(text.split("---", 2)[1])
            assert frontmatter["name"] == name
            assert frontmatter["description"]

    def test_skill_md_carries_metadata_short_description(self) -> None:
        text = (bundled_skill_root() / "SKILL.md").read_text(encoding="utf-8")
        assert "metadata:" in text
        assert "short-description:" in text


class TestInstallBundle:
    def test_creates_when_missing(self, tmp_path: Path) -> None:
        result = install_bundle(tmp_path)
        assert result.action == "created"
        skill_dir = tmp_path / SKILL_NAME
        assert (skill_dir / "SKILL.md").is_file()
        assert (skill_dir / "references" / "differences.md").is_file()
        assert (skill_dir / "agents" / "openai.yaml").is_file()

    def test_skipped_when_byte_for_byte_match(self, tmp_path: Path) -> None:
        install_bundle(tmp_path)
        result = install_bundle(tmp_path)
        assert result.action == "skipped"

    def test_updated_when_existing_differs(self, tmp_path: Path) -> None:
        install_bundle(tmp_path)
        skill_md = tmp_path / SKILL_NAME / "SKILL.md"
        skill_md.write_text("user-edited", encoding="utf-8")
        result = install_bundle(tmp_path)
        assert result.action == "updated"

    def test_does_not_copy_python_init(self, tmp_path: Path) -> None:
        install_bundle(tmp_path)
        skill_dir = tmp_path / SKILL_NAME
        assert not (skill_dir / "__init__.py").exists()
        assert not (skill_dir / "references" / "__init__.py").exists()
        assert not (skill_dir / "agents" / "__init__.py").exists()


class TestInstallForTools:
    def test_installs_per_tool(self, tmp_path: Path) -> None:
        results = install_for_tools(tmp_path, [AIToolID.CLAUDE, AIToolID.CODEX])
        assert len(results) == 2
        assert (tmp_path / ".claude" / "skills" / SKILL_NAME / "SKILL.md").is_file()
        assert (tmp_path / ".agents" / "skills" / SKILL_NAME / "SKILL.md").is_file()

    def test_unknown_tool_skipped(self, tmp_path: Path) -> None:
        # No skills dir for ANTIGRAVITY; the helper should silently skip.
        results = install_for_tools(tmp_path, [AIToolID.ANTIGRAVITY])
        assert results == []


def test_setup_installs_all_skills_without_rewriting_config(tmp_path: Path) -> None:
    config = tmp_path / ".crossby.yml"
    config.write_text("version: 1\n", encoding="utf-8")
    command = ["setup", "--path", str(tmp_path), "--tool", "codex"]
    runner = CliRunner()
    result = runner.invoke(app, command)
    assert result.exit_code == 0, result.output
    assert config.read_text(encoding="utf-8") == "version: 1\n"
    skills = tmp_path / ".agents" / "skills"
    assert {path.name for path in skills.iterdir() if path.is_dir()} == set(BUNDLED_SKILLS)
    assert not (tmp_path / ".claude").exists()

    skill = skills / "crossby-ask" / "SKILL.md"
    skill.write_text("local copy", encoding="utf-8")
    result = runner.invoke(app, command)
    assert result.exit_code == 0, result.output
    assert skill.read_text(encoding="utf-8") == "local copy"

    result = runner.invoke(app, [*command, "--force"])
    assert result.exit_code == 0, result.output
    assert skill.read_bytes() == (bundled_skill_root("crossby-ask") / "SKILL.md").read_bytes()


def test_setup_leaves_user_skill_directories_protected_from_sync(tmp_path: Path) -> None:
    runner = CliRunner()
    command = ["setup", "--path", str(tmp_path)]
    preexisting = tmp_path / ".github" / "skills"
    preexisting.mkdir(parents=True)
    result = runner.invoke(app, command)
    assert result.exit_code == 0, result.output
    assert not (preexisting / SETUP_MARKER_NAME).exists()

    cursor = tmp_path / ".cursor" / "skills"
    source = tmp_path / ".claude" / "skills"
    data = SyncData(skills_source=source.relative_to(tmp_path).as_posix())
    translate = replace(data, skills_strategy="translate", skills_source_tools=(AIToolID.CLAUDE,))
    writer = CursorSkillsWriter()
    assert writer.sync(data, tmp_path, dry_run=True).action != "error"
    assert writer.sync(translate, tmp_path, dry_run=True).action != "error"

    custom = cursor / "user-skill" / "SKILL.md"
    custom.parent.mkdir()
    custom.write_text("local skill", encoding="utf-8")
    assert writer.sync(data, tmp_path, dry_run=True).action == "error"
    assert writer.sync(translate, tmp_path, dry_run=True).action == "error"
    assert custom.read_text(encoding="utf-8") == "local skill"

    custom.unlink()
    custom.parent.rmdir()
    assert writer.sync(translate, tmp_path).action == "updated"
    assert writer.sync(translate, tmp_path, dry_run=True).action == "skipped"
