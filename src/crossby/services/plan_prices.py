"""Offline US monthly list prices for individual subscriptions, never invoices."""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal

from crossby.models.usage import AccountUsage, UsageStatus

CHECKED = "2026-12-29"


@dataclass(frozen=True)
class ListPrice:
    plan: str
    usd: Decimal
    url: str


_PRO = "https://help.openai.com/en/articles/9793128-about-chatgpt-pro-tiers"
_CLAUDE = "https://claude.com/pricing"
_GROK = "https://docs.x.ai/x-subscription/pricing"
_COPILOT = "https://docs.github.com/en/copilot/get-started/plans"
_GOOGLE = (
    "https://storage.googleapis.com/gweb-uniblog-publish-prod/documents/"
    "Alphabet_Investor_Presentation.pdf#page=12"
)
_CURSOR = "https://forum.cursor.com/t/usage-limits-detail/135512"
_OPENCODE = "https://opencode.ai/console/go"

# Match exact tier names within one tool. In particular, + is significant.
_PRICES = {
    "codex": (
        ListPrice("Go", Decimal(8), "https://openai.com/index/introducing-chatgpt-go/"),
        ListPrice(
            "Plus", Decimal(20), "https://help.openai.com/en/articles/6950777-what-is-chatgpt-plus"
        ),
        ListPrice("Pro 100", Decimal(100), _PRO),
        ListPrice("Pro 200", Decimal(200), _PRO),
        ListPrice("Pro 500", Decimal(500), _PRO),
    ),
    "grok": (
        ListPrice("Plus", Decimal(8), _GROK),
        ListPrice("Premium", Decimal(30), _GROK),
        ListPrice("Super", Decimal(100), _GROK),
        ListPrice("Ultra", Decimal(200), _GROK),
    ),
    "claude": (
        ListPrice("Pro", Decimal(20), _CLAUDE),
        ListPrice("Max", Decimal(100), _CLAUDE),
        ListPrice("Ultra", Decimal(200), _CLAUDE),
    ),
    "copilot": (
        ListPrice("Pro", Decimal(10), _COPILOT),
        ListPrice("Pro+", Decimal(39), _COPILOT),
        ListPrice("Max", Decimal(100), _COPILOT),
    ),
    "antigravity-cli": (
        ListPrice(
            "Google AI Plus",
            Decimal("7.99"),
            "https://blog.google/products-and-platforms/products/google-one/"
            "google-ai-plus-availability/",
        ),
        ListPrice("Google AI Pro", Decimal("19.99"), _GOOGLE),
        ListPrice("Google AI Ultra 5x", Decimal("99.99"), _GOOGLE),
        ListPrice("Google AI Ultra 20x", Decimal("199.99"), _GOOGLE),
    ),
    "opencode": (
        ListPrice("Go", Decimal(10), _OPENCODE),
        ListPrice("Go Plus", Decimal(40), _OPENCODE),
    ),
    "cursor": (
        ListPrice("Pro", Decimal(20), _CURSOR),
        ListPrice("Pro+", Decimal(60), _CURSOR),
        ListPrice("Ultra", Decimal(200), "https://cursor.com/blog/new-tier"),
    ),
}
# Shared menus describe available tiers, not evidence of a particular IDE account.
_PRICES["vscode"] = _PRICES["copilot"]
_PRICES["antigravity"] = _PRICES["antigravity-cli"]
_PRICES["cursor"] += tuple(tier for tier in _PRICES["grok"] if tier.plan != "Ultra")

_TOOL_ALIASES = {"antigravity": "antigravity-cli", "vscode": "copilot"}
_PREFIXES = {
    "codex": "chatgpt",
    "copilot": "copilot",
    "grok": "grok",
    "opencode": "opencode",
    "claude": "claude",
    "cursor": "cursor",
}
_ALIASES = {
    "codex": {"prolite": "pro100", "pro": "pro200", "promax": "pro500"},
    "antigravity-cli": {
        "plus": "googleaiplus",
        "pro": "googleaipro",
        "ultra5x": "googleaiultra5x",
        "ultra20x": "googleaiultra20x",
    },
    "cursor": {"proplus": "pro+"},
    "opencode": {"go+": "goplus"},
    "claude": {"max5x": "max", "max20x": "ultra"},
    "copilot": {"proplus": "pro+"},
}


def lookup(tool: str, plan: str) -> ListPrice | None:
    key = re.sub(r"[ _-]+", "", plan.casefold())
    family = _TOOL_ALIASES.get(tool, tool)
    if prefix := _PREFIXES.get(family):
        key = key.removeprefix(prefix)
    key = _ALIASES.get(family, {}).get(key, key)
    return next(
        (p for p in _PRICES.get(tool, ()) if p.plan.casefold().replace(" ", "") == key),
        None,
    )


def detected_price(tool: str, reading: AccountUsage) -> ListPrice | None:
    if reading.status not in (UsageStatus.AVAILABLE, UsageStatus.PARTIAL):
        return None
    names = [reading.plan, *(w.plan for w in reading.windows)]
    prices = {lookup(tool, name) for name in names if name}
    return prices.pop() if len(prices) == 1 else None


def price_info(tool: str, reading: AccountUsage) -> dict[str, str] | None:
    price = detected_price(tool, reading)
    if not price:
        return None
    return {
        "plan": price.plan,
        "plan_source": "provider",
        "monthly_usd": str(price.usd),
        "price_source": "public",
        "price_checked": CHECKED,
        "price_url": price.url,
    }
