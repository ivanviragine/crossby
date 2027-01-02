"""Offline standard text-token comparisons. Not billing or historical invoices."""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field

from crossby.models.usage_history import UsageAttempt

_CHECKED = "2027-01-02"
_OPENAI = "https://developers.openai.com/api/docs/pricing"
_GOOGLE = "https://ai.google.dev/gemini-api/docs/pricing"
_CLAUDE = "https://platform.claude.com/docs/en/about-claude/pricing"
_GROK = "https://cursor.com/docs/models"

# USD per million uncached input, output and cached input tokens.
_PUBLIC: dict[str, tuple[str, str, str, str]] = {
    "gpt-6.3-astra": ("8", "40", "0.40", _OPENAI),
    "gpt-6.2-astra": ("8", "40", "0.40", _OPENAI),
    "gpt-6.2-sol": ("2", "10", "0.10", _OPENAI),
    "gpt-6.1-sol": ("2", "10", "0.10", _OPENAI),
    "gpt-6.1-terra": ("1", "5", "0.05", _OPENAI),
    "gpt-6-astra": ("10", "50", "1", _OPENAI),
    "gpt-6-sol": ("2", "10", "0.20", _OPENAI),
    "gpt-6-luna": ("0.10", "0.50", "0.01", _OPENAI),
    "gpt-5.6-sol": ("5", "30", "0.50", _OPENAI),
    "gpt-5.6-terra": ("2", "12", "0.20", _OPENAI),
    "gpt-5.6-luna": ("0.20", "1.20", "0.02", _OPENAI),
    "gpt-5.5": ("5", "30", "0.50", _OPENAI),
    "gpt-5.4": ("2.50", "15", "0.25", _OPENAI),
    "gemini-4-carbon": ("4", "20", "0.20", _GOOGLE),
    "gemini-4-neon": ("3", "15", "0.15", _GOOGLE),
    "gemini-4-hydrogen": ("1.5", "7.5", "0.075", _GOOGLE),
    "gemini-helium": ("1.5", "7.5", "0.075", _GOOGLE),
    "gemini-3.8-flash": ("1.5", "7.5", "0.15", _GOOGLE),
    "claude-opus-5-6": ("4", "20", "0.20", _CLAUDE),
    "claude-opus-5-5": ("4", "20", "0.20", _CLAUDE),
    "claude-opus-5": ("5", "25", "0.50", _CLAUDE),
    "claude-opus-4-8": ("5", "25", "0.50", _CLAUDE),
    "claude-opus-4-7": ("5", "25", "0.50", _CLAUDE),
    "claude-opus-4-6": ("5", "25", "0.50", _CLAUDE),
    "claude-sonnet-5-6": ("2", "10", "0.10", _CLAUDE),
    "claude-sonnet-5-5": ("2", "10", "0.10", _CLAUDE),
    "claude-sonnet-5": ("2", "10", "0.20", _CLAUDE),
    "claude-haiku-5-5": ("0.10", "0.50", "0.01", _CLAUDE),
    "composer-2.5": ("0.5", "2.5", "0.2", _GROK),
    "grok-4.7": ("2", "6", "0.5", _GROK),
    "grok-4.6": ("2", "6", "0.5", _GROK),
    "grok-4.5": ("2", "6", "0.5", _GROK),
}

_Price = Annotated[float, Field(ge=0, le=1_000_000)]


class Rates(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    input: _Price
    output: _Price
    cached: _Price


def _canonical(model: str) -> str:
    name = model.casefold()
    if name.startswith(("claude-", "gemini-")):
        name = re.sub(r"-(?:low|medium|high|xhigh)$", "", name)
    return name.replace(".", "-") if name.startswith("claude-") else name


def token_estimate(a: UsageAttempt, rates: dict[str, Rates]) -> dict[str, Any] | None:
    u = a.usage
    if not u or u.scope != "invocation" or u.reported_cost_usd is not None:
        return None
    if u.input_tokens is None or u.output_tokens is None:
        return None
    # An observed model takes precedence over a requested alias. Never charge
    # a mixed-model invocation at the rate of just one of its participants.
    models = u.details.models if u.details else ()
    if len(models) > 1:
        return None
    model = models[0].model if models else a.model
    if not model:
        return None
    name = _canonical(model)
    manual = rates.get(model) or rates.get(name)
    if manual:
        inp, out, read = (str(manual.input), str(manual.output), str(manual.cached))
        source = {"price_source": "manual_api"}
    elif name in _PUBLIC:
        inp, out, read, url = _PUBLIC[name]
        source = {"price_source": "api", "price_url": url, "price_checked": _CHECKED}
    else:
        return None
    cached = u.cached_tokens or 0
    fresh = u.input_tokens
    # Native Codex JSON and Grok ledgers include cache reads. Codex's
    # terminal footer explicitly prints "input (+ cached)". The Grok
    # headless result without a total instead reports separate cache reads.
    inclusive = a.tool.value == "codex" and u.source not in {
        "crossby.implementation_transcript",
        "crossby.plan_transcript",
    }
    if a.tool.value == "grok":
        separate = (
            u.total_tokens is None and u.source in {"grok result", "crossby.headless_session"}
        ) or (cached > 0 and u.total_tokens == fresh + u.output_tokens + cached)
        inclusive = not separate
    if inclusive:
        fresh -= cached
    if fresh < 0 or fresh + cached + u.output_tokens == 0:
        return None
    # Reasoning and total counters are breakdowns, not extra tokens.
    amount = (
        fresh * Decimal(inp) + u.output_tokens * Decimal(out) + cached * Decimal(read)
    ) / 1_000_000
    if amount > 1_000_000:
        return None
    return dict(
        method="api_tokens",
        basis="api_equivalent",
        cost_source="calculated",
        estimated_usd=str(amount),
        samples=1,
        rate_model=model,
        **source,
    )
