"""``route``: which companies a session's prompt reaches, read from each tool's own settings.

Every test names ``home``, ``project`` and ``env`` itself, so nothing reads the real machine.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple

import pytest

import crossby.api as api
import crossby.routes as routes_module
from crossby.models.ai import AIToolID
from crossby.routes import Route, RouteError, company_name, family_of, route

REAL_MANAGED_DIR = routes_module._claude_managed_dir
REAL_CODEX_SYSTEM_CONFIG = routes_module._codex_system_config
REAL_OPENCODE_MANAGED_DIR = routes_module._opencode_managed_dir


class System(NamedTuple):
    """Where the tools' system-wide settings are, for the test."""

    claude: Path  # a folder holding managed-settings.json and managed-settings.d/
    codex: Path  # the config.toml
    opencode: Path  # a folder holding opencode.json[c]


@pytest.fixture(autouse=True)
def system(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> System:
    """Point the system-wide locations at empty folders, so no test reads the real machine."""
    found = System(
        tmp_path / "system" / "claude-code",
        tmp_path / "system" / "codex" / "config.toml",
        tmp_path / "system" / "opencode",
    )
    monkeypatch.setattr(routes_module, "_claude_managed_dir", lambda platform=None: found.claude)
    monkeypatch.setattr(routes_module, "_codex_system_config", lambda platform=None: found.codex)
    monkeypatch.setattr(
        routes_module, "_opencode_managed_dir", lambda environment, platform=None: found.opencode
    )
    return found


@pytest.fixture
def home(tmp_path: Path) -> Path:
    path = tmp_path / "home"
    path.mkdir()
    return path


@pytest.fixture
def project(tmp_path: Path) -> Path:
    path = tmp_path / "project"
    path.mkdir()
    return path


def _claude_settings(folder: Path, env: dict[str, str], name: str = "settings.json") -> None:
    (folder / ".claude").mkdir(parents=True, exist_ok=True)
    (folder / ".claude" / name).write_text(json.dumps({"env": env}), encoding="utf-8")


def _go(tool: AIToolID, model: str | None, project: Path, home: Path, **env: str) -> Route:
    return route(tool, model, project=project, env=env, home=home)


def test_companies_lists_the_keys_with_display_names() -> None:
    assert "COMPANIES" in api.__all__
    assert isinstance(api.COMPANIES, tuple)
    assert list(api.COMPANIES) == list(routes_module._COMPANY_NAMES)


# -- family_of ------------------------------------------------------------------------

FAMILIES = [
    ("claude-opus-5-5", "anthropic"),
    ("opus", "anthropic"),
    ("sonnet-5", "anthropic"),
    ("haiku", "anthropic"),
    ("fable-5", "anthropic"),
    ("mythos", "anthropic"),
    ("gpt-6-sol", "openai"),
    ("codex-mini", "openai"),
    ("o3", "openai"),
    ("chatgpt-5", "openai"),
    ("gemini-4-argon", "google"),
    ("gemma-3", "google"),
    ("grok-5", "xai"),
    ("deepseek-v4", "deepseek"),
    ("mistral-large", "mistral"),
    ("codestral", "mistral"),
    ("devstral", "mistral"),
    ("llama-4", "meta"),
    ("muse-ember-1.1-free", "meta"),
    ("muse-spark-1.3-medium", "meta"),
    ("muse-wonder-1.0-max", "meta"),
    ("qwen-3", "alibaba"),
    ("kimi-k3", "moonshot"),
    ("moonshot-v2", "moonshot"),
    ("glm-5", "zhipu"),
    ("composer-1", "cursor"),
]


@pytest.mark.parametrize(("model", "family"), FAMILIES)
def test_family_of_names_the_company_behind_a_model(model: str, family: str) -> None:
    assert family_of(model) == family


def test_family_of_ignores_case_and_the_provider_prefix() -> None:
    assert family_of("OpenRouter/Qwen-3") == "alibaba"
    assert family_of("google-vertex-anthropic/claude-opus-5-5") == "anthropic"


def test_family_of_anchors_the_patterns_that_say_so() -> None:
    # `opus`, `o<digit>` and `composer` name a family only at the start of the name.
    assert family_of("magnum-opus") is None
    assert family_of("pro1") is None
    assert family_of("my-composer") is None
    assert family_of("muse-emberly") is None


@pytest.mark.parametrize("model", [None, "", "some-unknown-model"])
def test_family_of_is_none_for_an_empty_or_unknown_name(model: str | None) -> None:
    assert family_of(model) is None


def test_company_names() -> None:
    assert [
        company_name(c)
        for c in (
            "anthropic",
            "openai",
            "google",
            "xai",
            "github",
            "cursor",
            "opencode",
            "amazon",
            "microsoft",
            "openrouter",
        )
    ] == [
        "Anthropic",
        "OpenAI",
        "Google",
        "xAI",
        "GitHub",
        "Cursor",
        "OpenCode",
        "Amazon",
        "Microsoft",
        "OpenRouter",
    ]
    assert company_name("deepseek") == "Deepseek"


# -- Claude Code ----------------------------------------------------------------------


def test_claude_with_no_settings_reaches_anthropic(project: Path, home: Path) -> None:
    result = _go(AIToolID.CLAUDE, None, project, home)
    assert result == Route("anthropic", ("anthropic",), "Claude Code settings and environment")


def test_claude_on_bedrock_passes_through_amazon(project: Path, home: Path) -> None:
    _claude_settings(project, {"CLAUDE_CODE_USE_BEDROCK": "1"})
    assert _go(AIToolID.CLAUDE, "opus", project, home).companies == ("amazon", "anthropic")


@pytest.mark.parametrize(
    ("variable", "company"),
    [
        ("CLAUDE_CODE_USE_BEDROCK", "amazon"),
        ("CLAUDE_CODE_USE_VERTEX", "google"),
        ("CLAUDE_CODE_USE_FOUNDRY", "microsoft"),
    ],
)
def test_claude_on_each_cloud_names_its_company(
    variable: str, company: str, project: Path, home: Path
) -> None:
    result = _go(AIToolID.CLAUDE, None, project, home, **{variable: "true"})
    assert result.companies == (company, "anthropic")
    assert result.family == "anthropic"


@pytest.mark.parametrize("off", ["0", "false", "No", "", "FALSE"])
def test_a_switch_that_is_off_does_not_count(off: str, project: Path, home: Path) -> None:
    _claude_settings(project, {"CLAUDE_CODE_USE_BEDROCK": off})
    assert _go(AIToolID.CLAUDE, None, project, home).companies == ("anthropic",)


def test_claude_settings_merge_with_later_files_winning(project: Path, home: Path) -> None:
    _claude_settings(home, {"CLAUDE_CODE_USE_BEDROCK": "1", "CLAUDE_CODE_USE_VERTEX": "1"})
    _claude_settings(project, {"CLAUDE_CODE_USE_BEDROCK": "0"})
    _claude_settings(project, {"CLAUDE_CODE_USE_VERTEX": "0"}, "settings.local.json")
    assert _go(AIToolID.CLAUDE, None, project, home).companies == ("anthropic",)


def test_a_settings_file_wins_over_the_process_environment(project: Path, home: Path) -> None:
    # Claude Code applies a settings file's env block over the same variable in the shell.
    _claude_settings(project, {"CLAUDE_CODE_USE_BEDROCK": "1"})
    result = _go(AIToolID.CLAUDE, None, project, home, CLAUDE_CODE_USE_BEDROCK="0")
    assert result.companies == ("amazon", "anthropic")
    _claude_settings(project, {"CLAUDE_CODE_USE_BEDROCK": "0"})
    result = _go(AIToolID.CLAUDE, None, project, home, CLAUDE_CODE_USE_BEDROCK="1")
    assert result.companies == ("anthropic",)


def test_the_process_environment_counts_where_no_settings_file_sets_the_variable(
    project: Path, home: Path
) -> None:
    _claude_settings(project, {"UNRELATED": "x"})
    result = _go(AIToolID.CLAUDE, None, project, home, CLAUDE_CODE_USE_VERTEX="1")
    assert result.companies == ("google", "anthropic")


def test_a_settings_gateway_wins_over_an_anthropic_address_in_the_shell(
    project: Path, home: Path
) -> None:
    _claude_settings(project, {"ANTHROPIC_BASE_URL": "https://gw.example.com"})
    with pytest.raises(RouteError, match=r"gw\.example\.com"):
        _go(AIToolID.CLAUDE, None, project, home, ANTHROPIC_BASE_URL="https://api.anthropic.com")


@pytest.mark.parametrize(
    ("switch", "gateway_variable", "own_address", "company"),
    [
        (
            "CLAUDE_CODE_USE_BEDROCK",
            "ANTHROPIC_BEDROCK_BASE_URL",
            "https://bedrock-runtime.us-east-1.amazonaws.com",
            "amazon",
        ),
        (
            "CLAUDE_CODE_USE_VERTEX",
            "ANTHROPIC_VERTEX_BASE_URL",
            "https://us-east5-aiplatform.googleapis.com/v1",
            "google",
        ),
        (
            "CLAUDE_CODE_USE_FOUNDRY",
            "ANTHROPIC_FOUNDRY_BASE_URL",
            "https://my-resource.services.ai.azure.com/anthropic",
            "microsoft",
        ),
    ],
)
def test_a_cloud_gateway_is_an_unknown_recipient_but_the_clouds_own_address_is_not(
    switch: str,
    gateway_variable: str,
    own_address: str,
    company: str,
    project: Path,
    home: Path,
) -> None:
    with pytest.raises(RouteError, match=gateway_variable):
        _go(
            AIToolID.CLAUDE,
            None,
            project,
            home,
            **{switch: "1", gateway_variable: "https://gateway.example.com"},
        )
    result = _go(
        AIToolID.CLAUDE, None, project, home, **{switch: "1", gateway_variable: own_address}
    )
    assert result.companies == (company, "anthropic")


def test_a_lookalike_cloud_address_raises(project: Path, home: Path) -> None:
    with pytest.raises(RouteError):
        _go(
            AIToolID.CLAUDE,
            None,
            project,
            home,
            CLAUDE_CODE_USE_BEDROCK="1",
            ANTHROPIC_BEDROCK_BASE_URL="https://amazonaws.com.evil.example",
        )


def test_another_clouds_gateway_variable_does_not_matter(project: Path, home: Path) -> None:
    result = _go(
        AIToolID.CLAUDE,
        None,
        project,
        home,
        CLAUDE_CODE_USE_BEDROCK="1",
        ANTHROPIC_VERTEX_BASE_URL="https://gateway.example.com",
    )
    assert result.companies == ("amazon", "anthropic")


def test_a_cloud_gateway_in_a_settings_file_counts(project: Path, home: Path) -> None:
    _claude_settings(
        project,
        {
            "CLAUDE_CODE_USE_BEDROCK": "1",
            "ANTHROPIC_BEDROCK_BASE_URL": "https://gateway.example.com",
        },
    )
    with pytest.raises(RouteError):
        _go(AIToolID.CLAUDE, None, project, home)


def test_claude_platform_on_aws_is_not_modeled(project: Path, home: Path) -> None:
    with pytest.raises(RouteError, match="Claude Platform on AWS"):
        _go(AIToolID.CLAUDE, None, project, home, CLAUDE_CODE_USE_ANTHROPIC_AWS="1")


def _managed(system: System, env: dict[str, str], name: str = "managed-settings.json") -> Path:
    path = system.claude / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"env": env}), encoding="utf-8")
    return path


def test_a_managed_gateway_is_an_unknown_recipient(
    project: Path, home: Path, system: System
) -> None:
    _managed(system, {"ANTHROPIC_BASE_URL": "https://gw.example.com"})
    with pytest.raises(RouteError, match=r"gw\.example\.com"):
        _go(AIToolID.CLAUDE, None, project, home)


def test_managed_settings_win_over_every_other_level_and_the_shell(
    project: Path, home: Path, system: System
) -> None:
    off = {"CLAUDE_CODE_USE_BEDROCK": "0"}
    _claude_settings(home, off)
    _claude_settings(project, off)
    _claude_settings(project, off, "settings.local.json")
    _managed(system, {"CLAUDE_CODE_USE_BEDROCK": "1"})
    result = _go(AIToolID.CLAUDE, None, project, home, CLAUDE_CODE_USE_BEDROCK="0")
    assert result.companies == ("amazon", "anthropic")


def test_a_managed_first_party_address_overrides_a_gateway_set_lower_down(
    project: Path, home: Path, system: System
) -> None:
    _claude_settings(project, {"ANTHROPIC_BASE_URL": "https://gw.example.com"})
    _managed(system, {"ANTHROPIC_BASE_URL": "https://api.anthropic.com"})
    assert _go(AIToolID.CLAUDE, None, project, home).companies == ("anthropic",)


def test_managed_drop_ins_apply_after_the_main_file_in_name_order(
    project: Path, home: Path, system: System
) -> None:
    gateway = {"ANTHROPIC_BASE_URL": "https://gw.example.com"}
    first_party = {"ANTHROPIC_BASE_URL": "https://api.anthropic.com"}
    _managed(system, gateway)
    _managed(system, first_party, "managed-settings.d/20-b.json")
    assert _go(AIToolID.CLAUDE, None, project, home).companies == ("anthropic",)
    # Name order decides: the later name wins, whichever file was written first.
    _managed(system, first_party, "managed-settings.d/10-a.json")
    _managed(system, gateway, "managed-settings.d/30-c.json")
    with pytest.raises(RouteError):
        _go(AIToolID.CLAUDE, None, project, home)


def test_managed_drop_ins_that_are_hidden_or_not_json_are_ignored(
    project: Path, home: Path, system: System
) -> None:
    gateway = {"ANTHROPIC_BASE_URL": "https://gw.example.com"}
    _managed(system, gateway, "managed-settings.d/.hidden.json")
    (system.claude / "managed-settings.d" / "notes.txt").write_text("{not json", encoding="utf-8")
    assert _go(AIToolID.CLAUDE, None, project, home).companies == ("anthropic",)


def test_managed_env_blocks_merge_key_by_key_across_files(
    project: Path, home: Path, system: System
) -> None:
    _managed(system, {"CLAUDE_CODE_USE_BEDROCK": "1"})
    _managed(
        system,
        {"ANTHROPIC_BEDROCK_BASE_URL": "https://gateway.example.com"},
        "managed-settings.d/10-gateway.json",
    )
    with pytest.raises(RouteError, match="ANTHROPIC_BEDROCK_BASE_URL"):
        _go(AIToolID.CLAUDE, None, project, home)


@pytest.mark.parametrize("content", ["{not json", "[]"])
def test_an_unreadable_managed_settings_file_raises(
    content: str, project: Path, home: Path, system: System
) -> None:
    system.claude.mkdir(parents=True)
    (system.claude / "managed-settings.json").write_text(content, encoding="utf-8")
    with pytest.raises(RouteError, match=r"managed-settings\.json"):
        _go(AIToolID.CLAUDE, None, project, home)


def test_an_unreadable_managed_drop_in_raises(project: Path, home: Path, system: System) -> None:
    (system.claude / "managed-settings.d").mkdir(parents=True)
    (system.claude / "managed-settings.d" / "10-bad.json").write_text("{nope", encoding="utf-8")
    with pytest.raises(RouteError, match=r"10-bad\.json"):
        _go(AIToolID.CLAUDE, None, project, home)


@pytest.mark.parametrize(
    ("platform", "folder"),
    [
        ("linux", "/etc/claude-code"),
        ("darwin", "/Library/Application Support/ClaudeCode"),
        ("win32", "C:/Program Files/ClaudeCode"),
    ],
)
def test_the_managed_settings_folder_is_per_platform(platform: str, folder: str) -> None:
    assert REAL_MANAGED_DIR(platform) == Path(folder)


def test_a_foreign_anthropic_base_url_raises(project: Path, home: Path) -> None:
    with pytest.raises(RouteError, match=r"gw\.example\.com"):
        _go(AIToolID.CLAUDE, None, project, home, ANTHROPIC_BASE_URL="https://gw.example.com")


@pytest.mark.parametrize(
    "url",
    [
        "https://api.anthropic.com",
        "https://api.anthropic.com/v1",
        "https://eu.anthropic.com",
        "HTTPS://API.ANTHROPIC.COM",
    ],
)
def test_an_anthropic_base_url_is_fine(url: str, project: Path, home: Path) -> None:
    assert _go(AIToolID.CLAUDE, None, project, home, ANTHROPIC_BASE_URL=url).companies == (
        "anthropic",
    )


@pytest.mark.parametrize(
    "url",
    [
        "https://anthropic.com.evil.example",
        "https://evilanthropic.com",
        "https://api.anthropic.com@evil.example",
        "api.anthropic.com",
        "https://",
        "https://anthropic.com",  # the issue's *.anthropic.com is a subdomain
    ],
)
def test_a_base_url_that_only_looks_like_anthropic_raises(
    url: str, project: Path, home: Path
) -> None:
    with pytest.raises(RouteError):
        _go(AIToolID.CLAUDE, None, project, home, ANTHROPIC_BASE_URL=url)


def test_a_base_url_in_a_settings_file_counts(project: Path, home: Path) -> None:
    _claude_settings(home, {"ANTHROPIC_BASE_URL": "https://gw.example.com"})
    with pytest.raises(RouteError):
        _go(AIToolID.CLAUDE, None, project, home)


def test_claude_on_a_cloud_does_not_check_the_anthropic_base_url(project: Path, home: Path) -> None:
    # On Bedrock the Anthropic API address is not used, so it says nothing about the route.
    result = _go(
        AIToolID.CLAUDE,
        None,
        project,
        home,
        CLAUDE_CODE_USE_BEDROCK="1",
        ANTHROPIC_BASE_URL="https://gw.example.com",
    )
    assert result.companies == ("amazon", "anthropic")


def test_claude_with_another_companys_model_raises(project: Path, home: Path) -> None:
    with pytest.raises(RouteError, match="openai"):
        _go(AIToolID.CLAUDE, "gpt-6-sol", project, home)


def test_claude_with_an_unknown_model_is_still_anthropic(project: Path, home: Path) -> None:
    assert _go(AIToolID.CLAUDE, "my-alias", project, home).companies == ("anthropic",)


@pytest.mark.parametrize("content", ["{not json", "[]", '{"env": "x"}'])
def test_an_unreadable_claude_settings_file_raises(content: str, project: Path, home: Path) -> None:
    (project / ".claude").mkdir()
    (project / ".claude" / "settings.json").write_text(content, encoding="utf-8")
    with pytest.raises(RouteError, match=r"settings\.json"):
        _go(AIToolID.CLAUDE, None, project, home)


def test_a_settings_path_that_is_a_folder_raises(project: Path, home: Path) -> None:
    (home / ".claude" / "settings.json").mkdir(parents=True)
    with pytest.raises(RouteError):
        _go(AIToolID.CLAUDE, None, project, home)


def test_claude_config_dir_relocates_the_user_settings(
    project: Path, home: Path, tmp_path: Path
) -> None:
    relocated = tmp_path / "claude-config"
    relocated.mkdir()
    (relocated / "settings.json").write_text(
        json.dumps({"env": {"ANTHROPIC_BASE_URL": "https://gw.example.com"}}), encoding="utf-8"
    )
    with pytest.raises(RouteError, match=r"gw\.example\.com"):
        _go(AIToolID.CLAUDE, None, project, home, CLAUDE_CONFIG_DIR=str(relocated))


def test_claude_config_dir_replaces_the_default_user_settings(
    project: Path, home: Path, tmp_path: Path
) -> None:
    _claude_settings(home, {"CLAUDE_CODE_USE_BEDROCK": "1"})  # ~/.claude is not read
    relocated = tmp_path / "claude-config"
    relocated.mkdir()
    (relocated / "settings.json").write_text(
        json.dumps({"env": {"CLAUDE_CODE_USE_VERTEX": "1"}}), encoding="utf-8"
    )
    result = _go(AIToolID.CLAUDE, None, project, home, CLAUDE_CONFIG_DIR=str(relocated))
    assert result.companies == ("google", "anthropic")


def test_claude_config_dir_with_no_settings_file_is_fine(
    project: Path, home: Path, tmp_path: Path
) -> None:
    empty = tmp_path / "empty-config"
    empty.mkdir()
    assert _go(AIToolID.CLAUDE, None, project, home, CLAUDE_CONFIG_DIR=str(empty)).companies == (
        "anthropic",
    )


def test_an_empty_claude_config_dir_is_ignored(project: Path, home: Path) -> None:
    _claude_settings(home, {"CLAUDE_CODE_USE_BEDROCK": "1"})
    result = _go(AIToolID.CLAUDE, None, project, home, CLAUDE_CONFIG_DIR="")
    assert result.companies == ("amazon", "anthropic")


# -- Codex ----------------------------------------------------------------------------


def _codex_config(folder: Path, text: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "config.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_codex_with_no_config_reaches_openai(project: Path, home: Path) -> None:
    assert _go(AIToolID.CODEX, "gpt-6-sol", project, home) == Route(
        "openai", ("openai",), "Codex defaults"
    )


def test_codex_names_its_config_file_as_the_source(project: Path, home: Path) -> None:
    path = _codex_config(home / ".codex", 'model = "gpt-6-sol"\n')
    result = _go(AIToolID.CODEX, None, project, home)
    assert (result.companies, result.source) == (("openai",), str(path))


def test_codex_with_another_model_provider_raises(project: Path, home: Path) -> None:
    _codex_config(home / ".codex", 'model_provider = "azure"\n')
    with pytest.raises(RouteError, match="azure"):
        _go(AIToolID.CODEX, None, project, home)


def test_codex_with_the_openai_provider_is_fine(project: Path, home: Path) -> None:
    _codex_config(home / ".codex", 'model_provider = "openai"\n')
    assert _go(AIToolID.CODEX, None, project, home).companies == ("openai",)


def test_codex_home_is_honored(project: Path, home: Path, tmp_path: Path) -> None:
    _codex_config(home / ".codex", 'model_provider = "openai"\n')  # the default; fine
    elsewhere = tmp_path / "elsewhere"
    _codex_config(elsewhere, 'model_provider = "ollama"\n')
    assert _go(AIToolID.CODEX, None, project, home).source == str(home / ".codex" / "config.toml")
    with pytest.raises(RouteError, match="ollama"):
        _go(AIToolID.CODEX, None, project, home, CODEX_HOME=str(elsewhere))


def _codex_system(system: System, text: str) -> Path:
    system.codex.parent.mkdir(parents=True, exist_ok=True)
    system.codex.write_text(text, encoding="utf-8")
    return system.codex


def test_the_system_codex_config_counts(project: Path, home: Path, system: System) -> None:
    _codex_system(system, 'model_provider = "azure"\n')
    with pytest.raises(RouteError, match="azure"):
        _go(AIToolID.CODEX, None, project, home)
    _codex_system(system, 'openai_base_url = "https://gw.example.com/v1"\n')
    with pytest.raises(RouteError, match=r"gw\.example\.com"):
        _go(AIToolID.CODEX, None, project, home)


def test_the_user_codex_config_overrides_the_system_one(
    project: Path, home: Path, system: System
) -> None:
    _codex_system(
        system, 'model_provider = "azure"\nopenai_base_url = "https://gw.example.com/v1"\n'
    )
    _codex_config(
        home / ".codex",
        'model_provider = "openai"\nopenai_base_url = "https://api.openai.com/v1"\n',
    )
    assert _go(AIToolID.CODEX, None, project, home).companies == ("openai",)


def test_a_project_codex_config_cannot_change_where_prompts_go(project: Path, home: Path) -> None:
    # Codex ignores these keys in a project's .codex/config.toml, trusted or not.
    _codex_config(
        project / ".codex",
        'model_provider = "ollama"\nopenai_base_url = "https://gw.example.com/v1"\n'
        'chatgpt_base_url = "https://gw.example.com/backend"\n',
    )
    assert _go(AIToolID.CODEX, None, project, home).companies == ("openai",)


def test_a_project_codex_config_cannot_hide_the_users_gateway(project: Path, home: Path) -> None:
    _codex_config(home / ".codex", 'openai_base_url = "https://gw.example.com/v1"\n')
    _codex_config(project / ".codex", 'openai_base_url = "https://api.openai.com/v1"\n')
    with pytest.raises(RouteError, match=r"gw\.example\.com"):
        _go(AIToolID.CODEX, None, project, home)


def test_a_project_codex_config_is_not_read_at_all(
    tmp_path: Path, project: Path, home: Path
) -> None:
    # Not even a Git root's, and an unparseable one does not raise.
    root = tmp_path / "mono"
    (root / ".git").mkdir(parents=True)
    _codex_config(root / ".codex", "model_provider = [unterminated")
    package = root / "packages" / "app"
    _codex_config(package / ".codex", "model_provider = [unterminated")
    assert _go(AIToolID.CODEX, None, package, home).companies == ("openai",)


def test_the_chatgpt_base_url_counts_in_the_user_and_system_configs(
    project: Path, home: Path, system: System
) -> None:
    gateway = 'chatgpt_base_url = "https://gw.example.com/backend"\n'
    _codex_config(home / ".codex", gateway)
    with pytest.raises(RouteError, match="chatgpt_base_url"):
        _go(AIToolID.CODEX, None, project, home)
    (home / ".codex" / "config.toml").unlink()
    _codex_system(system, gateway)
    with pytest.raises(RouteError, match="chatgpt_base_url"):
        _go(AIToolID.CODEX, None, project, home)


@pytest.mark.parametrize(
    "url",
    [
        "https://chatgpt.com/backend-api/",
        "https://chat.chatgpt.com/backend-api/",
        "https://api.openai.com/v1",
    ],
)
def test_a_chatgpt_base_url_at_chatgpt_or_openai_is_fine(
    url: str, project: Path, home: Path
) -> None:
    _codex_config(home / ".codex", f'chatgpt_base_url = "{url}"\n')
    assert _go(AIToolID.CODEX, None, project, home).companies == ("openai",)


def test_a_lookalike_chatgpt_base_url_raises(project: Path, home: Path) -> None:
    _codex_config(home / ".codex", 'chatgpt_base_url = "https://chatgpt.com.evil.example/"\n')
    with pytest.raises(RouteError):
        _go(AIToolID.CODEX, None, project, home)


def test_an_unparseable_system_codex_config_raises(
    project: Path, home: Path, system: System
) -> None:
    _codex_system(system, "model_provider = [unterminated")
    with pytest.raises(RouteError, match=r"config\.toml"):
        _go(AIToolID.CODEX, None, project, home)


def test_the_source_is_the_closest_codex_config_that_exists(
    project: Path, home: Path, system: System
) -> None:
    assert _go(AIToolID.CODEX, None, project, home).source == "Codex defaults"
    _codex_system(system, "")
    assert _go(AIToolID.CODEX, None, project, home).source == str(system.codex)
    user = _codex_config(home / ".codex", "")
    assert _go(AIToolID.CODEX, None, project, home).source == str(user)
    # A project's own file says nothing about the destination, so it is never the source.
    _codex_config(project / ".codex", "")
    assert _go(AIToolID.CODEX, None, project, home).source == str(user)


@pytest.mark.parametrize(
    ("platform", "path"),
    [
        ("linux", Path("/etc/codex/config.toml")),
        ("darwin", Path("/etc/codex/config.toml")),
        ("win32", None),
    ],
)
def test_the_system_codex_config_is_unix_only(platform: str, path: Path | None) -> None:
    assert REAL_CODEX_SYSTEM_CONFIG(platform) == path


def test_an_unparseable_codex_config_raises(project: Path, home: Path) -> None:
    _codex_config(home / ".codex", "model_provider = [unterminated")
    with pytest.raises(RouteError, match=r"config\.toml"):
        _go(AIToolID.CODEX, None, project, home)


def test_a_foreign_openai_base_url_raises_from_the_environment_or_the_config(
    project: Path, home: Path
) -> None:
    with pytest.raises(RouteError):
        _go(AIToolID.CODEX, None, project, home, OPENAI_BASE_URL="https://gw.example.com/v1")
    _codex_config(home / ".codex", 'openai_base_url = "https://gw.example.com/v1"\n')
    with pytest.raises(RouteError):
        _go(AIToolID.CODEX, None, project, home)


def test_a_first_party_environment_address_does_not_hide_a_configured_gateway(
    project: Path, home: Path, system: System
) -> None:
    _codex_config(home / ".codex", 'openai_base_url = "https://gw.example.com/v1"\n')
    with pytest.raises(RouteError, match=r"openai_base_url.*gw\.example\.com"):
        _go(AIToolID.CODEX, None, project, home, OPENAI_BASE_URL="https://api.openai.com/v1")
    (home / ".codex" / "config.toml").unlink()
    _codex_system(system, 'openai_base_url = "https://gw.example.com/v1"\n')
    with pytest.raises(RouteError, match="openai_base_url"):
        _go(AIToolID.CODEX, None, project, home, OPENAI_BASE_URL="https://api.openai.com/v1")


def test_a_configured_first_party_address_does_not_hide_an_environment_gateway(
    project: Path, home: Path
) -> None:
    _codex_config(home / ".codex", 'openai_base_url = "https://api.openai.com/v1"\n')
    with pytest.raises(RouteError, match=r"OPENAI_BASE_URL.*gw\.example\.com"):
        _go(AIToolID.CODEX, None, project, home, OPENAI_BASE_URL="https://gw.example.com/v1")


def test_first_party_addresses_in_both_places_are_fine(project: Path, home: Path) -> None:
    _codex_config(home / ".codex", 'openai_base_url = "https://api.openai.com/v1"\n')
    result = _go(
        AIToolID.CODEX, None, project, home, OPENAI_BASE_URL="https://eu.api.openai.com/v1"
    )
    assert result.companies == ("openai",)


def test_the_bare_openai_apex_is_not_an_openai_api_address(project: Path, home: Path) -> None:
    with pytest.raises(RouteError):
        _go(AIToolID.CODEX, None, project, home, OPENAI_BASE_URL="https://openai.com/v1")


def test_an_openai_base_url_is_fine(project: Path, home: Path) -> None:
    result = _go(AIToolID.CODEX, None, project, home, OPENAI_BASE_URL="https://api.openai.com/v1")
    assert result.companies == ("openai",)


def test_codex_with_another_companys_model_raises(project: Path, home: Path) -> None:
    with pytest.raises(RouteError, match="anthropic"):
        _go(AIToolID.CODEX, "claude-opus-5-5", project, home)


# -- Antigravity ----------------------------------------------------------------------


@pytest.mark.parametrize("tool", [AIToolID.ANTIGRAVITY_CLI, AIToolID.ANTIGRAVITY])
def test_antigravity_with_a_google_model_or_none_reaches_google(
    tool: AIToolID, project: Path, home: Path
) -> None:
    assert _go(tool, "gemini-4-argon", project, home).companies == ("google",)
    assert _go(tool, None, project, home).companies == ("google",)


def test_antigravity_with_another_companys_model_passes_through_both(
    project: Path, home: Path
) -> None:
    result = _go(AIToolID.ANTIGRAVITY_CLI, "claude-opus-5-5", project, home)
    assert (result.family, result.companies) == ("anthropic", ("google", "anthropic"))


def test_antigravity_with_an_unknown_model_raises(project: Path, home: Path) -> None:
    with pytest.raises(RouteError):
        _go(AIToolID.ANTIGRAVITY_CLI, "my-alias", project, home)


# -- gateways -------------------------------------------------------------------------


def test_cursor_with_its_own_model_reaches_only_cursor(project: Path, home: Path) -> None:
    assert _go(AIToolID.CURSOR, "composer-1", project, home).companies == ("cursor",)


def test_cursor_with_another_companys_model_passes_through_cursor_first(
    project: Path, home: Path
) -> None:
    result = _go(AIToolID.CURSOR, "claude-opus-5-5", project, home)
    assert (result.family, result.companies) == ("anthropic", ("cursor", "anthropic"))


def test_copilot_passes_through_github(project: Path, home: Path) -> None:
    assert _go(AIToolID.COPILOT, "gpt-6-sol", project, home).companies == ("github", "openai")


@pytest.mark.parametrize("tool", [AIToolID.CURSOR, AIToolID.COPILOT, AIToolID.OPENCODE])
def test_a_gateway_with_no_model_raises(tool: AIToolID, project: Path, home: Path) -> None:
    with pytest.raises(RouteError, match="picks a model on its own; set `model`"):
        _go(tool, None, project, home)


@pytest.mark.parametrize("tool", [AIToolID.CURSOR, AIToolID.COPILOT])
def test_a_gateway_with_an_unknown_model_raises(tool: AIToolID, project: Path, home: Path) -> None:
    with pytest.raises(RouteError):
        _go(tool, "my-alias", project, home)


def test_opencode_adds_its_provider_between_itself_and_the_family(
    project: Path, home: Path
) -> None:
    result = _go(AIToolID.OPENCODE, "openrouter/qwen-3", project, home)
    assert (result.family, result.companies) == ("alibaba", ("opencode", "openrouter", "alibaba"))


@pytest.mark.parametrize(
    ("model", "companies"),
    [
        ("anthropic/claude-opus-5-5", ("opencode", "anthropic")),
        ("github-copilot/gpt-6-sol", ("opencode", "github", "openai")),
        ("amazon-bedrock/claude-opus-5-5", ("opencode", "amazon", "anthropic")),
        ("azure/gpt-6-sol", ("opencode", "microsoft", "openai")),
        ("google-vertex-anthropic/claude-opus-5-5", ("opencode", "google", "anthropic")),
        ("google-vertex/gemini-4-argon", ("opencode", "google")),
        ("opencode/gpt-6-sol", ("opencode", "openai")),
        ("opencode/muse-ember-1.1", ("opencode", "meta")),
        ("opencode/claude-sonnet-5-6", ("opencode", "anthropic")),
        ("anthropic/claude-opus-5-6", ("opencode", "anthropic")),
        ("github-copilot/gemini-helium", ("opencode", "github", "google")),
        ("groq/llama-4", ("opencode", "groq", "meta")),
        ("openrouter/anthropic/claude-opus-5-5", ("opencode", "openrouter", "anthropic")),
    ],
)
def test_opencode_providers_name_their_companies(
    model: str, companies: tuple[str, ...], project: Path, home: Path
) -> None:
    assert _go(AIToolID.OPENCODE, model, project, home).companies == companies


@pytest.mark.parametrize("model", ["foo/bar", "claude-opus-5-5", "anthropic/", "/claude"])
def test_opencode_models_that_are_not_a_known_provider_slash_model_raise(
    model: str, project: Path, home: Path
) -> None:
    with pytest.raises(RouteError):
        _go(AIToolID.OPENCODE, model, project, home)


def test_opencode_with_an_unknown_model_family_raises(project: Path, home: Path) -> None:
    with pytest.raises(RouteError):
        _go(AIToolID.OPENCODE, "openrouter/my-alias", project, home)


# -- OpenCode endpoint overrides -----------------------------------------------------

OPENAI = "openai/gpt-6-sol"
GATEWAY = "https://gw.example.com/v1"


def _opencode_config(base_url: str, provider: str = "openai") -> str:
    return json.dumps({"provider": {provider: {"options": {"baseURL": base_url}}}})


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_a_base_url_in_the_inline_config_is_an_unknown_recipient(project: Path, home: Path) -> None:
    with pytest.raises(RouteError, match=r"gw\.example\.com"):
        _go(
            AIToolID.OPENCODE,
            OPENAI,
            project,
            home,
            OPENCODE_CONFIG_CONTENT=_opencode_config(GATEWAY),
        )


def test_a_base_url_at_the_providers_own_address_is_fine(project: Path, home: Path) -> None:
    result = _go(
        AIToolID.OPENCODE,
        OPENAI,
        project,
        home,
        OPENCODE_CONFIG_CONTENT=_opencode_config("https://api.openai.com/v1"),
    )
    assert result.companies == ("opencode", "openai")


def test_a_base_url_for_another_provider_does_not_matter(project: Path, home: Path) -> None:
    result = _go(
        AIToolID.OPENCODE,
        OPENAI,
        project,
        home,
        OPENCODE_CONFIG_CONTENT=_opencode_config(GATEWAY, provider="anthropic"),
    )
    assert result.companies == ("opencode", "openai")


def test_a_provider_whose_own_address_is_not_known_has_an_unknown_recipient_for_any_base_url(
    project: Path, home: Path
) -> None:
    with pytest.raises(RouteError):
        _go(
            AIToolID.OPENCODE,
            "mistral/mistral-large",
            project,
            home,
            OPENCODE_CONFIG_CONTENT=_opencode_config("https://api.mistral.ai/v1", "mistral"),
        )


def test_a_base_url_in_the_project_config_counts(project: Path, home: Path) -> None:
    _write(project / "opencode.json", _opencode_config(GATEWAY))
    with pytest.raises(RouteError):
        _go(AIToolID.OPENCODE, OPENAI, project, home)


def test_a_commented_jsonc_project_config_is_read(project: Path, home: Path) -> None:
    _write(
        project / "opencode.jsonc",
        """{
  // route through the team gateway
  "provider": {
    "openai": {
      /* the url has // inside a string */
      "options": { "baseURL": "https://gw.example.com/v1", },
    },
  },
}
""",
    )
    with pytest.raises(RouteError, match=r"https://gw\.example\.com/v1"):
        _go(AIToolID.OPENCODE, OPENAI, project, home)


def test_the_user_config_counts_under_xdg_config_home_or_the_home_folder(
    project: Path, home: Path, tmp_path: Path
) -> None:
    _write(home / ".config" / "opencode" / "opencode.json", _opencode_config(GATEWAY))
    with pytest.raises(RouteError):
        _go(AIToolID.OPENCODE, OPENAI, project, home)
    xdg = tmp_path / "xdg"
    # With XDG_CONFIG_HOME set, ~/.config is not read.
    assert _go(AIToolID.OPENCODE, OPENAI, project, home, XDG_CONFIG_HOME=str(xdg)).companies == (
        "opencode",
        "openai",
    )
    _write(xdg / "opencode" / "opencode.json", _opencode_config(GATEWAY))
    with pytest.raises(RouteError):
        _go(AIToolID.OPENCODE, OPENAI, project, home, XDG_CONFIG_HOME=str(xdg))


def test_the_file_named_by_opencode_config_counts(
    project: Path, home: Path, tmp_path: Path
) -> None:
    path = _write(tmp_path / "elsewhere.json", _opencode_config(GATEWAY))
    with pytest.raises(RouteError):
        _go(AIToolID.OPENCODE, OPENAI, project, home, OPENCODE_CONFIG=str(path))


def test_later_layers_win(project: Path, home: Path) -> None:
    # The user config points at a gateway; the project config points back at OpenAI.
    _write(home / ".config" / "opencode" / "opencode.json", _opencode_config(GATEWAY))
    _write(project / "opencode.json", _opencode_config("https://api.openai.com/v1"))
    assert _go(AIToolID.OPENCODE, OPENAI, project, home).companies == ("opencode", "openai")
    # The inline config wins over the project's.
    with pytest.raises(RouteError):
        _go(
            AIToolID.OPENCODE,
            OPENAI,
            project,
            home,
            OPENCODE_CONFIG_CONTENT=_opencode_config(GATEWAY),
        )


def test_a_config_at_the_git_root_counts_for_a_folder_inside_the_checkout(
    tmp_path: Path, home: Path
) -> None:
    root = tmp_path / "mono"
    (root / ".git").mkdir(parents=True)
    _write(root / "opencode.json", _opencode_config(GATEWAY))
    package = root / "packages" / "app"
    package.mkdir(parents=True)
    with pytest.raises(RouteError):
        _go(AIToolID.OPENCODE, OPENAI, package, home)


def test_a_folder_inside_a_checkout_overrides_the_root_config(tmp_path: Path, home: Path) -> None:
    root = tmp_path / "mono"
    (root / ".git").mkdir(parents=True)
    _write(root / "opencode.json", _opencode_config(GATEWAY))
    package = root / "packages" / "app"
    _write(package / "opencode.json", _opencode_config("https://api.openai.com/v1"))
    assert _go(AIToolID.OPENCODE, OPENAI, package, home).companies == ("opencode", "openai")


def test_a_dot_opencode_config_in_the_project_counts(project: Path, home: Path) -> None:
    _write(project / ".opencode" / "opencode.json", _opencode_config(GATEWAY))
    with pytest.raises(RouteError):
        _go(AIToolID.OPENCODE, OPENAI, project, home)
    (project / ".opencode" / "opencode.json").unlink()
    _write(
        project / ".opencode" / "opencode.jsonc", "{ // gateway\n" + _opencode_config(GATEWAY)[1:]
    )
    with pytest.raises(RouteError, match=r"gw\.example\.com"):
        _go(AIToolID.OPENCODE, OPENAI, project, home)


def test_a_dot_opencode_config_at_the_git_root_counts_for_a_folder_inside(
    tmp_path: Path, home: Path
) -> None:
    root = tmp_path / "mono"
    (root / ".git").mkdir(parents=True)
    _write(root / ".opencode" / "opencode.json", _opencode_config(GATEWAY))
    package = root / "packages" / "app"
    package.mkdir(parents=True)
    with pytest.raises(RouteError):
        _go(AIToolID.OPENCODE, OPENAI, package, home)


def test_the_home_dot_opencode_and_opencode_config_dir_count(
    project: Path, home: Path, tmp_path: Path
) -> None:
    _write(home / ".opencode" / "opencode.json", _opencode_config(GATEWAY))
    with pytest.raises(RouteError):
        _go(AIToolID.OPENCODE, OPENAI, project, home)
    (home / ".opencode" / "opencode.json").unlink()
    custom = tmp_path / "custom-config"
    _write(custom / "opencode.json", _opencode_config(GATEWAY))
    with pytest.raises(RouteError):
        _go(AIToolID.OPENCODE, OPENAI, project, home, OPENCODE_CONFIG_DIR=str(custom))


def test_dot_opencode_overrides_the_project_config_and_the_inline_config_overrides_both(
    project: Path, home: Path
) -> None:
    first_party = _opencode_config("https://api.openai.com/v1")
    # The project's own file points at a gateway; its .opencode folder points back.
    _write(project / "opencode.json", _opencode_config(GATEWAY))
    _write(project / ".opencode" / "opencode.json", first_party)
    assert _go(AIToolID.OPENCODE, OPENAI, project, home).companies == ("opencode", "openai")
    # And the other way round: .opencode wins, so the gateway is the one in effect.
    _write(project / "opencode.json", first_party)
    _write(project / ".opencode" / "opencode.json", _opencode_config(GATEWAY))
    with pytest.raises(RouteError):
        _go(AIToolID.OPENCODE, OPENAI, project, home)
    # The inline config wins over .opencode.
    assert _go(
        AIToolID.OPENCODE, OPENAI, project, home, OPENCODE_CONFIG_CONTENT=first_party
    ).companies == ("opencode", "openai")


def test_a_missing_home_folder_does_not_stop_opencode_discovery(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_home() -> Path:
        raise RuntimeError("no home")

    monkeypatch.setattr(Path, "home", staticmethod(no_home))
    xdg = tmp_path / "xdg"
    result = route(AIToolID.OPENCODE, OPENAI, project=project, env={"XDG_CONFIG_HOME": str(xdg)})
    assert result.companies == ("opencode", "openai")


def test_a_config_above_a_folder_that_is_in_no_checkout_is_not_read(
    tmp_path: Path, home: Path
) -> None:
    outer = tmp_path / "outer"
    _write(outer / "opencode.json", _opencode_config(GATEWAY))
    inner = outer / "inner"
    inner.mkdir()
    assert _go(AIToolID.OPENCODE, OPENAI, inner, home).companies == ("opencode", "openai")


@pytest.mark.parametrize("content", ["{not json", "[]", '"text"'])
def test_an_unreadable_opencode_config_raises(content: str, project: Path, home: Path) -> None:
    _write(project / "opencode.json", content)
    with pytest.raises(RouteError, match=r"opencode\.json"):
        _go(AIToolID.OPENCODE, OPENAI, project, home)


def test_an_unreadable_inline_config_raises(project: Path, home: Path) -> None:
    with pytest.raises(RouteError, match="OPENCODE_CONFIG_CONTENT"):
        _go(AIToolID.OPENCODE, OPENAI, project, home, OPENCODE_CONFIG_CONTENT="{nope")


def test_opencode_config_does_not_change_the_other_gateways(project: Path, home: Path) -> None:
    config = _opencode_config(GATEWAY)
    _write(project / "opencode.json", config)
    assert _go(AIToolID.CURSOR, "composer-1", project, home).companies == ("cursor",)
    assert _go(AIToolID.COPILOT, "gpt-6-sol", project, home).companies == ("github", "openai")


def test_an_opencode_config_with_other_shapes_is_ignored(project: Path, home: Path) -> None:
    for config in (
        '{"provider": []}',
        '{"provider": {"openai": 1}}',
        '{"provider": {"openai": {"options": []}}}',
        '{"provider": {"openai": {"options": {"baseURL": 5}}}}',
    ):
        _write(project / "opencode.json", config)
        assert _go(AIToolID.OPENCODE, OPENAI, project, home).companies == ("opencode", "openai")


def test_jsonc_comments_are_removed_outside_strings_only() -> None:
    from crossby.routes import _comments, _trailing_commas

    text = '{"a": "x // not a comment", "b": "/* nor this */", // gone\n "c": 1 /* gone */}'
    assert json.loads(_comments(text)) == {"a": "x // not a comment", "b": "/* nor this */", "c": 1}
    assert json.loads(_comments('{"a": "q\\" // still inside"}')) == {"a": 'q" // still inside'}
    assert json.loads(_trailing_commas('{"a": [1, 2,], "b": "x,}",}')) == {"a": [1, 2], "b": "x,}"}


def _model_api(url: str, provider: str = "openai", model: str = "gpt-6-sol") -> str:
    return json.dumps({"provider": {provider: {"models": {model: {"provider": {"api": url}}}}}})


def test_a_model_specific_api_endpoint_is_an_unknown_recipient(project: Path, home: Path) -> None:
    with pytest.raises(RouteError, match=r"models\.gpt-6-sol\.provider\.api.*gw\.example\.com"):
        _go(
            AIToolID.OPENCODE,
            OPENAI,
            project,
            home,
            OPENCODE_CONFIG_CONTENT=_model_api(GATEWAY),
        )


def test_a_model_specific_api_endpoint_at_the_providers_own_address_is_fine(
    project: Path, home: Path
) -> None:
    result = _go(
        AIToolID.OPENCODE,
        OPENAI,
        project,
        home,
        OPENCODE_CONFIG_CONTENT=_model_api("https://api.openai.com/v1"),
    )
    assert result.companies == ("opencode", "openai")


def test_another_models_api_endpoint_does_not_matter(project: Path, home: Path) -> None:
    result = _go(
        AIToolID.OPENCODE,
        OPENAI,
        project,
        home,
        OPENCODE_CONFIG_CONTENT=_model_api(GATEWAY, model="gpt-other"),
    )
    assert result.companies == ("opencode", "openai")


def test_a_model_name_with_a_slash_is_looked_up_whole(project: Path, home: Path) -> None:
    with pytest.raises(RouteError, match=r"models\.anthropic/claude-opus-5-5\.provider\.api"):
        _go(
            AIToolID.OPENCODE,
            "openrouter/anthropic/claude-opus-5-5",
            project,
            home,
            OPENCODE_CONFIG_CONTENT=_model_api(
                GATEWAY, provider="openrouter", model="anthropic/claude-opus-5-5"
            ),
        )


def test_a_provider_level_api_endpoint_is_an_unknown_recipient(project: Path, home: Path) -> None:
    config = json.dumps({"provider": {"openai": {"api": GATEWAY}}})
    with pytest.raises(RouteError, match=r"api .*gw\.example\.com"):
        _go(AIToolID.OPENCODE, OPENAI, project, home, OPENCODE_CONFIG_CONTENT=config)


def test_a_first_party_base_url_does_not_hide_a_model_specific_gateway(
    project: Path, home: Path
) -> None:
    # Every endpoint key is checked, so whichever OpenCode picks, none can hide another.
    _write(project / "opencode.json", _opencode_config("https://api.openai.com/v1"))
    with pytest.raises(RouteError, match=r"models\.gpt-6-sol\.provider\.api"):
        _go(AIToolID.OPENCODE, OPENAI, project, home, OPENCODE_CONFIG_CONTENT=_model_api(GATEWAY))


def test_the_global_config_json_counts_and_is_the_lowest_global_file(
    project: Path, home: Path
) -> None:
    user = home / ".config" / "opencode"
    first_party = _opencode_config("https://api.openai.com/v1")
    _write(user / "config.json", _opencode_config(GATEWAY))
    with pytest.raises(RouteError):
        _go(AIToolID.OPENCODE, OPENAI, project, home)
    # opencode.json is merged after config.json, so it wins.
    _write(user / "opencode.json", first_party)
    assert _go(AIToolID.OPENCODE, OPENAI, project, home).companies == ("opencode", "openai")
    # ...and the other way round the gateway is the one in effect.
    _write(user / "config.json", first_party)
    _write(user / "opencode.json", _opencode_config(GATEWAY))
    with pytest.raises(RouteError):
        _go(AIToolID.OPENCODE, OPENAI, project, home)


def test_the_managed_config_counts(project: Path, home: Path, system: System) -> None:
    _write(system.opencode / "opencode.json", _opencode_config(GATEWAY))
    with pytest.raises(RouteError, match=r"gw\.example\.com"):
        _go(AIToolID.OPENCODE, OPENAI, project, home)
    (system.opencode / "opencode.json").unlink()
    _write(system.opencode / "opencode.jsonc", "// managed\n" + _opencode_config(GATEWAY))
    with pytest.raises(RouteError):
        _go(AIToolID.OPENCODE, OPENAI, project, home)


def test_the_managed_config_wins_over_every_other_layer_including_the_inline_one(
    project: Path, home: Path, system: System
) -> None:
    first_party = _opencode_config("https://api.openai.com/v1")
    _write(system.opencode / "opencode.json", _opencode_config(GATEWAY))
    with pytest.raises(RouteError):
        _go(AIToolID.OPENCODE, OPENAI, project, home, OPENCODE_CONFIG_CONTENT=first_party)
    # A managed first-party address overrides a gateway set lower down.
    _write(system.opencode / "opencode.json", first_party)
    _write(project / "opencode.json", _opencode_config(GATEWAY))
    result = _go(
        AIToolID.OPENCODE, OPENAI, project, home, OPENCODE_CONFIG_CONTENT=_opencode_config(GATEWAY)
    )
    assert result.companies == ("opencode", "openai")


def test_an_unreadable_managed_opencode_config_raises(
    project: Path, home: Path, system: System
) -> None:
    _write(system.opencode / "opencode.json", "{not json")
    with pytest.raises(RouteError, match=r"opencode\.json"):
        _go(AIToolID.OPENCODE, OPENAI, project, home)


@pytest.mark.parametrize(
    ("platform", "environment", "folder"),
    [
        ("linux", {}, "/etc/opencode"),
        ("darwin", {}, "/Library/Application Support/opencode"),
        ("win32", {}, "C:/ProgramData/opencode"),
        ("win32", {"ProgramData": "D:/Data"}, "D:/Data/opencode"),
    ],
)
def test_the_managed_opencode_folder_is_per_platform(
    platform: str, environment: dict[str, str], folder: str
) -> None:
    assert REAL_OPENCODE_MANAGED_DIR(environment, platform) == Path(folder)


# -- other tools ----------------------------------------------------------------------


def test_a_tool_with_no_known_route_raises(project: Path, home: Path) -> None:
    with pytest.raises(RouteError, match="no known route for vscode"):
        _go(AIToolID.VSCODE, "gpt-6-sol", project, home)


# -- defaults, exports, weight --------------------------------------------------------


def test_env_and_home_default_to_the_machines(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_home = tmp_path / "fake-home"
    _claude_settings(fake_home, {"CLAUDE_CODE_USE_VERTEX": "1"})
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.delenv("CLAUDE_CODE_USE_BEDROCK", raising=False)
    monkeypatch.delenv("CLAUDE_CODE_USE_VERTEX", raising=False)
    monkeypatch.delenv("ANTHROPIC_BASE_URL", raising=False)
    assert route(AIToolID.CLAUDE, None, project=project).companies == ("google", "anthropic")
    # The settings file wins over the shell for a variable both set...
    monkeypatch.setenv("CLAUDE_CODE_USE_VERTEX", "0")
    assert route(AIToolID.CLAUDE, None, project=project).companies == ("google", "anthropic")
    # ...and the real environment still counts for one the settings are silent about.
    monkeypatch.setenv("CLAUDE_CODE_USE_BEDROCK", "1")
    assert route(AIToolID.CLAUDE, None, project=project).companies == ("amazon", "anthropic")


def test_a_route_is_frozen() -> None:
    result = Route("anthropic", ("anthropic",), "somewhere")
    with pytest.raises(AttributeError):
        result.family = "openai"  # type: ignore[misc]


def test_the_five_names_are_exported_from_crossby_api() -> None:
    names = {"Route", "RouteError", "route", "family_of", "company_name"}
    assert names <= set(api.__all__)
    assert [getattr(api, name) for name in sorted(names)] == [
        getattr(sys.modules["crossby.routes"], name) for name in sorted(names)
    ]


def test_importing_it_does_not_load_any_service() -> None:
    probe = (
        "import sys, crossby.routes;"
        "print(*sorted(m for m in sys.modules if m.startswith('crossby')))"
    )
    done = subprocess.run(
        [sys.executable, "-I", "-c", probe], capture_output=True, text=True, check=True
    )
    loaded = done.stdout.split()
    assert "crossby.routes" in loaded
    assert [m for m in loaded if m.startswith(("crossby.services", "crossby.ai_tools"))] == []


def test_grok_route_is_distinct_from_cursor(project: Path, home: Path) -> None:
    assert route(AIToolID.GROK, "grok-4.7", project=project, env={}, home=home).companies == (
        "xai",
    )
    assert route(AIToolID.GROK, "composer-2.5", project=project, env={}, home=home).family == "xai"
    assert (
        route(AIToolID.CURSOR, "composer-2.5", project=project, env={}, home=home).family
        == "cursor"
    )


def test_grok_route_refuses_unknown_endpoint(project: Path, home: Path) -> None:
    env = {"GROK_MODELS_BASE_URL": "https://gateway.example/v1"}
    with pytest.raises(RouteError, match="GROK_MODELS_BASE_URL"):
        route(AIToolID.GROK, "grok-4.7", project=project, env=env, home=home)
    grok_home = home / ".grok"
    grok_home.mkdir()
    (grok_home / "config.toml").write_text(
        '[model."grok-4.7"]\nbase_url = "https://gateway.example/v1"\n', encoding="utf-8"
    )
    with pytest.raises(RouteError, match=r"config\.toml"):
        route(AIToolID.GROK, "grok-4.7", project=project, env={}, home=home)
