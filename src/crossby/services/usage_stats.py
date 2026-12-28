"""Grouping across projects without charging a session or a mixed call twice."""

from collections import Counter, defaultdict
from decimal import Decimal
from math import ceil
from statistics import median
from typing import Any

from crossby.models.usage_history import UsageAttempt, UsageHistoryReport

FIELDS = (
    "input_tokens",
    "output_tokens",
    "cached_tokens",
    "cache_creation_tokens",
    "reasoning_tokens",
    "total_tokens",
    "premium_requests",
    "tool_steps",
    "reported_cost_usd",
)
GROUPS = (
    "day",
    "project",
    "app",
    "workflow",
    "tool",
    "model",
    "effort",
    "requested_model",
    "route",
    "observed_model",
    "provider",
    "basis",
    "version",
)


def _key(a: UsageAttempt, by: str) -> str | None:
    detail = a.usage.details if a.usage else None
    if by == "day":
        return a.started_at.date().isoformat()
    if by == "requested_model":
        return detail.requested_model if detail else None
    if by == "route":
        return " → ".join(detail.route_companies) if detail and detail.route_companies else None
    if by == "observed_model":
        names = {m.model for m in detail.models} if detail else set()
        return next(iter(names)) if len(names) == 1 else "mixed" if names else None
    if by == "provider":
        return detail.provider if detail else None
    if by == "basis":
        return detail.cost_basis if detail else None
    if by == "version":
        return detail.installed_version if detail else None
    value = getattr(a, by)
    return str(value) if value else None


def groups(report: UsageHistoryReport, by: str) -> list[dict[str, Any]]:
    if by not in GROUPS:
        raise ValueError("Unsupported grouping")
    buckets: dict[str | None, list[UsageAttempt]] = defaultdict(list)
    for item in report.attempts:
        buckets[_key(item, by)].append(item)
    rows = []
    for key, runs in sorted(buckets.items(), key=lambda pair: pair[0] or ""):
        values: dict[str, list[Any]] = defaultdict(list)
        bases: Counter[str] = Counter()
        for a in runs:
            u = a.usage
            if not u or u.scope != "invocation":
                continue
            if u.reported_cost_usd is not None:
                bases[_key(a, "basis") or "unknown"] += 1
            for name in FIELDS:
                v = getattr(u, name, getattr(u.details, name, None))
                if v is not None:
                    values[name].append(v)
        seconds = sorted((a.finished_at - a.started_at).total_seconds() for a in runs)
        metrics = {}
        for name in FIELDS:
            data = values[name]
            amount = None
            if data:
                amount = (
                    str(sum(Decimal(str(x)) for x in data))
                    if name == "reported_cost_usd"
                    else sum(data)
                )
            metrics[name] = {"value": amount, "reported": len(data)}
        rows.append(
            {
                "key": key,
                "attempts": len(runs),
                "outcomes": dict(Counter(a.outcome for a in runs)),
                "median_seconds": median(seconds),
                "p90_seconds": seconds[ceil(0.9 * len(seconds)) - 1],
                "price_bases": dict(bases),
                "metrics": metrics,
            }
        )
    return rows
