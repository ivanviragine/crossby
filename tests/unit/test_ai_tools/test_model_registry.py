"""Tests for the static model registry and adapter get_models() behavior."""

import pytest

from crossby.ai_tools import AbstractAITool
from crossby.data import MODELS, get_models_for_tool
from crossby.models.ai import AIToolID, ModelTier


class TestModelRegistry:
    @pytest.mark.parametrize("tool", sorted(MODELS))
    def test_adapter_exposes_every_catalog_id_once(self, tool: str) -> None:
        expected = get_models_for_tool(tool)
        ids = [model.id for model in AbstractAITool.get(tool).get_models()]
        assert ids
        assert len(ids) == len(set(ids))
        assert set(ids) == set(expected)

    def test_get_models_for_tool_unknown_returns_empty(self) -> None:
        """get_models_for_tool should return empty list for unknown tool."""
        assert get_models_for_tool("unknown-tool") == []

    def test_registry_contains_no_meta_keys(self) -> None:
        """The loaded MODELS dict should not contain _note or other _ keys."""
        for key in MODELS:
            assert not key.startswith("_")

    def test_cli_specific_names_remain_selectable(self) -> None:
        # Spot-check names that cannot be inferred from other providers or defaults.
        assert {"claude-haiku-4.5", "claude-sonnet-5.6", "claude-opus-5.6"} <= set(
            get_models_for_tool("claude")
        )
        assert {"auto", "cursor-grok-4.6-high-fast", "gemini-4-neon-xhigh"} <= set(
            get_models_for_tool("cursor")
        )
        assert {"kimi-k3.1-pro", "mai-code-2-flash", "gpt-6-sol"} <= set(
            get_models_for_tool("copilot")
        )
        assert {
            "openai/gpt-6.3-astra-fast",
            "google/gemini-embedding-001",
            "github-copilot/claude-haiku-5.5",
            "anthropic/claude-sonnet-4.6",
        } <= set(get_models_for_tool("opencode"))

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

    def test_deprecated_models_are_pruned(self) -> None:
        retired = {
            # Retired from Codex with ChatGPT sign-in (Codex models docs).
            ("codex", "gpt-5.4"),
            ("codex", "gpt-5.4-mini"),
            ("codex", "gpt-5.5"),
            ("codex", "gpt-5.3-codex"),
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
        }
        active = {(tool, model) for tool, models in MODELS.items() for model in models}
        assert not retired & active

    def test_antigravity_cli_preserves_fixed_ids_and_omits_baked_effort(self) -> None:
        model_ids = get_models_for_tool("antigravity-cli")
        assert {
            "gemini-pro-orchestrator",
            "gemini-pro-orchestrator-neon",
            "gemini-pro-orchestrator-g1-pro",
        } <= set(model_ids)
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
