"""Tests for AI tool class hierarchy and self-registration."""

from __future__ import annotations

import warnings
from pathlib import Path
from unittest.mock import patch

import pytest

from crossby.ai_tools import AbstractAITool
from crossby.ai_tools.base import pick_best_model
from crossby.ai_tools.model_utils import (
    classify_tier_universal,
    has_date_suffix,
)
from crossby.models.ai import AIModel, AIToolID, AIToolType, EffortLevel, ModelTier


class TestSelfRegistration:
    def test_all_tools_registered(self) -> None:
        registered = AbstractAITool.available_tools()
        assert AIToolID.CLAUDE in registered
        assert AIToolID.COPILOT in registered
        assert AIToolID.CODEX in registered
        assert AIToolID.ANTIGRAVITY in registered
        assert AIToolID.ANTIGRAVITY_CLI in registered
        assert AIToolID.OPENCODE in registered
        assert AIToolID.CURSOR in registered

    def test_get_adapter(self) -> None:
        adapter = AbstractAITool.get("claude")
        assert adapter.capabilities().tool_id == AIToolID.CLAUDE
        assert adapter.capabilities().binary == "claude"

    def test_get_unknown_raises(self) -> None:
        with pytest.raises(ValueError):
            AbstractAITool.get("nonexistent")


class TestCapabilities:
    def test_claude_capabilities(self) -> None:
        caps = AbstractAITool.get("claude").capabilities()
        assert caps.tool_type == AIToolType.TERMINAL
        assert caps.supports_model_flag is True
        assert caps.model_flag == "--model"
        assert caps.headless_flag == "--print"
        assert caps.supports_headless is True
        assert caps.supports_initial_message is True
        assert caps.blocks_until_exit is True

    def test_copilot_capabilities(self) -> None:
        caps = AbstractAITool.get("copilot").capabilities()
        assert caps.binary == "copilot"
        assert caps.headless_flag == "--prompt"

    def test_antigravity_cli_capabilities(self) -> None:
        caps = AbstractAITool.get("antigravity-cli").capabilities()
        assert caps.binary == "agy"
        assert caps.supports_headless is True
        assert caps.headless_flag == "--print"
        assert caps.supports_resume is True

    def test_antigravity_capabilities(self) -> None:
        # The IDE is a GUI launcher (same shape as VS Code), distinct from the
        # Antigravity CLI (agy). Display name must read unambiguously as the IDE.
        caps = AbstractAITool.get("antigravity").capabilities()
        assert caps.binary == "antigravity"
        assert caps.display_name == "Antigravity IDE"
        assert caps.tool_type == AIToolType.GUI
        assert caps.supports_model_flag is False
        assert caps.supports_initial_message is False
        assert caps.blocks_until_exit is False

    def test_vscode_capabilities(self) -> None:
        caps = AbstractAITool.get("vscode").capabilities()
        assert caps.tool_type == AIToolType.GUI
        assert caps.supports_initial_message is False
        assert caps.blocks_until_exit is False

    def test_codex_capabilities(self) -> None:
        caps = AbstractAITool.get("codex").capabilities()
        assert caps.binary == "codex"
        assert caps.headless_flag == "exec"
        assert caps.supports_headless is True

    def test_opencode_capabilities(self) -> None:
        caps = AbstractAITool.get("opencode").capabilities()
        assert caps.binary == "opencode"
        assert caps.tool_type == AIToolType.TERMINAL
        assert caps.supports_model_flag is True
        assert caps.model_flag == "--model"
        assert caps.headless_flag == "run"
        assert caps.supports_headless is True

    def test_cursor_capabilities(self) -> None:
        caps = AbstractAITool.get("cursor").capabilities()
        assert caps.binary == "agent"
        assert caps.tool_type == AIToolType.TERMINAL
        assert caps.supports_model_flag is True
        assert caps.model_flag == "--model"
        assert caps.headless_flag == "--print"
        assert caps.supports_headless is True
        assert caps.supports_initial_message is True
        assert caps.blocks_until_exit is True

    def test_supported_efforts_defaults_to_all_levels(self) -> None:
        # A tool that doesn't narrow effort offers every EffortLevel.
        caps = AbstractAITool.get("claude").capabilities()
        assert caps.supported_efforts == tuple(EffortLevel)

    def test_antigravity_cli_narrows_supported_efforts(self) -> None:
        caps = AbstractAITool.get("antigravity-cli").capabilities()
        assert caps.supported_efforts == (
            EffortLevel.LOW,
            EffortLevel.MEDIUM,
            EffortLevel.HIGH,
            EffortLevel.XHIGH,
        )


class TestUpdateCommand:
    """Exact ``update_command`` per adapter — the static, verified tuples.

    A wrong tuple ships a guaranteed-failing updater, so assert the precise
    value (not merely "is not None") for the terminal tools and ``None`` for the
    GUI tools that self-update through their IDE.
    """

    @pytest.mark.parametrize(
        ("tool_id", "expected"),
        [
            ("claude", ("claude", "update")),
            ("codex", ("codex", "update")),
            ("cursor", ("agent", "update")),
            ("copilot", ("copilot", "update")),
            ("antigravity-cli", ("agy", "update")),
            ("opencode", ("opencode", "upgrade")),
        ],
    )
    def test_terminal_tools_declare_exact_command(
        self, tool_id: str, expected: tuple[str, ...]
    ) -> None:
        caps = AbstractAITool.get(tool_id).capabilities()
        assert caps.update_command == expected

    @pytest.mark.parametrize("tool_id", ["antigravity", "vscode"])
    def test_gui_tools_have_no_update_command(self, tool_id: str) -> None:
        # GUI adapters self-update through their IDE and must be excluded.
        caps = AbstractAITool.get(tool_id).capabilities()
        assert caps.update_command is None

    def test_update_command_is_hashable_tuple(self) -> None:
        # A tuple (not a list) keeps the frozen capability model hashable.
        caps = AbstractAITool.get("claude").capabilities()
        assert isinstance(caps.update_command, tuple)
        hash(caps)  # must not raise


class TestModelCompatibility:
    def test_claude_accepts_claude_models(self) -> None:
        adapter = AbstractAITool.get("claude")
        assert adapter.is_model_compatible("claude-haiku-4-5") is True
        assert adapter.is_model_compatible("claude-opus-4-6") is True

    def test_claude_rejects_non_claude(self) -> None:
        adapter = AbstractAITool.get("claude")
        assert adapter.is_model_compatible("gpt-4") is False
        assert adapter.is_model_compatible("gemini-pro") is False

    def test_copilot_accepts_all(self) -> None:
        adapter = AbstractAITool.get("copilot")
        assert adapter.is_model_compatible("anything") is True

    def test_antigravity_cli_accepts_all(self) -> None:
        adapter = AbstractAITool.get("antigravity-cli")
        assert adapter.is_model_compatible("gemini-3.6-flash-high") is True
        assert adapter.is_model_compatible("claude-sonnet-4-6") is True

    def test_codex_accepts_codex_gpt_o(self) -> None:
        adapter = AbstractAITool.get("codex")
        assert adapter.is_model_compatible("codex-mini-latest") is True
        assert adapter.is_model_compatible("gpt-4o") is True
        assert adapter.is_model_compatible("o3") is True
        assert adapter.is_model_compatible("claude-opus") is False

    @pytest.mark.parametrize(
        "model",
        [
            "gpt-5.6-luna",
            "gpt-5.6-sol",
            "gpt-5.6-terra",
            "gpt-6-astra",
            "gpt-6-luna",
            "gpt-6-sol",
            "gpt-6.1-sol",
            "gpt-6.1-terra",
            "gpt-6.2-astra",
            "gpt-6.2-sol",
            "gpt-6.3-astra",
        ],
    )
    def test_codex_accepts_gpt_5_6(self, model: str) -> None:
        """The gpt-5.6 family (luna/sol/terra) is codex-native — Issue #112."""
        adapter = AbstractAITool.get("codex")
        assert adapter.is_model_compatible(model) is True

    def test_opencode_accepts_all(self) -> None:
        adapter = AbstractAITool.get("opencode")
        # opencode supports 75+ providers — accepts any model ID
        assert adapter.is_model_compatible("anthropic/claude-sonnet-4") is True
        assert adapter.is_model_compatible("openai/gpt-4o") is True
        assert adapter.is_model_compatible("google/gemini-2.0-flash") is True

    def test_cursor_accepts_all(self) -> None:
        adapter = AbstractAITool.get("cursor")
        assert adapter.is_model_compatible("opus-4.6") is True
        assert adapter.is_model_compatible("sonnet-4.6") is True
        assert adapter.is_model_compatible("gpt-5.3-codex") is True
        assert adapter.is_model_compatible("anything") is True


class TestBuildLaunchCommand:
    def test_basic(self) -> None:
        adapter = AbstractAITool.get("claude")
        cmd = adapter.build_launch_command()
        assert cmd == ["claude"]

    def test_with_model(self) -> None:
        adapter = AbstractAITool.get("claude")
        cmd = adapter.build_launch_command(model="claude-opus-4-6")
        assert cmd == ["claude", "--model", "claude-opus-4-6"]

    def test_with_prompt(self) -> None:
        adapter = AbstractAITool.get("claude")
        cmd = adapter.build_launch_command(prompt="Do something")
        assert "--print" in cmd
        assert "Do something" in cmd

    def test_no_model_flag_tool(self) -> None:
        adapter = AbstractAITool.get("antigravity")
        cmd = adapter.build_launch_command(model="some-model")
        # Antigravity doesn't support --model
        assert "--model" not in cmd

    def test_copilot_normalizes_model_in_launch_command(self) -> None:
        """Copilot must receive dotted model format (claude-sonnet-4.6 not claude-sonnet-4-6)."""
        adapter = AbstractAITool.get("copilot")
        cmd = adapter.build_launch_command(model="claude-sonnet-4-6")
        assert cmd == ["copilot", "--model", "claude-sonnet-4.6"]

    def test_opencode_with_provider_slash_model(self) -> None:
        """opencode accepts provider/model format as-is."""
        adapter = AbstractAITool.get("opencode")
        cmd = adapter.build_launch_command(model="anthropic/claude-sonnet-4")
        assert cmd == ["opencode", "--model", "anthropic/claude-sonnet-4"]

    def test_opencode_headless_with_prompt(self) -> None:
        """opencode headless uses run arg."""
        adapter = AbstractAITool.get("opencode")
        cmd = adapter.build_launch_command(model="anthropic/claude-haiku-4-5", prompt="Fix the bug")
        assert cmd == [
            "opencode",
            "--model",
            "anthropic/claude-haiku-4-5",
            "run",
            "Fix the bug",
        ]

    def test_codex_headless_with_prompt(self) -> None:
        """codex headless uses exec subcommand."""
        adapter = AbstractAITool.get("codex")
        cmd = adapter.build_launch_command(model="codex-mini-latest", prompt="Review code")
        assert cmd == [
            "codex",
            "--model",
            "codex-mini-latest",
            "exec",
            "Review code",
        ]

    def test_cursor_basic_launch(self) -> None:
        adapter = AbstractAITool.get("cursor")
        cmd = adapter.build_launch_command(model="opus-4.6")
        assert cmd == ["agent", "--model", "opus-4.6", "--sandbox", "enabled"]

    def test_cursor_with_initial_message(self) -> None:
        adapter = AbstractAITool.get("cursor")
        cmd = adapter.build_launch_command(initial_message="Implement feature X")
        assert cmd == ["agent", "Implement feature X", "--sandbox", "enabled"]

    def test_cursor_plan_mode_launch(self) -> None:
        """Cursor plan mode uses --mode plan."""
        adapter = AbstractAITool.get("cursor")
        with patch("crossby.utils.versioning.detect_binary_version", return_value=(2026, 9, 2)):
            cmd = adapter.build_launch_command(
                model="sonnet-4.6",
                initial_message="Do stuff",
                plan_mode=True,
            )
        assert cmd == [
            "agent",
            "Do stuff",
            "--model",
            "sonnet-4.6",
            "--mode",
            "plan",
            "--sandbox",
            "enabled",
        ]

    def test_cursor_model_passthrough(self) -> None:
        """Cursor uses its own model namespace — IDs pass through unchanged."""
        adapter = AbstractAITool.get("cursor")
        cmd = adapter.build_launch_command(model="gpt-5.3-codex")
        assert cmd == ["agent", "--model", "gpt-5.3-codex", "--sandbox", "enabled"]

    @pytest.mark.parametrize(
        ("tool_id", "model"),
        [
            ("claude", "claude-opus-4-6"),
            ("copilot", "gpt-5.1"),
            ("codex", "gpt-5.1"),
            ("opencode", "anthropic/claude-sonnet-4"),
            ("cursor", "opus-4.6"),
            # A bare model for antigravity-cli: a Gemini base would legitimately
            # bake a default effort; a non-Gemini model must stay untouched.
            ("antigravity-cli", "gpt-oss-120b"),
        ],
    )
    def test_effort_none_leaves_model_unchanged(self, tool_id: str, model: str) -> None:
        # build_launch_command now resolves effort for every model; effort=None
        # must be a no-op (no -thinking / -effort suffix added) for every adapter.
        adapter = AbstractAITool.get(tool_id)
        cmd = adapter.build_launch_command(model=model, effort=None)
        assert cmd[cmd.index("--model") + 1] == model


class TestDateSuffix:
    def test_with_date(self) -> None:
        assert has_date_suffix("claude-haiku-4-5-20251001") is True

    def test_without_date(self) -> None:
        assert has_date_suffix("claude-haiku-4-5") is False
        assert has_date_suffix("gemini-2.0-flash") is False


class TestPickBestModel:
    def test_prefer_alias(self) -> None:
        models = [
            AIModel(id="claude-haiku-4-5-20251001", is_alias=False),
            AIModel(id="claude-haiku-4-5", is_alias=True),
        ]
        best = pick_best_model(models)
        assert best is not None
        assert best.id == "claude-haiku-4-5"

    def test_fallback_to_sorted(self) -> None:
        models = [
            AIModel(id="claude-haiku-4-5-20240101", is_alias=False),
            AIModel(id="claude-haiku-4-5-20251001", is_alias=False),
        ]
        best = pick_best_model(models)
        assert best is not None
        assert best.id == "claude-haiku-4-5-20251001"

    def test_empty_list(self) -> None:
        assert pick_best_model([]) is None


class TestClassifyTierUniversal:
    """Test the universal tier classifier used for scraped/probed models."""

    def test_fast_tier_keywords(self) -> None:
        assert classify_tier_universal("claude-haiku-4-5") == ModelTier.FAST
        assert classify_tier_universal("gemini-2.0-flash") == ModelTier.FAST
        assert classify_tier_universal("codex-mini-latest") == ModelTier.FAST
        assert classify_tier_universal("muse-ember-1.1") == ModelTier.FAST

    def test_powerful_tier_keywords(self) -> None:
        assert classify_tier_universal("claude-opus-4-6") == ModelTier.POWERFUL
        assert classify_tier_universal("claude-opus-5") == ModelTier.POWERFUL
        assert classify_tier_universal("claude-fable-5-1") == ModelTier.POWERFUL
        assert classify_tier_universal("gemini-2.5-pro") == ModelTier.POWERFUL
        assert classify_tier_universal("gemini-4-argon") == ModelTier.POWERFUL
        assert classify_tier_universal("gemini-4-argon-low") == ModelTier.POWERFUL
        assert classify_tier_universal("gemini-ultra") == ModelTier.POWERFUL
        assert classify_tier_universal("gpt-5.4") == ModelTier.POWERFUL
        assert classify_tier_universal("muse-wonder-1.0-low") == ModelTier.POWERFUL

    def test_balanced_tier_sonnet(self) -> None:
        assert classify_tier_universal("claude-sonnet-4-6") == ModelTier.BALANCED

    def test_unrecognized_defaults_to_balanced(self) -> None:
        assert classify_tier_universal("gpt-4o") == ModelTier.BALANCED
        assert classify_tier_universal("some-unknown-model") == ModelTier.BALANCED
        assert classify_tier_universal("november-1.1") == ModelTier.BALANCED

    @pytest.mark.parametrize(
        ("model", "expected"),
        [
            ("gpt-5.6-luna", ModelTier.FAST),
            ("gpt-5.6-terra", ModelTier.BALANCED),
            ("gpt-5.6-sol", ModelTier.POWERFUL),
        ],
    )
    def test_codex_gpt_5_6_uses_documented_family_roles(
        self, model: str, expected: ModelTier
    ) -> None:
        assert classify_tier_universal(model) == expected

    @pytest.mark.parametrize(
        ("model", "expected"),
        [
            ("gpt-6-luna", ModelTier.FAST),
            ("gpt-6-sol", ModelTier.POWERFUL),
            ("gpt-6-astra", ModelTier.POWERFUL),
            ("openai/gpt-6-astra", ModelTier.POWERFUL),
            ("gpt-6.1-sol", ModelTier.POWERFUL),
            ("openai/gpt-6.1-sol-ultrafast", ModelTier.POWERFUL),
            ("gpt-6.1-terra", ModelTier.BALANCED),
            ("openai/gpt-6.1-terra-fast", ModelTier.BALANCED),
            ("gpt-6.2-astra", ModelTier.POWERFUL),
            ("openai/gpt-6.2-astra-ultrafast", ModelTier.POWERFUL),
            ("gpt-6.2-sol", ModelTier.POWERFUL),
            ("openai/gpt-6.2-sol-ultrafast", ModelTier.POWERFUL),
            ("gpt-6.3-astra", ModelTier.POWERFUL),
            ("openai/gpt-6.3-astra-fast", ModelTier.POWERFUL),
            ("gemini-4-carbon", ModelTier.POWERFUL),
            ("gemini-4-carbon-high", ModelTier.POWERFUL),
            ("google/gemini-4-carbon", ModelTier.POWERFUL),
            ("gemini-4-hydrogen", ModelTier.FAST),
            ("gemini-4-hydrogen-xhigh", ModelTier.FAST),
            ("google/gemini-4-hydrogen", ModelTier.FAST),
            ("gemini-4-neon", ModelTier.BALANCED),
            ("gemini-4-neon-xhigh", ModelTier.BALANCED),
            ("google/gemini-4-neon", ModelTier.BALANCED),
            ("gemini-pro-orchestrator-neon", ModelTier.POWERFUL),
            ("gemini-pro-orchestrator-g1-pro", ModelTier.POWERFUL),
        ],
    )
    def test_codex_gpt_6_uses_documented_family_roles(
        self, model: str, expected: ModelTier
    ) -> None:
        """Astra is OpenAI's most capable GPT-6 model, so it must not fall
        through to the BALANCED default like an unrecognized ID would."""
        assert classify_tier_universal(model) == expected


class TestTrustedDirsArgs:
    """Test trusted directory CLI arguments per tool."""

    def test_claude_add_dir(self) -> None:
        adapter = AbstractAITool.get("claude")
        assert adapter.trusted_dirs_args(["/tmp"]) == ["--add-dir", "/tmp"]

    def test_cursor_no_per_dir_trust(self) -> None:
        """Cursor has no per-directory trust flag — returns empty."""
        adapter = AbstractAITool.get("cursor")
        assert adapter.trusted_dirs_args(["/tmp", "/work"]) == []


class TestPlanModeArgs:
    """Test native plan mode CLI arguments per tool."""

    def test_claude_plan_mode(self) -> None:
        adapter = AbstractAITool.get("claude")
        assert adapter.plan_mode_args() == ["--permission-mode", "plan"]

    def test_antigravity_cli_plan_mode(self) -> None:
        adapter = AbstractAITool.get("antigravity-cli")
        assert adapter.plan_mode_args() == ["--mode", "plan"]

    def test_copilot_plan_mode(self) -> None:
        adapter = AbstractAITool.get("copilot")
        assert adapter.plan_mode_args() == ["--plan"]

    def test_codex_terminal_plan_mode(self) -> None:
        adapter = AbstractAITool.get("codex")
        assert adapter.plan_mode_args() == ["--no-alt-screen"]

    def test_opencode_plan_mode(self) -> None:
        adapter = AbstractAITool.get("opencode")
        assert adapter.plan_mode_args() == ["--agent", "plan"]

    def test_cursor_plan_mode(self) -> None:
        adapter = AbstractAITool.get("cursor")
        assert adapter.plan_mode_args() == ["--mode", "plan"]

    def test_plan_mode_in_launch_command(self) -> None:
        adapter = AbstractAITool.get("claude")
        with patch("crossby.utils.versioning.detect_binary_version", return_value=(2, 1, 263)):
            cmd = adapter.build_launch_command(plan_mode=True)
        assert "--permission-mode" in cmd
        assert "plan" in cmd

    def test_no_plan_mode_in_launch_command(self) -> None:
        adapter = AbstractAITool.get("claude")
        cmd = adapter.build_launch_command(plan_mode=False)
        assert "--approval-mode" not in cmd


class TestAntigravityIDELaunch:
    """The IDE is a GUI launcher that overrides launch() (never reaches
    build_launch_command()); it opens the workspace by path, like VS Code."""

    def test_launch_opens_workspace_by_path(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import crossby.ai_tools.antigravity as antigravity_mod

        captured: dict[str, object] = {}

        def fake_run(cmd: list[str], transcript_path: Path | None, cwd: Path) -> int:
            captured["cmd"] = cmd
            captured["cwd"] = cwd
            return 0

        monkeypatch.setattr(antigravity_mod, "run_with_transcript", fake_run)
        adapter = AbstractAITool.get("antigravity")
        rc = adapter.launch(tmp_path)

        assert rc == 0
        assert captured["cmd"] == ["antigravity", str(tmp_path)]
        assert captured["cwd"] == tmp_path


class TestNormalizeModelFormat:
    """Test model ID format normalization per tool."""

    def test_claude_dotted_to_dashed(self) -> None:
        adapter = AbstractAITool.get("claude")
        assert adapter.normalize_model_format("claude-haiku-4.5") == "claude-haiku-4-5"
        assert adapter.normalize_model_format("claude-sonnet-4.6") == "claude-sonnet-4-6"

    def test_claude_already_dashed(self) -> None:
        adapter = AbstractAITool.get("claude")
        assert adapter.normalize_model_format("claude-haiku-4-5") == "claude-haiku-4-5"

    def test_claude_non_claude_passthrough(self) -> None:
        adapter = AbstractAITool.get("claude")
        assert adapter.normalize_model_format("gpt-4o") == "gpt-4o"

    def test_copilot_dashed_to_dotted(self) -> None:
        adapter = AbstractAITool.get("copilot")
        assert adapter.normalize_model_format("claude-haiku-4-5") == "claude-haiku-4.5"
        assert adapter.normalize_model_format("claude-sonnet-4-6") == "claude-sonnet-4.6"

    def test_copilot_already_dotted(self) -> None:
        adapter = AbstractAITool.get("copilot")
        assert adapter.normalize_model_format("claude-haiku-4.5") == "claude-haiku-4.5"

    def test_copilot_non_claude_passthrough(self) -> None:
        adapter = AbstractAITool.get("copilot")
        assert adapter.normalize_model_format("gpt-4o") == "gpt-4o"

    def test_antigravity_cli_passthrough(self) -> None:
        adapter = AbstractAITool.get("antigravity-cli")
        assert adapter.normalize_model_format("gemini-3.6-flash-high") == "gemini-3.6-flash-high"

    def test_opencode_passthrough(self) -> None:
        """opencode passes provider/model IDs through unchanged."""
        adapter = AbstractAITool.get("opencode")
        assert (
            adapter.normalize_model_format("anthropic/claude-sonnet-4")
            == "anthropic/claude-sonnet-4"
        )
        assert adapter.normalize_model_format("openai/gpt-4o") == "openai/gpt-4o"

    def test_cursor_passthrough(self) -> None:
        """Cursor uses its own model namespace — no normalization needed."""
        adapter = AbstractAITool.get("cursor")
        assert adapter.normalize_model_format("sonnet-4.6") == "sonnet-4.6"
        assert adapter.normalize_model_format("opus-4.6") == "opus-4.6"
        assert adapter.normalize_model_format("gpt-5.3-codex") == "gpt-5.3-codex"


class TestCrossProviderModelTranslation:
    """build_launch_command translates cross-provider model ids when the
    target tool wouldn't accept the source family natively."""

    def test_claude_model_translated_for_codex(self) -> None:
        adapter = AbstractAITool.get("codex")
        with pytest.warns(UserWarning, match="Translating model"):
            cmd = adapter.build_launch_command(model="claude-sonnet-4.6")
        assert "--model" in cmd
        idx = cmd.index("--model")
        # Sonnet maps to gpt-6-luna per family mapping.
        assert cmd[idx + 1] == "gpt-6-luna"

    def test_claude_opus_to_codex(self) -> None:
        adapter = AbstractAITool.get("codex")
        with pytest.warns(UserWarning, match="Translating model"):
            cmd = adapter.build_launch_command(model="claude-opus-4.6")
        idx = cmd.index("--model")
        assert cmd[idx + 1] == "gpt-6-sol"

    def test_effort_biased_when_translating_to_codex(self) -> None:
        from crossby.models.ai import EffortLevel

        adapter = AbstractAITool.get("codex")
        # Sonnet HIGH should bump to XHIGH on the Codex side per family
        # bias. The bumped value flows through to the model_reasoning_effort
        # config arg.
        with pytest.warns(UserWarning, match=r"effort high → xhigh"):
            cmd = adapter.build_launch_command(
                model="claude-sonnet-4.6",
                effort=EffortLevel.HIGH,
            )
        joined = " ".join(cmd)
        assert "xhigh" in joined

    def test_codex_model_translated_for_claude(self) -> None:
        adapter = AbstractAITool.get("claude")
        with pytest.warns(UserWarning, match="Translating model"):
            cmd = adapter.build_launch_command(model="gpt-6-sol")
        idx = cmd.index("--model")
        # gpt-6-sol reverse-maps to claude-opus-5.6, which
        # normalize_model_format dashes for the Claude CLI.
        assert cmd[idx + 1] == "claude-opus-5-6"

    @pytest.mark.parametrize(
        ("model", "cli_id"),
        [
            ("claude-haiku-4.5", "claude-haiku-4-5"),
            ("claude-sonnet-5.6", "claude-sonnet-5-6"),
            ("claude-opus-5.6", "claude-opus-5-6"),
        ],
    )
    def test_native_model_not_translated(self, model: str, cli_id: str) -> None:
        # Claude → Claude with a native id should not warn.
        adapter = AbstractAITool.get("claude")
        with warnings.catch_warnings():
            warnings.simplefilter("error")  # any warning becomes an exception
            cmd = adapter.build_launch_command(model=model)
        assert cmd[cmd.index("--model") + 1] == cli_id
        assert adapter.standardize_model_id(cli_id) == model

    @pytest.mark.parametrize("model", ["gpt-5.6-luna", "gpt-5.6-sol", "gpt-5.6-terra"])
    def test_codex_gpt_5_6_launches_unchanged_with_effort(self, model: str) -> None:
        """A codex-native gpt-5.6 model launches through CodexAdapter with the
        bare id preserved and effort applied via ``-c model_reasoning_effort``,
        with no cross-provider translation warning — Issue #112."""
        from crossby.models.ai import EffortLevel

        adapter = AbstractAITool.get("codex")
        with warnings.catch_warnings():
            warnings.simplefilter("error")  # any warning (incl. translation) becomes an error
            cmd = adapter.build_launch_command(model=model, effort=EffortLevel.HIGH)
        idx = cmd.index("--model")
        assert cmd[idx + 1] == model  # bare id, no effort suffix, not translated
        assert "-c" in cmd
        assert 'model_reasoning_effort="high"' in cmd

    def test_passthrough_for_arbitrary_accepting_tool(self) -> None:
        # Cursor / Copilot / OpenCode accept arbitrary model ids — no
        # translation, no warning.
        adapter = AbstractAITool.get("cursor")
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            cmd = adapter.build_launch_command(model="claude-sonnet-4.6")
        idx = cmd.index("--model")
        assert cmd[idx + 1] == "claude-sonnet-4.6"

    def test_unknown_model_for_codex_passes_through(self) -> None:
        # A model id that isn't on either provider's family mapping passes
        # through untranslated and the tool's native rejection takes over.
        adapter = AbstractAITool.get("codex")
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            cmd = adapter.build_launch_command(model="o1-mini")
        idx = cmd.index("--model")
        assert cmd[idx + 1] == "o1-mini"
