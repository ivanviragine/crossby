"""Which companies a session's prompt reaches.

Every coding CLI sends its prompts, and any material in them, to its model provider;
gateway tools (Cursor, Copilot, OpenCode) also send them through their own company. A
caller may want to show that before a run, and some want to restrict it. This module
reports; refusing is the caller's choice. A route that cannot be determined raises
:class:`RouteError`, and the caller decides whether that is a warning or a refusal.

It is import-light on purpose (the standard library and :class:`AIToolID` only), because
it reads each tool's configuration files and environment variables, and nothing else.
"""

from __future__ import annotations

import json
import os
import re
import sys
import tomllib
from collections.abc import Iterator, Mapping
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from crossby.models.ai import AIToolID

__all__ = ["COMPANIES", "Route", "RouteError", "company_name", "family_of", "route"]


@dataclass(frozen=True)
class Route:
    """Where a session's prompt goes."""

    family: str
    """The model family's company, for example ``"anthropic"``."""
    companies: tuple[str, ...]
    """Every company the prompt passes through, the family included, in order, without repeats."""
    source: str
    """Where this was read from, for display."""


class RouteError(Exception):
    """The route could not be determined, or it leaves the tool's own provider."""


# The first pattern that matches the model name (after its last "/") names the family.
_FAMILIES: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(pattern), family)
    for pattern, family in (
        (r"claude|^(opus|sonnet|haiku|fable|mythos)\b", "anthropic"),
        (r"gpt|codex|^o\d|chatgpt", "openai"),
        (r"gemini|gemma", "google"),
        (r"grok", "xai"),
        (r"deepseek", "deepseek"),
        (r"mistral|codestral|devstral", "mistral"),
        (r"llama|^muse-(?:ember|spark|wonder)\b", "meta"),
        (r"qwen", "alibaba"),
        (r"kimi|moonshot", "moonshot"),
        (r"glm", "zhipu"),
        (r"^composer\b", "cursor"),
    )
)

_COMPANY_NAMES = {
    "anthropic": "Anthropic",
    "openai": "OpenAI",
    "google": "Google",
    "xai": "xAI",
    "github": "GitHub",
    "cursor": "Cursor",
    "opencode": "OpenCode",
    "amazon": "Amazon",
    "microsoft": "Microsoft",
    "openrouter": "OpenRouter",
}

COMPANIES: tuple[str, ...] = tuple(_COMPANY_NAMES)
"""Company keys with explicit display names in :func:`company_name`."""


# Claude Code's cloud-provider switches, in the order they are checked: who each adds, the
# variable that points it at a gateway instead (https://code.claude.com/docs/en/llm-gateway-connect),
# and the domain of the cloud's own endpoints.
_CLAUDE_CLOUDS = (
    ("CLAUDE_CODE_USE_BEDROCK", "amazon", "ANTHROPIC_BEDROCK_BASE_URL", "amazonaws.com"),
    ("CLAUDE_CODE_USE_VERTEX", "google", "ANTHROPIC_VERTEX_BASE_URL", "googleapis.com"),
    ("CLAUDE_CODE_USE_FOUNDRY", "microsoft", "ANTHROPIC_FOUNDRY_BASE_URL", "azure.com"),
)
# Claude Platform on AWS is a fourth way to reach Claude whose recipients are not modeled here.
_CLAUDE_PLATFORM_ON_AWS = "CLAUDE_CODE_USE_ANTHROPIC_AWS"

# The company behind each OpenCode provider id.
_OPENCODE_PROVIDERS = {
    "anthropic": "anthropic",
    "openai": "openai",
    "google": "google",
    "xai": "xai",
    "opencode": "opencode",
    "mistral": "mistral",
    "deepseek": "deepseek",
    "groq": "groq",
    "github-copilot": "github",
    "openrouter": "openrouter",
    "amazon-bedrock": "amazon",
    "azure": "microsoft",
    "google-vertex": "google",
    "google-vertex-anthropic": "google",
}

# The domain of an OpenCode provider whose own address is known, for a ``baseURL`` override
# that still points at it. Any other provider with a ``baseURL`` has an unknown recipient.
_PROVIDER_DOMAINS = {"anthropic": "anthropic.com", "openai": "openai.com"}

# Tools that sit between the caller and the model, and the company they add.
_GATEWAYS = {
    AIToolID.CURSOR: "cursor",
    AIToolID.COPILOT: "github",
    AIToolID.OPENCODE: "opencode",
}


def family_of(model: str | None) -> str | None:
    """The company behind a model name, or ``None`` when the name is empty or unknown."""
    if not model:
        return None
    name = model.lower().rsplit("/", 1)[-1]
    for pattern, family in _FAMILIES:
        if pattern.search(name):
            return family
    return None


def company_name(company: str) -> str:
    """A company's display name: ``"openai"`` is ``"OpenAI"``."""
    return _COMPANY_NAMES.get(company) or company.capitalize()


def route(
    tool: AIToolID,
    model: str | None,
    *,
    project: Path,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> Route:
    """Where a session of ``tool`` on ``model`` in ``project`` sends its prompt.

    ``env`` defaults to the process environment and ``home`` to the user's home folder, so a
    test can name both. Raises :class:`RouteError` when the route cannot be determined or the
    tool is set to send prompts somewhere other than its own provider.
    """
    environment = os.environ if env is None else env
    if tool is AIToolID.CLAUDE:
        return _claude(model, project, environment, home)
    if tool is AIToolID.CODEX:
        return _codex(model, environment, home)
    if tool is AIToolID.GROK:
        return _grok(model, project, environment, home)
    if tool in (AIToolID.ANTIGRAVITY_CLI, AIToolID.ANTIGRAVITY):
        return _antigravity(model)
    if tool in _GATEWAYS:
        return _gateway(tool, model, project, environment, home)
    raise RouteError(f"no known route for {tool.value}")


def _claude(
    model: str | None, project: Path, environment: Mapping[str, str], home: Path | None
) -> Route:
    source = "Claude Code settings and environment"
    family = family_of(model)
    if family not in (None, "anthropic"):
        raise RouteError(f"Claude Code sends prompts to Anthropic, not to {family} ({model!r})")
    settings: dict[str, str] = {}
    # Lowest precedence first: the user's, the shared project's, the project's own, then the
    # managed settings, which no other level overrides.
    for path in _claude_settings_paths(project, environment, home):
        settings.update(_settings_env(path))
    # A variable in a settings file's ``env`` block wins over the same one in the shell.
    merged = {**environment, **settings}

    for variable, company, gateway_variable, domain in _CLAUDE_CLOUDS:
        if _truthy(merged.get(variable)):
            gateway = merged.get(gateway_variable)
            if gateway and not _host_in(gateway, domain):
                raise RouteError(f"{gateway_variable} {gateway!r} is not a {company} address")
            return Route("anthropic", (company, "anthropic"), source)
    if _truthy(merged.get(_CLAUDE_PLATFORM_ON_AWS)):
        raise RouteError("Claude Code is set to use Claude Platform on AWS, which is not modeled")
    base_url = merged.get("ANTHROPIC_BASE_URL")
    if base_url and not _host_in(base_url, "anthropic.com"):
        raise RouteError(f"ANTHROPIC_BASE_URL {base_url!r} is not an Anthropic address")
    return Route("anthropic", ("anthropic",), source)


def _claude_settings_paths(
    project: Path, environment: Mapping[str, str], home: Path | None
) -> tuple[Path, ...]:
    return (
        _claude_user_settings(environment, home),
        project / ".claude" / "settings.json",
        project / ".claude" / "settings.local.json",
        *_claude_managed_settings(),
    )


def claude_subscription_context(project: Path) -> bool:
    """Can a native account reading represent a managed launch in this directory?"""

    # The restricted quota probe ignores project settings. A regular launch may
    # pick up a different credential, model mapping or cloud account from them.
    def overridden(env: Mapping[str, Any]) -> bool:
        return any(
            value
            and key.upper().startswith(
                (
                    "ANTHROPIC_",
                    "CLAUDE_CODE_USE_",
                    "CLAUDE_CODE_OAUTH_TOKEN",
                    "CLAUDE_CODE_API_KEY",
                    "CLAUDE_CODE_CUSTOM_MODEL",
                    "CLAUDE_CONFIG_DIR",
                )
            )
            for key, value in env.items()
        )

    if overridden(os.environ):
        return False
    for path in _claude_settings_paths(project, os.environ, None):
        data = _claude_settings(path)
        if (
            data.get("apiKeyHelper")
            or data.get("modelOverrides")
            or overridden(data.get("env", {}))
        ):
            return False
    return True


def _claude_user_settings(environment: Mapping[str, str], home: Path | None) -> Path:
    """Claude Code's user settings: ``$CLAUDE_CONFIG_DIR/settings.json``, else ``~/.claude``."""
    override = environment.get("CLAUDE_CONFIG_DIR")
    if override:
        return Path(override) / "settings.json"
    return _home(home) / ".claude" / "settings.json"


def _claude_managed_dir(platform: str | None = None) -> Path:
    """The folder an administrator puts Claude Code's managed settings in."""
    system = sys.platform if platform is None else platform
    if system == "darwin":
        return Path("/Library/Application Support/ClaudeCode")
    if system == "win32":
        return Path("C:/Program Files/ClaudeCode")
    return Path("/etc/claude-code")


def _claude_managed_settings() -> list[Path]:
    """``managed-settings.json``, then each ``managed-settings.d/*.json`` in name order.

    Settings that an organization delivers another way (its server, a macOS configuration
    profile, the Windows registry) are not files and cannot be seen here.
    """
    folder = _claude_managed_dir()
    drop_ins = folder / "managed-settings.d"
    try:
        extra = sorted(
            (p for p in drop_ins.glob("*.json") if not p.name.startswith(".")),
            key=lambda p: p.name,
        )
    except OSError as error:
        raise RouteError(f"cannot read {drop_ins}: {error}") from error
    return [folder / "managed-settings.json", *extra]


def _codex(model: str | None, environment: Mapping[str, str], home: Path | None) -> Route:
    codex_home = environment.get("CODEX_HOME")
    user_path = (Path(codex_home) if codex_home else _home(home) / ".codex") / "config.toml"
    # Lowest precedence first: the system's, then the user's. A project's ``.codex/config.toml``
    # is not read: Codex ignores ``model_provider``, ``model_providers``, ``openai_base_url`` and
    # ``chatgpt_base_url`` there, so a project cannot change where prompts go.
    provider: Any = "openai"
    base_url: Any = None
    chatgpt_url: Any = None
    source = "Codex defaults"
    for path in (_codex_system_config(), user_path):
        if path is None or not path.exists():
            continue
        try:
            config = tomllib.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
            raise RouteError(f"cannot read {path}: {error}") from error
        source = str(path)
        provider = config.get("model_provider", provider)
        base_url = config.get("openai_base_url", base_url)
        chatgpt_url = config.get("chatgpt_base_url", chatgpt_url)

    if provider != "openai":
        raise RouteError(f"Codex model_provider is {provider!r}, not openai ({source})")
    # Both are checked, so neither can hide the other: the environment's first-party address
    # must not mask a configured gateway, nor the other way round.
    for name, url in (
        ("OPENAI_BASE_URL", environment.get("OPENAI_BASE_URL")),
        ("openai_base_url", base_url),
    ):
        if url and not _host_in(str(url), "openai.com"):
            raise RouteError(f"Codex {name} {str(url)!r} is not an OpenAI address")
    if chatgpt_url and not (
        _host_in(str(chatgpt_url), "chatgpt.com", allow_apex=True)
        or _host_in(str(chatgpt_url), "openai.com")
    ):
        raise RouteError(f"Codex chatgpt_base_url {str(chatgpt_url)!r} is not a ChatGPT address")
    family = family_of(model)
    if family not in (None, "openai"):
        raise RouteError(f"Codex sends prompts to OpenAI, not to {family} ({model!r})")
    return Route("openai", ("openai",), source)


def _codex_system_config(platform: str | None = None) -> Path | None:
    """Codex's system-wide configuration file, which only Unix has."""
    system = sys.platform if platform is None else platform
    return None if system == "win32" else Path("/etc/codex/config.toml")


def _antigravity(model: str | None) -> Route:
    if not model:
        return Route("google", ("google",), "Antigravity defaults")
    family = family_of(model)
    if family is None:
        raise RouteError(f"cannot tell which company's model {model!r} is")
    return Route(family, _unique("google", family), "the model name")


def _grok(
    model: str | None, project: Path, environment: Mapping[str, str], home: Path | None
) -> Route:
    if not model:
        raise RouteError("Grok Build can select a model on its own; set an explicit model")
    model_id = model.partition("[")[0]
    family = family_of(model_id)
    if re.fullmatch(r"composer-2\.5(?:-fast)?", model_id):
        family = "xai"
    if family is None:
        raise RouteError(f"cannot tell which company's model {model_id!r} is")

    for key in ("GROK_MODELS_BASE_URL", "GROK_MODELS_LIST_URL", "GROK_XAI_API_BASE_URL"):
        url = environment.get(key, "").strip()
        if url and not _host_in(url, "x.ai"):
            raise RouteError(f"{key} sets a Grok Build endpoint outside x.ai")

    root = Path(environment.get("GROK_HOME") or (home or Path.home()) / ".grok").expanduser()
    paths = (
        root / "config.toml",
        project / ".grok" / "config.toml",
        root / "managed_config.toml",
        root / "requirements.toml",
        Path("/etc/grok/managed_config.toml"),
    )
    for path in paths:
        if not path.is_file():
            continue
        try:
            config = tomllib.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
            raise RouteError(f"cannot read {path} to verify Grok Build's route") from error
        profiles = config.get("model", {})
        profile = profiles.get(model_id, {}) if isinstance(profiles, dict) else {}
        if not isinstance(profile, dict):
            raise RouteError(f"{path} has an invalid Grok Build profile for {model_id!r}")
        if profile and (
            profile.get("model", model_id) != model_id
            or not _host_in(str(profile.get("base_url") or ""), "x.ai")
        ):
            raise RouteError(f"{path} overrides the model or endpoint for {model_id!r}")

    return Route(family, _unique("xai", family), "Grok Build settings and model name")


def _gateway(
    tool: AIToolID,
    model: str | None,
    project: Path,
    environment: Mapping[str, str],
    home: Path | None,
) -> Route:
    if not model:
        raise RouteError(f"{tool.value} picks a model on its own; set `model`")
    provider_company = None
    if tool is AIToolID.OPENCODE:
        provider, _, name = model.partition("/")
        if not provider or not name:
            raise RouteError(f"OpenCode models are provider/model, not {model!r}")
        provider_company = _OPENCODE_PROVIDERS.get(provider.lower())
        if provider_company is None:
            raise RouteError(f"unknown OpenCode provider {provider!r}")
        domain = _PROVIDER_DOMAINS.get(provider.lower())
        for key, url in _opencode_endpoints(provider, name, project, environment, home).items():
            if not (domain and _host_in(url, domain)):
                raise RouteError(
                    f"OpenCode provider {provider!r} is configured with {key} {url!r}, "
                    "so the prompt does not go to that provider's own address"
                )
    family = family_of(model)
    if family is None:
        raise RouteError(f"cannot tell which company's model {model!r} is")
    companies = _unique(_GATEWAYS[tool], provider_company, family)
    return Route(family, companies, "the model name")


def _opencode_endpoints(
    provider: str, model: str, project: Path, environment: Mapping[str, str], home: Path | None
) -> dict[str, str]:
    """The endpoint overrides OpenCode would use for ``provider`` and ``model``, by config key.

    The keys are ``options.baseURL`` and ``api`` of ``provider.<id>``, and the model's own
    ``models.<model>.provider.api``. Each is the value of the last layer that sets it, and all
    of them are returned rather than the one OpenCode would pick, so none can hide another.

    OpenCode layers its configuration, later layers winning: the user's ``config.json``,
    ``opencode.json`` and ``opencode.jsonc`` (under ``$XDG_CONFIG_HOME`` or ``~/.config``), the
    file named by ``OPENCODE_CONFIG``, each ``opencode.json[c]`` from the Git root down to
    ``project``, the ``.opencode`` folders' (``~/.opencode``, then each from the Git root down,
    then ``OPENCODE_CONFIG_DIR``), the inline ``OPENCODE_CONFIG_CONTENT``, and last the managed
    ``opencode.json[c]`` of the system folder. A layer that cannot be read raises
    :class:`RouteError`: an override in it would go unseen. Configuration delivered another way
    (a remote ``.well-known`` or organization config, a macOS managed-preferences profile) is
    not visible here.
    """
    found: dict[str, str] = {}
    for config in _opencode_configs(project, environment, home):
        providers = config.get("provider")
        entry = providers.get(provider) if isinstance(providers, dict) else None
        if not isinstance(entry, dict):
            continue
        options = entry.get("options")
        models = entry.get("models")
        model_entry = models.get(model) if isinstance(models, dict) else None
        model_provider = model_entry.get("provider") if isinstance(model_entry, dict) else None
        candidates = {
            "options.baseURL": options.get("baseURL") if isinstance(options, dict) else None,
            "api": entry.get("api"),
            f"models.{model}.provider.api": (
                model_provider.get("api") if isinstance(model_provider, dict) else None
            ),
        }
        for key, value in candidates.items():
            if isinstance(value, str) and value:
                found[key] = value
    return found


def _opencode_managed_dir(environment: Mapping[str, str], platform: str | None = None) -> Path:
    """The folder an administrator puts OpenCode's managed configuration in."""
    system = sys.platform if platform is None else platform
    if system == "darwin":
        return Path("/Library/Application Support/opencode")
    if system == "win32":
        return Path(environment.get("ProgramData") or "C:/ProgramData") / "opencode"
    return Path("/etc/opencode")


def _opencode_configs(
    project: Path, environment: Mapping[str, str], home: Path | None
) -> Iterator[dict[str, Any]]:
    """OpenCode's configuration layers, lowest precedence first."""
    xdg = environment.get("XDG_CONFIG_HOME")
    user = (Path(xdg) if xdg else _home(home) / ".config") / "opencode"
    paths = [user / "config.json", user / "opencode.json", user / "opencode.jsonc"]
    if environment.get("OPENCODE_CONFIG"):
        paths.append(Path(environment["OPENCODE_CONFIG"]))
    folders = list(reversed(_up_to_git_root(project)))
    for folder in folders:
        paths += [folder / "opencode.json", folder / "opencode.jsonc"]
    directories = [folder / ".opencode" for folder in folders]
    with suppress(RouteError):  # without a home folder, ~/.opencode cannot be found
        directories.insert(0, _home(home) / ".opencode")
    if environment.get("OPENCODE_CONFIG_DIR"):
        directories.append(Path(environment["OPENCODE_CONFIG_DIR"]))
    for directory in directories:
        paths += [directory / "opencode.json", directory / "opencode.jsonc"]
    yield from _opencode_files(paths)
    inline = environment.get("OPENCODE_CONFIG_CONTENT", "").strip()
    if inline:
        yield _opencode_config(inline, "OPENCODE_CONFIG_CONTENT")
    managed = _opencode_managed_dir(environment)
    yield from _opencode_files([managed / "opencode.json", managed / "opencode.jsonc"])


def _opencode_files(paths: list[Path]) -> Iterator[dict[str, Any]]:
    for path in paths:
        if path.exists():
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as error:
                raise RouteError(f"cannot read {path}: {error}") from error
            yield _opencode_config(text, str(path))


def _opencode_config(text: str, where: str) -> dict[str, Any]:
    try:
        config = json.loads(_trailing_commas(_comments(text)))
    except ValueError as error:
        raise RouteError(f"cannot read {where}: {error}") from error
    if not isinstance(config, dict):
        raise RouteError(f"{where} is not a JSON object")
    return config


def _up_to_git_root(project: Path) -> list[Path]:
    """``project`` and its parents up to the first one holding ``.git``, nearest first."""
    start = project.resolve()
    folders: list[Path] = []
    for folder in (start, *start.parents):
        folders.append(folder)
        if (folder / ".git").exists():
            return folders
    return [start]


# A string, a block comment or a line comment, so that a comment marker inside a string (the
# ``//`` of a URL) is never taken for one.
_JSONC_TOKENS = re.compile(r'"(?:\\.|[^"\\])*"|/\*.*?\*/|//[^\n]*', re.DOTALL)
_JSONC_COMMA = re.compile(r'("(?:\\.|[^"\\])*")|,(?=\s*[}\]])')


def _comments(text: str) -> str:
    """``text`` without ``//`` and ``/* */`` comments (OpenCode reads ``opencode.jsonc``)."""
    return _JSONC_TOKENS.sub(lambda m: m.group(0) if m.group(0).startswith('"') else " ", text)


def _trailing_commas(text: str) -> str:
    """``text`` without a comma before a closing bracket, outside strings."""
    return _JSONC_COMMA.sub(lambda m: m.group(1) or "", text)


def _unique(*companies: str | None) -> tuple[str, ...]:
    """The companies in order, without repeats or gaps."""
    seen: list[str] = []
    for company in companies:
        if company and company not in seen:
            seen.append(company)
    return tuple(seen)


def _home(home: Path | None) -> Path:
    if home is not None:
        return home
    try:
        return Path.home()
    except RuntimeError as error:
        raise RouteError(f"cannot find the home folder: {error}") from error


def _claude_settings(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeDecodeError, ValueError) as error:
        raise RouteError(f"cannot read {path}: {error}") from error
    if not isinstance(data, dict):
        raise RouteError(f"{path} is not a JSON object")
    block = data.get("env", {})
    if not isinstance(block, dict):
        raise RouteError(f"the env block of {path} is not an object")
    return data


def _settings_env(path: Path) -> dict[str, str]:
    """The ``env`` block of a Claude Code settings file; empty when there is no file."""
    block = _claude_settings(path).get("env", {})
    return {str(key): str(value) for key, value in block.items()}


def _truthy(value: str | None) -> bool:
    """Whether a switch is on: anything but ``0``, ``false``, ``no`` or empty, in any case."""
    return value is not None and value.strip().lower() not in ("", "0", "false", "no")


def _host_in(url: str, domain: str, *, allow_apex: bool = False) -> bool:
    """Whether ``url`` points at a subdomain of ``domain``, such as ``api.`` + ``domain``.

    ``allow_apex`` accepts ``domain`` itself too, for a provider whose own address has no
    subdomain (``chatgpt.com``).
    """
    host = (urlparse(url).hostname or "").lower()
    return host.endswith(f".{domain}") or (allow_apex and host == domain)
