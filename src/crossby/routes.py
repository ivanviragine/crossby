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
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from crossby.models.ai import AIToolID

__all__ = ["Route", "RouteError", "company_name", "family_of", "route"]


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
        (r"llama", "meta"),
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

# Claude Code's cloud-provider switches, in the order they are checked, and who they add.
_CLAUDE_CLOUDS = (
    ("CLAUDE_CODE_USE_BEDROCK", "amazon"),
    ("CLAUDE_CODE_USE_VERTEX", "google"),
    ("CLAUDE_CODE_USE_FOUNDRY", "microsoft"),
)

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
    if tool in (AIToolID.ANTIGRAVITY_CLI, AIToolID.ANTIGRAVITY):
        return _antigravity(model)
    if tool in _GATEWAYS:
        return _gateway(tool, model)
    raise RouteError(f"no known route for {tool.value}")


def _claude(
    model: str | None, project: Path, environment: Mapping[str, str], home: Path | None
) -> Route:
    source = "Claude Code settings and environment"
    family = family_of(model)
    if family not in (None, "anthropic"):
        raise RouteError(f"Claude Code sends prompts to Anthropic, not to {family} ({model!r})")
    settings: dict[str, str] = {}
    for path in (
        _home(home) / ".claude" / "settings.json",
        project / ".claude" / "settings.json",
        project / ".claude" / "settings.local.json",
    ):
        settings.update(_settings_env(path))
    merged = {**settings, **environment}

    for variable, company in _CLAUDE_CLOUDS:
        if _truthy(merged.get(variable)):
            return Route("anthropic", (company, "anthropic"), source)
    base_url = merged.get("ANTHROPIC_BASE_URL")
    if base_url and not _host_in(base_url, "anthropic.com"):
        raise RouteError(f"ANTHROPIC_BASE_URL {base_url!r} is not an Anthropic address")
    return Route("anthropic", ("anthropic",), source)


def _codex(model: str | None, environment: Mapping[str, str], home: Path | None) -> Route:
    codex_home = environment.get("CODEX_HOME")
    config_path = (Path(codex_home) if codex_home else _home(home) / ".codex") / "config.toml"
    config: dict[str, Any] = {}
    if config_path.exists():
        try:
            config = tomllib.loads(config_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
            raise RouteError(f"cannot read {config_path}: {error}") from error

    provider = config.get("model_provider", "openai")
    if provider != "openai":
        raise RouteError(f"Codex model_provider is {provider!r}, not openai ({config_path})")
    base_url = environment.get("OPENAI_BASE_URL") or config.get("openai_base_url")
    if base_url and not _host_in(str(base_url), "openai.com"):
        raise RouteError(f"Codex base URL {str(base_url)!r} is not an OpenAI address")
    family = family_of(model)
    if family not in (None, "openai"):
        raise RouteError(f"Codex sends prompts to OpenAI, not to {family} ({model!r})")
    source = str(config_path) if config_path.exists() else "Codex defaults"
    return Route("openai", ("openai",), source)


def _antigravity(model: str | None) -> Route:
    if not model:
        return Route("google", ("google",), "Antigravity defaults")
    family = family_of(model)
    if family is None:
        raise RouteError(f"cannot tell which company's model {model!r} is")
    return Route(family, _unique("google", family), "the model name")


def _gateway(tool: AIToolID, model: str | None) -> Route:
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
    family = family_of(model)
    if family is None:
        raise RouteError(f"cannot tell which company's model {model!r} is")
    companies = _unique(_GATEWAYS[tool], provider_company, family)
    return Route(family, companies, "the model name")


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


def _settings_env(path: Path) -> dict[str, str]:
    """The ``env`` block of a Claude Code settings file; empty when there is no file."""
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as error:
        raise RouteError(f"cannot read {path}: {error}") from error
    if not isinstance(data, dict):
        raise RouteError(f"{path} is not a JSON object")
    block = data.get("env", {})
    if not isinstance(block, dict):
        raise RouteError(f"the env block of {path} is not an object")
    return {str(key): str(value) for key, value in block.items()}


def _truthy(value: str | None) -> bool:
    """Whether a switch is on: anything but ``0``, ``false``, ``no`` or empty, in any case."""
    return value is not None and value.strip().lower() not in ("", "0", "false", "no")


def _host_in(url: str, domain: str) -> bool:
    """Whether ``url`` points at a subdomain of ``domain``, such as ``api.`` + ``domain``."""
    host = (urlparse(url).hostname or "").lower()
    return host.endswith(f".{domain}")
