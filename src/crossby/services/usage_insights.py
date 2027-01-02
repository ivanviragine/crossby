"""Read-only estimates. Never write derived costs to the usage ledger."""

from __future__ import annotations

import calendar
import os
import re
from collections import Counter, defaultdict
from collections.abc import Sequence
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from statistics import median
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator

from crossby.models.usage_history import UsageAttempt, UsageHistoryReport
from crossby.services.capacity import _overlaps
from crossby.services.plan_prices import CHECKED, ListPrice, detected_price, lookup
from crossby.services.token_prices import Rates, token_estimate
from crossby.services.usage_history import query_usage_attempts, resolve_usage_project
from crossby.services.usage_stats import _key, groups

Row = dict[str, Any]
_TEST = re.compile(r"(?:^|[/\\])pytest-(?:of-[^/\\]+|\d+)(?:[/\\]|$)")


class Plan(BaseModel):
    """One attributed share, from an inclusive to an exclusive UTC day."""

    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    tool: str = Field(min_length=1, pattern=r"^[a-z0-9-]+$")
    start: date
    end: date
    plan: str | None = Field(default=None, min_length=1, max_length=100)
    fee_usd: float | None = Field(default=None, ge=0, le=1_000_000)
    used_percent: float = Field(ge=0, le=100)
    pool_key: str | None = Field(default=None, min_length=1)
    window_id: str | None = Field(default=None, min_length=1)

    repeat_monthly: bool = False
    detected: bool = False

    @model_validator(mode="after")
    def valid(self) -> Plan:
        if self.start >= self.end or bool(self.pool_key) != bool(self.window_id):
            raise ValueError("Expected an ordered period and either both quota keys or neither")
        if self.fee_usd is None or self.repeat_monthly:
            start, end = self.start, self.end
            months = (end.year - start.year) * 12 + end.month - start.month
            last = calendar.monthrange(end.year, end.month)[1]
            if months != 1 or end.day != min(start.day, last):
                raise ValueError("List prices require one monthly billing cycle")
            if self.pool_key:
                raise ValueError("Quota windows require a non-recurring fee")
        return self


class Pricing(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    plans: list[Plan] = Field(default_factory=list)
    rates: dict[str, Rates] = Field(default_factory=dict)


def pricing_path() -> Path:
    root = Path(os.environ.get("XDG_CONFIG_HOME", ""))
    return (root if root.is_absolute() else Path.home() / ".config") / "crossby" / "pricing.json"


def _cycle(anchor: date, month: int) -> date:
    year, index = divmod(month, 12)
    return date(year, index + 1, min(anchor.day, calendar.monthrange(year, index + 1)[1]))


def _periods(plan: Plan, calls: list[UsageAttempt]) -> list[Plan]:
    if not plan.repeat_monthly:
        return [plan]
    # Anchor every month to the original day, including after a short February.
    periods: dict[date, Plan] = {}
    for a in calls:
        day = a.started_at.date()
        if a.tool.value != plan.tool or day < plan.start:
            continue
        month = day.year * 12 + day.month - 1
        if day < _cycle(plan.start, month):
            month -= 1
        start = _cycle(plan.start, month)
        periods[start] = plan.model_copy(
            update={"start": start, "end": _cycle(plan.start, month + 1)}
        )
    return list(periods.values())


def _detect(plan: Plan) -> ListPrice | None:
    from crossby.ai_tools.account_usage import USAGE_TOOLS, read_account_usage

    today = datetime.now(UTC).date()
    if not plan.start <= today < plan.end:
        raise ValueError(
            "Current plan detection requires a current period. Specify plan or fee_usd."
        )
    tool = next((t for t in USAGE_TOOLS if t.value == plan.tool), None)
    if tool is None:
        return None
    return next(
        (
            detected_price(k.value, reading)
            for k, reading in read_account_usage([tool])
            if k == tool
        ),
        None,
    )


def _fee(plan: Plan) -> tuple[Decimal, Row]:
    if plan.fee_usd is not None:
        return Decimal(str(plan.fee_usd)), {"price_source": "manual"}
    if plan.plan:
        price = lookup(plan.tool, plan.plan)
    else:
        raise ValueError(f"Supply plan or fee_usd for {plan.tool}, or use --detect-plans.")
    if not price:
        raise ValueError(f"No unambiguous public price for {plan.tool}. Supply plan or fee_usd.")
    return price.usd, {
        "price_source": "public",
        "plan": price.plan,
        "plan_source": "provider" if plan.detected else "manual",
        "price_checked": CHECKED,
        "price_url": price.url,
    }


def _weight(a: UsageAttempt) -> Decimal:
    u = a.usage
    if not u or u.scope != "invocation":
        return Decimal(0)
    if u.total_tokens is not None:
        return Decimal(u.total_tokens)
    if u.input_tokens is not None and u.output_tokens is not None:
        return Decimal(u.input_tokens + u.output_tokens)
    return Decimal(0)


def _price(a: UsageAttempt) -> Decimal | None:
    u = a.usage
    if u and u.scope == "invocation" and u.reported_cost_usd is not None:
        return Decimal(str(u.reported_cost_usd))
    return None


def _allocation(
    plan: Plan, calls: list[UsageAttempt], history: Sequence[UsageAttempt], fee_usd: Decimal
) -> tuple[str, dict[str, Decimal]]:
    fee = fee_usd / 100
    used = Decimal(str(plan.used_percent))
    if plan.pool_key:
        points = {
            a.attempt_id: Decimal(str(q.quantity))
            for a in calls
            for q in a.quota_charges
            if q.unit == "percentage_points"
            and (
                q.source == "native_charge"
                or not _overlaps(a, q.observed_from, q.observed_to, history)
            )
            and q.pool_key == plan.pool_key
            and q.window_id == plan.window_id
            and plan.start <= q.observed_from.astimezone(UTC).date()
            and q.observed_to.astimezone(UTC).date() < plan.end
        }
        if sum(points.values()) > used:
            raise ValueError("Measured quota exceeds the specified period usage")
        return "quota_points", {k: v * fee for k, v in points.items()}

    weights = {a.attempt_id: _weight(a) for a in calls}
    method = "plan_tokens"
    if not all(weights.values()):
        method = "plan_seconds"
        weights = {
            a.attempt_id: Decimal(str((a.finished_at - a.started_at).total_seconds()))
            for a in calls
        }
    if not all(weights.values()):
        method = "plan_calls"
        weights = dict.fromkeys(weights, Decimal(1))
    total = sum(weights.values())
    return method, {k: fee * used * v / total for k, v in weights.items()}


def _peer(a: UsageAttempt) -> tuple[object, ...]:
    detail = a.usage.details if a.usage else None
    return (
        a.app,
        a.workflow,
        a.tool,
        a.model,
        a.effort,
        a.outcome,
        _key(a, "provider"),
        _key(a, "route"),
        tuple(sorted(m.model for m in detail.models)) if detail else (),
    )


def parse_pricing(raw: bytes, *, detect_plans: bool = False) -> Pricing:
    """Resolve a current tier once, before expanding recurring allocations."""
    try:
        data = TypeAdapter(list[Plan] | Pricing).validate_json(raw)
    except ValueError as exc:
        raise ValueError(
            "Invalid plan JSON. Check dates, quota keys, price, rates and percent. "
            "Public prices and recurring fees require one monthly cycle. "
            "Use fee_usd for custom periods or quota windows."
        ) from exc
    config = Pricing(plans=data) if isinstance(data, list) else data
    ends: dict[str, date] = {}
    for plan in sorted(config.plans, key=lambda p: p.start):
        if ends.get(plan.tool, date.min) > plan.start:
            raise ValueError("Overlapping periods for the same tool")
        ends[plan.tool] = date.max if plan.repeat_monthly else plan.end
    for plan in config.plans:
        if plan.plan is None and plan.fee_usd is None and detect_plans:
            price = _detect(plan)
            if not price:
                raise ValueError(
                    f"No unambiguous public price for {plan.tool}. Supply plan or fee_usd."
                )
            plan.plan = price.plan
            plan.detected = True
        _fee(plan)
    return config


def estimates(
    calls: list[UsageAttempt],
    plans_json: bytes,
    *,
    history: Sequence[UsageAttempt] | None = None,
    detect_plans: bool = False,
) -> dict[str, Row]:
    config = parse_pricing(plans_json, detect_plans=detect_plans)
    result = {}
    for plan in (p for item in config.plans for p in _periods(item, calls)):
        fee, source = _fee(plan)
        period = [
            a
            for a in calls
            if a.tool.value == plan.tool and plan.start <= a.started_at.date() < plan.end
        ]
        method, allocated = _allocation(
            plan, period, history if history is not None else calls, fee
        )
        for a in period:
            if _price(a) is None and a.attempt_id in allocated:
                result[a.attempt_id] = dict(
                    method=method,
                    estimated_usd=str(allocated[a.attempt_id]),
                    samples=len(allocated),
                    basis="subscription_allocation",
                    cost_source="calculated",
                    fee_usd=str(fee),
                    **source,
                )

    peers: dict[tuple[object, ...], list[tuple[str | None, Decimal]]] = defaultdict(list)
    for a in calls:
        if a.model and (price := _price(a)) is not None:
            peers[_peer(a)].append((_key(a, "basis"), price))
    medians = {}
    for key, matches in peers.items():
        basis = matches[0][0]
        if (
            len(matches) >= 5
            and basis
            and basis not in {"unknown", "mixed"}
            and all(b == basis for b, _ in matches)
        ):
            medians[key] = dict(
                method="peer_median",
                cost_source="calculated",
                price_source="history",
                estimated_usd=str(median(amount for _, amount in matches)),
                samples=len(matches),
                basis=basis,
            )
    for a in calls:
        if a.attempt_id in result or _price(a) is not None:
            continue
        if (comparison := token_estimate(a, config.rates)) is not None:
            result[a.attempt_id] = comparison
        elif (peer := medians.get(_peer(a))) and _key(a, "basis") in {None, peer["basis"]}:
            result[a.attempt_id] = peer
    return result


def _gap(a: UsageAttempt) -> str:
    u = a.usage
    if not u:
        return "missing_usage"
    if u.scope != "invocation":
        return "session_only"
    if u.details and len(u.details.models) > 1:
        return "multiple_models"
    if not a.model and not (u.details and u.details.models):
        return "missing_model"
    if u.input_tokens is None or u.output_tokens is None:
        return "missing_tokens"
    if not (u.input_tokens or u.output_tokens or u.cached_tokens):
        return "empty_counters"
    return "no_matching_rate_or_inconsistent_counters"


def cost_coverage(reported: int, methods: dict[str, int], unknown: int) -> Row:
    """Confidence describes the evidence used. It is not a probability."""
    calculated = sum(methods.values())
    counts = {"provider": reported, "calculated": calculated, "unknown": unknown}
    total = sum(counts.values())
    return dict(
        attempts=total,
        counts=counts,
        percentages={k: round(100 * n / total, 1) if total else None for k, n in counts.items()},
        confidence={
            "reported": reported,
            "modeled": sum(
                n for m, n in methods.items() if m in {"api_tokens", "quota_points", "plan_tokens"}
            ),
            "rough": sum(
                n
                for m, n in methods.items()
                if m not in {"api_tokens", "quota_points", "plan_tokens"}
            ),
            "unknown": unknown,
        },
    )


def usage_insights(
    *,
    app: str | None = None,
    project: Path | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    by: str = "tool",
    members: bool = False,
    include_tests: bool = False,
    plans_json: bytes | None = None,
    detect_plans: bool = False,
) -> Row:
    """Compute current and historical costs in memory before selecting a scope.

    Member exports contain private identifiers and prices. Default reads are offline.
    """
    if any(t is not None and t.utcoffset() is None for t in (since, until)):
        raise ValueError("Usage history dates require a timezone")
    if since and until and since >= until:
        raise ValueError("Usage history since must precede until")
    root = resolve_usage_project(project) if project else None
    history = query_usage_attempts(include_details=True)
    selected = history.model_copy(
        update={
            "attempts": tuple(
                a
                for a in history.attempts
                if (app is None or app == a.app)
                and (root is None or root == a.project)
                and (since is None or since <= a.started_at)
                and (until is None or a.started_at < until)
            )
        }
    )
    if plans_json is None:
        path = pricing_path()
        plans_json = path.read_bytes() if path.is_file() else b"[]"
    return insights(
        selected,
        by,
        history=history,
        plans_json=plans_json,
        include_tests=include_tests,
        members=members,
        detect_plans=detect_plans,
    )


def insights(
    report: UsageHistoryReport,
    by: str,
    *,
    history: UsageHistoryReport,
    plans_json: bytes,
    include_tests: bool,
    members: bool,
    detect_plans: bool = False,
) -> Row:
    def visible(a: UsageAttempt) -> bool:
        return include_tests or not _TEST.search(str(a.project))

    calls = tuple(a for a in report.attempts if visible(a))
    rows = groups(report.model_copy(update={"attempts": calls}), by)
    prices = estimates(
        [a for a in history.attempts if visible(a)],
        plans_json,
        history=history.attempts,
        detect_plans=detect_plans,
    )
    buckets: dict[str | None, list[UsageAttempt]] = defaultdict(list)
    for a in calls:
        buckets[_key(a, by)].append(a)
    for row in rows:
        items = buckets[row["key"]]
        inferred = [
            prices[a.attempt_id] for a in items if a.attempt_id in prices and _price(a) is None
        ]
        known = [_price(a) for a in items if a.outcome != "succeeded"]
        amounts = [v for v in known if v is not None]
        sources: dict[str, Decimal] = {}
        reported = row["metrics"]["reported_cost_usd"]["value"]
        if reported is not None:
            sources["provider"] = Decimal(reported)
        for est in inferred:
            name = "calculated_" + est["price_source"]
            sources[name] = sources.get(name, Decimal(0)) + Decimal(est["estimated_usd"])
        methods = dict(Counter(e["method"] for e in inferred))
        price_count = row["metrics"]["reported_cost_usd"]["reported"]
        unknown = len(items) - price_count - len(inferred)
        row.update(
            coverage=cost_coverage(price_count, methods, unknown),
            gaps=dict(
                Counter(_gap(a) for a in items if _price(a) is None and a.attempt_id not in prices)
            ),
            cost_sources={k: str(v) for k, v in sources.items()},
            estimated=len(inferred),
            estimated_usd=str(sum(Decimal(e["estimated_usd"]) for e in inferred))
            if inferred
            else None,
            methods=methods,
            estimate_bases=dict(Counter(e["basis"] for e in inferred)),
            unpriced=unknown,
            unsuccessful=dict(
                attempts=len(known),
                priced=len(amounts),
                reported_usd=str(sum(amounts)) if amounts else None,
            ),
        )
    output: Row = dict(
        version=1,
        generated_at=datetime.now(UTC).isoformat(),
        group_by=by,
        excluded_tests=len(report.attempts) - len(calls),
        skipped_records=report.skipped_records,
        estimation_skipped_records=history.skipped_records,
        groups=rows,
    )
    if members:
        output["estimates"] = [
            dict(
                attempt_id=a.attempt_id,
                app=a.app,
                workflow=a.workflow,
                model=a.model,
                tool=a.tool.value,
                started_at=a.started_at.isoformat(),
                **prices[a.attempt_id],
            )
            for a in calls
            if a.attempt_id in prices and _price(a) is None
        ]
    return output
