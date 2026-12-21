"""Tests for the static model registry and adapter get_models() behavior."""

import pytest

from crossby.ai_tools import AbstractAITool
from crossby.data import MODELS, get_models_for_tool
from crossby.models.ai import AIToolID, ModelTier


class TestModelRegistry:
    def test_get_models_for_tool_returns_list(self) -> None:
        """get_models_for_tool should return lists of strings for known tools."""
        claude_models = get_models_for_tool("claude")
        assert isinstance(claude_models, list)
        assert len(claude_models) > 0
        assert "claude-haiku-4.5" in claude_models

    def test_get_models_for_tool_unknown_returns_empty(self) -> None:
        """get_models_for_tool should return empty list for unknown tool."""
        assert get_models_for_tool("unknown-tool") == []

    def test_registry_contains_no_meta_keys(self) -> None:
        """The loaded MODELS dict should not contain _note or other _ keys."""
        for key in MODELS:
            assert not key.startswith("_")

    def test_claude_registry_includes_current_models(self) -> None:
        """The Claude catalog tracks the current generation (WADE #309 port)."""
        claude_models = get_models_for_tool("claude")
        for model in (
            "claude-haiku-5.5",
            "claude-sonnet-5",
            "claude-sonnet-5.5",
            "claude-opus-4.8",
            "claude-opus-5",
            "claude-opus-5.5",
            "claude-opus-5.6",
            "claude-sonnet-5.6",
            "claude-fable-5",
            "claude-fable-5.1",
        ):
            assert model in claude_models

    @pytest.mark.parametrize(
        "model",
        [
            "cursor-grok-4.6-high",
            "cursor-grok-4.6-high-fast",
            "cursor-grok-4.6-low",
            "cursor-grok-4.6-low-fast",
            "cursor-grok-4.6-medium",
            "cursor-grok-4.6-medium-fast",
            "cursor-grok-4.6-xhigh",
            "cursor-grok-4.6-xhigh-fast",
            "gemini-3.7-flash-high",
            "gemini-3.7-flash-low",
            "gemini-3.7-flash-medium",
            "gemini-3.8-flash-high",
            "gemini-3.8-flash-low",
            "gemini-3.8-flash-medium",
            "gemini-4-hydrogen-low",
            "gemini-4-hydrogen-medium",
            "gemini-4-hydrogen-high",
            "gemini-4-hydrogen-xhigh",
            "gemini-4-neon-low",
            "gemini-4-neon-medium",
            "gemini-4-neon-high",
            "gemini-4-neon-xhigh",
            "kimi-k3-high",
            "kimi-k3-low",
            "kimi-k3-max",
            "grok-4.7-high",
            "grok-4.7-xhigh-fast",
            "muse-spark-1.3-minimal",
            "muse-spark-1.3-max",
            "muse-wonder-1.0-minimal",
            "muse-wonder-1.0-max",
        ],
    )
    def test_cursor_registry_includes_live_cli_models(self, model: str) -> None:
        assert model in get_models_for_tool("cursor")

    def test_cursor_registry_includes_all_opus_5_5_variants(self) -> None:
        # Exactly what a logged-in `agent --list-models` reports: every effort
        # level with a -fast twin, and no -thinking variants.
        efforts = ("low", "medium", "high", "xhigh", "max")
        expected = {e for effort in efforts for e in (effort, f"{effort}-fast")}
        assert {
            model.removeprefix("claude-opus-5-5-")
            for model in get_models_for_tool("cursor")
            if model.startswith("claude-opus-5-5-")
        } == expected

    @pytest.mark.parametrize(
        ("family", "suffixes"),
        [
            # Sonnet 5.5 ships every effort, with no -fast or -thinking twin.
            ("claude-sonnet-5-5", {"low", "medium", "high", "xhigh", "max"}),
            # Haiku 5.5 ships every effort both with and without thinking.
            (
                "claude-haiku-5-5",
                {
                    *("low", "medium", "high", "xhigh", "max"),
                    *(f"thinking-{e}" for e in ("low", "medium", "high", "xhigh", "max")),
                },
            ),
        ],
    )
    def test_cursor_registry_includes_all_claude_5_5_variants(
        self, family: str, suffixes: set[str]
    ) -> None:
        assert {
            model.removeprefix(f"{family}-")
            for model in get_models_for_tool("cursor")
            if model.startswith(f"{family}-")
        } == suffixes

    def test_cursor_registry_includes_all_fable_5_1_variants(self) -> None:
        suffixes = {
            "high",
            "low",
            "max",
            "medium",
            "thinking-high",
            "thinking-low",
            "thinking-max",
            "thinking-medium",
            "thinking-xhigh",
            "xhigh",
        }
        assert {
            model.removeprefix("claude-fable-5-1-")
            for model in get_models_for_tool("cursor")
            if model.startswith("claude-fable-5-1-")
        } == suffixes

    @pytest.mark.parametrize(
        "model",
        [
            "gemini-4-carbon",
            "gemini-helium",
            "gpt-6-sol",
            "kimi-k3.1-pro",
        ],
    )
    def test_copilot_registry_includes_current_cli_models(self, model: str) -> None:
        assert model in get_models_for_tool("copilot")

    @pytest.mark.parametrize(
        "model",
        [
            "github-copilot/grok-4.5",
            "google/antigravity-claude-opus-4-6-thinking",
            "google/antigravity-claude-sonnet-4-6",
            "google/gemini-3.8-flash",
            "google/gemini-4-carbon",
            "google/gemini-4-hydrogen",
            "google/gemini-4-neon",
            "google/gemini-helium",
            "google/gemini-embedding-001",
            "google/gemini-3.1-flash-live-preview",
            "opencode/flint-v1.1-free",
            "opencode/muse-ember-1.1-free",
            "opencode/subq-savant-1.4-free",
            "opencode/deepseek-v4.1-flash-free",
            "opencode/hy4-flash-free",
            "opencode/mimo-v2.6-flash-free",
            "opencode/nemotron-3.5-lightning-free",
            "opencode/nemotron-3.5-super-vl-free",
            "github-copilot/claude-opus-5.5",
            "github-copilot/gpt-6-astra",
            "openai/gpt-6-astra",
            "openai/gpt-6-luna",
            "openai/gpt-6-luna-healthcare",
            "openai/gpt-6-astra-fast",
            "openai/gpt-6-luna-fast",
            "openai/gpt-6-sol-fast",
            "openai/gpt-6-sol",
            "github-copilot/gpt-6.1-sol",
            "openai/gpt-6.1-sol",
            "openai/gpt-6.1-sol-fast",
            "openai/gpt-6.1-sol-ultrafast",
            "openai/gpt-6.2-astra",
            "openai/gpt-6.2-astra-ultrafast",
            "openai/gpt-6.2-sol",
            "openai/gpt-6.2-sol-ultrafast",
            "openai/gpt-6.3-astra",
            "openai/gpt-6.3-astra-fast",
            "openai/gpt-6-astra-healthcare",
            "openai/gpt-6-astra-healthcare-fast",
            "openai/gpt-6.1-sol-healthcare",
            "openai/gpt-6.1-sol-healthcare-fast",
            "openai/gpt-6.2-astra-healthcare",
            "openai/gpt-6.2-astra-healthcare-fast",
            "openai/gpt-6.2-sol-healthcare",
            "openai/gpt-6.2-sol-healthcare-fast",
            "openai/gpt-6-astra-ultrafast",
            "openai/gpt-5.4-flex",
            "openai/gpt-5.4-mini-flex",
            "github-copilot/claude-haiku-5.5",
            "github-copilot/claude-sonnet-5.5",
        ],
    )
    def test_opencode_registry_includes_live_cli_models(self, model: str) -> None:
        assert model in get_models_for_tool("opencode")

    def test_opencode_provider_models_keep_native_ids_and_tiers(self) -> None:
        # OpenCode's CLI only lists models for connected providers. These IDs
        # also appear in the provider catalog at models.dev.
        adapter = AbstractAITool.get(AIToolID.OPENCODE)
        tiers = {m.id: m.tier for m in adapter.get_models()}
        for provider in ("anthropic", "opencode"):
            assert tiers[f"{provider}/claude-opus-5-6"] == ModelTier.POWERFUL
            assert tiers[f"{provider}/claude-sonnet-5-6"] == ModelTier.BALANCED
        assert tiers["github-copilot/gemini-helium"] == ModelTier.BALANCED
        assert tiers["opencode/gemini-helium"] == ModelTier.BALANCED
        assert tiers["opencode/glm-5.3-fast"] == ModelTier.BALANCED
        assert tiers["opencode/kimi-k3.1-pro-fast"] == ModelTier.POWERFUL
        assert tiers["opencode/muse-ember-1.1"] == ModelTier.FAST
        assert tiers["opencode/muse-ember-1.1-free"] == ModelTier.FAST

    def test_codex_gpt_5_6_subset_is_exactly_luna(self) -> None:
        """Only GPT-5.6 Luna remains: Codex retired GPT-5.6 Sol and Terra on
        2026-12-02, and no gpt-5.6-codex* variant slipped in."""
        codex_5_6 = {m for m in get_models_for_tool("codex") if m.startswith("gpt-5.6")}
        assert codex_5_6 == {"gpt-5.6-luna"}

    def test_codex_gpt_6_catalog_includes_6_1_through_6_3(self) -> None:
        """GPT-6 ships as Astra, Sol, and Luna; GPT-6.1 adds Sol and Terra;
        GPT-6.2 adds Astra and Sol; GPT-6.3 adds Astra."""
        codex_6 = {m for m in get_models_for_tool("codex") if m.startswith("gpt-6")}
        assert codex_6 == {
            "gpt-6-astra",
            "gpt-6-luna",
            "gpt-6-sol",
            "gpt-6.1-sol",
            "gpt-6.1-terra",
            "gpt-6.2-astra",
            "gpt-6.2-sol",
            "gpt-6.3-astra",
        }

    @pytest.mark.parametrize(
        "model",
        [
            "claude-haiku-5.5",
            "claude-sonnet-5.5",
            "claude-opus-5.5",
            "claude-fable-5.2",
            "gemini-4-carbon",
            "gemini-4-hydrogen",
            "gemini-4-neon",
            "gemini-helium",
            "gpt-6-astra",
            "gpt-6-luna",
            "gpt-6-sol",
            "gpt-6.1-sol",
            "gpt-6.2-astra",
            "gpt-6.2-sol",
            "gpt-6.3-astra",
            "mai-code-2",
            "mai-code-2-flash",
        ],
    )
    def test_copilot_registry_includes_new_generation(self, model: str) -> None:
        assert model in get_models_for_tool("copilot")

    @pytest.mark.parametrize(
        "model",
        [
            "claude-opus-5-5",
            "claude-sonnet-5-5",
            "gemini-4-carbon",
            "gemini-4-hydrogen",
            "gemini-4-neon",
            "gemini-pro-orchestrator",
            "gemini-pro-orchestrator-neon",
            "gemini-pro-orchestrator-g1-pro",
        ],
    )
    def test_antigravity_registry_includes_claude_5_5_and_gemini_4_bases(self, model: str) -> None:
        """`agy models` lists effort-expanded families with suffixes; the
        catalog keeps the base (and orchestrator IDs verbatim), and the adapter
        bakes the effort back in."""
        assert model in get_models_for_tool("antigravity-cli")

    @pytest.mark.parametrize(
        ("tool", "model"),
        [
            # Retired from Codex with ChatGPT sign-in (Codex models docs).
            ("codex", "gpt-5.4"),
            ("codex", "gpt-5.4-mini"),
            ("codex", "gpt-5.5"),
            ("codex", "gpt-5.3-codex"),
            ("codex", "gpt-5.6-sol"),
            ("codex", "gpt-5.6-terra"),
            # Retired or scheduled for retirement in Copilot's retirement history.
            ("copilot", "claude-sonnet-4.6"),
            ("copilot", "claude-opus-4.7"),
            ("copilot", "claude-opus-4.8"),
            ("copilot", "claude-opus-5"),
            ("copilot", "gemini-3.7-flash"),
            ("copilot", "gpt-4.1"),
            ("copilot", "gpt-5-mini"),
            ("copilot", "gpt-5.4"),
            ("copilot", "gpt-5.4-mini"),
            ("copilot", "gpt-5.5"),
            ("copilot", "gpt-5.6-terra"),
            ("copilot", "mai-code-1-flash"),
            # Removed before every provider retired them: Gemini 4 Argon shuts
            # down on 2026-12-15, and Codex retired GPT-5.6 Sol and Terra.
            ("copilot", "gemini-4-argon"),
            ("copilot", "gpt-5.6-sol"),
            ("cursor", "gemini-4-argon-high"),
            ("cursor", "gemini-4-argon-minimal"),
            ("cursor", "gpt-5.6-sol-high"),
            ("cursor", "gpt-5.6-sol-none-fast"),
            ("cursor", "gpt-5.6-terra-max"),
            ("cursor", "gpt-5.6-terra-xhigh-fast"),
            ("opencode", "github-copilot/gpt-5.6-sol"),
            # Retired on the Claude API.
            ("opencode", "anthropic/claude-3-opus-20240229"),
            ("opencode", "anthropic/claude-opus-4.1"),
            # Shut down on the OpenAI API.
            ("cursor", "gpt-5.2-codex"),
            # No longer offered by a logged-in `agent --list-models`.
            ("cursor", "composer-2"),
            ("cursor", "gpt-5.3-codex-spark-preview"),
            ("cursor", "sonnet-4.6"),
            # Still offered by Cursor, but below the 4.6 Claude cutoff.
            ("cursor", "claude-4-sonnet"),
            ("opencode", "openai/codex-mini-latest"),
            # Shut down on the Gemini API.
            ("opencode", "google/gemini-2.0-flash"),
            ("opencode", "google/veo-3.1-generate-preview"),
            ("antigravity-cli", "gemini-4-argon"),
            ("opencode", "google/gemini-4-argon"),
            # Marked deprecated by OpenCode Zen or retired on Copilot.
            ("opencode", "opencode/hy3-free"),
            ("opencode", "opencode/exo-free"),
            ("opencode", "opencode/glm-5.3-flash-free"),
            ("opencode", "opencode/inkling-2-small-free"),
            ("opencode", "opencode/minimax-m3.1-flash-free"),
            ("opencode", "opencode/muse-spark-1.3-contributor-free"),
            ("opencode", "github-copilot/claude-opus-4.8"),
            ("opencode", "github-copilot/claude-opus-4.8-fast"),
            ("opencode", "github-copilot/claude-opus-5"),
            ("opencode", "github-copilot/gpt-5.4"),
            ("opencode", "github-copilot/gpt-5.6-terra"),
            ("opencode", "opencode/beam-free"),
            ("opencode", "opencode/flint-40b-free"),
            ("opencode", "opencode/longcat-2.5-free"),
            ("opencode", "openai/gpt-5.3-codex"),
            ("opencode", "google/gemini-3.5-flash"),
            ("opencode", "google/gemini-3.7-flash"),
            ("opencode", "google/gemini-3.1-flash-image"),
            ("opencode", "github-copilot/claude-fable-5"),
            ("opencode", "github-copilot/gemini-3.8-flash"),
            ("opencode", "github-copilot/gemini-4-argon"),
            ("opencode", "github-copilot/grok-4.6"),
            ("opencode", "github-copilot/kimi-k3"),
            ("copilot", "claude-fable-5"),
            ("copilot", "claude-haiku-4.5"),
            ("copilot", "gemini-3.8-flash"),
            ("copilot", "grok-4.6"),
            ("copilot", "kimi-k3"),
            ("copilot", "mai-code-1.1-flash"),
            ("opencode", "github-copilot/claude-haiku-4.5"),
            ("opencode", "github-copilot/mai-code-1.1-flash"),
            ("opencode", "opencode/seaglass-alpha-free"),
            ("opencode", "opencode/tidepool-alpha-free"),
            # No longer offered by the tool's own CLI (logged-in probe run), and
            # absent from the provider's docs as well.
            ("codex", "gpt-5.1"),
            ("codex", "gpt-5.3-codex-spark"),
            ("antigravity-cli", "gemini-3.5-flash"),
            ("opencode", "google/gemini-1.5-pro"),
            ("opencode", "google/antigravity-claude-sonnet-4.6"),
            ("opencode", "github-copilot/gpt-4o"),
            # Claude models older than 4.6 are out of scope for crossby.
            ("cursor", "claude-4.5-opus-high"),
            ("cursor", "sonnet-4.5"),
            ("opencode", "anthropic/claude-opus-4.5"),
            ("opencode", "anthropic/claude-sonnet-4.5-20250929"),
        ],
    )
    def test_deprecated_models_are_pruned(self, tool: str, model: str) -> None:
        assert model not in get_models_for_tool(tool)


class TestRegistryGetModels:
    """Verify that adapters read correctly from the static registry."""

    def test_claude_adapter_reads_registry(self) -> None:
        adapter = AbstractAITool.get(AIToolID.CLAUDE)
        models = adapter.get_models()
        assert len(models) == len(get_models_for_tool("claude"))
        assert "claude-haiku-4.5" in [m.id for m in models]

    def test_copilot_adapter_reads_registry(self) -> None:
        adapter = AbstractAITool.get(AIToolID.COPILOT)
        models = adapter.get_models()
        assert len(models) == len(get_models_for_tool("copilot"))
        assert "gpt-6-sol" in [m.id for m in models]

    def test_antigravity_cli_adapter_reads_registry(self) -> None:
        adapter = AbstractAITool.get(AIToolID.ANTIGRAVITY_CLI)
        models = adapter.get_models()
        model_ids = [m.id for m in models]
        assert len(models) == len(get_models_for_tool("antigravity-cli"))
        # The catalog mixes bare Gemini IDs (effort is baked in at launch, not
        # stored) with fixed provider IDs whose suffix is part of the name.
        assert "gemini-4-neon" in model_ids
        assert "gemini-4-neon-xhigh" not in model_ids
        assert "gemini-4-hydrogen" in model_ids
        assert "gemini-4-hydrogen-xhigh" not in model_ids
        assert "gemini-helium" in model_ids
        assert "gemini-helium-xhigh" not in model_ids
        # Shut down on the Gemini API (2026-12-15), so neither form is listed.
        assert "gemini-4-argon" not in model_ids
        assert "gemini-4-argon-high" not in model_ids
        assert "gemini-3.8-flash" in model_ids
        assert "gemini-3.8-flash-high" not in model_ids
        assert "gemini-3.8-flash-medium" not in model_ids
        assert "gemini-3.8-flash-low" not in model_ids
        assert "gemini-3.6-flash" in model_ids
        assert "gemini-3.6-flash-high" not in model_ids
        # A fixed provider ID, not an effort variant: `agy models` reports it
        # with the suffix (and no longer offers the bare gpt-oss-120b), so the
        # catalog stores the suffix verbatim.
        assert "gpt-oss-120b-medium" in model_ids
        assert "gpt-oss-120b" not in model_ids

    def test_codex_adapter_reads_registry(self) -> None:
        adapter = AbstractAITool.get(AIToolID.CODEX)
        models = adapter.get_models()
        assert len(models) == len(get_models_for_tool("codex"))
        assert "gpt-6-sol" in [m.id for m in models]

    def test_opencode_adapter_reads_registry(self) -> None:
        adapter = AbstractAITool.get(AIToolID.OPENCODE)
        models = adapter.get_models()
        assert len(models) == len(get_models_for_tool("opencode"))
        # Using suffix for classification, we expect the original string in id
        assert "anthropic/claude-sonnet-4.6" in [m.id for m in models]

    def test_cursor_adapter_reads_registry(self) -> None:
        adapter = AbstractAITool.get(AIToolID.CURSOR)
        models = adapter.get_models()
        assert len(models) == len(get_models_for_tool("cursor"))
        model_ids = [m.id for m in models]
        assert "auto" in model_ids
        assert "claude-opus-4-7-high" in model_ids
