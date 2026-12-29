"""Read-only estimates. Never write derived costs to the usage ledger."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Sequence
from datetime import UTC, date, datetime
from decimal import Decimal
from statistics import median
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator

from crossby.models.usage_history import UsageAttempt, UsageHistoryReport
from crossby.services.capacity import _overlaps
from crossby.services.usage_stats import _key, groups

Row = dict[str, Any]
_TEST = re.compile(r"(?:^|[/\\])pytest-(?:of-[^/\\]+|\d+)(?:[/\\]|$)")


class Plan(BaseModel):
    """One explicitly priced period, from an inclusive to an exclusive UTC day."""

    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    tool: str = Field(min_length=1, pattern=r"^[a-z0-9-]+$")
    start: date
    end: date
    fee_usd: float = Field(ge=0, le=1_000_000)
    used_percent: float = Field(ge=0, le=100)
    pool_key: str | None = Field(default=None, min_length=1)
    window_id: str | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def valid(self) -> Plan:
        if self.start >= self.end or bool(self.pool_key) != bool(self.window_id):
            raise ValueError("Expected an ordered period and either both quota keys or neither")
        return self


def _price(a: UsageAttempt) -> Decimal | None:
    u = a.usage
    if u and u.scope == "invocation" and u.reported_cost_usd is not None:
        return Decimal(str(u.reported_cost_usd))
    return None


def _allocation(
    plan: Plan, calls: list[UsageAttempt], history: Sequence[UsageAttempt]
) -> tuple[str, dict[str, Decimal]]:
    fee = Decimal(str(plan.fee_usd)) / 100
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

    weights = {
        a.attempt_id: Decimal(a.usage.total_tokens or 0)
        if a.usage and a.usage.scope == "invocation"
        else Decimal(0)
        for a in calls
    }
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


def estimates(
    calls: list[UsageAttempt], plans_json: bytes, *, history: Sequence[UsageAttempt] | None = None
) -> dict[str, Row]:
    try:
        plans = TypeAdapter(list[Plan]).validate_json(plans_json)
    except ValueError as exc:
        raise ValueError("Invalid plan JSON. Check dates, quota keys, price and percent.") from exc
    result = {}
    ends: dict[str, date] = {}
    for plan in sorted(plans, key=lambda p: p.start):
        if ends.get(plan.tool, date.min) > plan.start:
            raise ValueError("Overlapping periods for the same tool")
        ends[plan.tool] = plan.end
        period = [
            a
            for a in calls
            if a.tool.value == plan.tool and plan.start <= a.started_at.date() < plan.end
        ]
        method, allocated = _allocation(plan, period, history if history is not None else calls)
        for a in period:
            if _price(a) is None and a.attempt_id in allocated:
                result[a.attempt_id] = dict(
                    method=method,
                    estimated_usd=str(allocated[a.attempt_id]),
                    samples=len(allocated),
                    basis="subscription_allocation",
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
                estimated_usd=str(median(amount for _, amount in matches)),
                samples=len(matches),
                basis=basis,
            )
    for a in calls:
        if (
            _price(a) is None
            and a.attempt_id not in result
            and (peer := medians.get(_peer(a)))
            and _key(a, "basis") in {None, peer["basis"]}
        ):
            result[a.attempt_id] = peer
    return result


def insights(
    report: UsageHistoryReport,
    by: str,
    *,
    history: UsageHistoryReport,
    plans_json: bytes,
    include_tests: bool,
    members: bool,
) -> Row:
    def visible(a: UsageAttempt) -> bool:
        return include_tests or not _TEST.search(str(a.project))

    calls = tuple(a for a in report.attempts if visible(a))
    rows = groups(report.model_copy(update={"attempts": calls}), by)
    prices = estimates(
        [a for a in history.attempts if visible(a)], plans_json, history=history.attempts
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
        row.update(
            estimated=len(inferred),
            estimated_usd=str(sum(Decimal(e["estimated_usd"]) for e in inferred))
            if inferred
            else None,
            methods=dict(Counter(e["method"] for e in inferred)),
            estimate_bases=dict(Counter(e["basis"] for e in inferred)),
            unpriced=len(items) - row["metrics"]["reported_cost_usd"]["reported"] - len(inferred),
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
