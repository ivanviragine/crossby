"""Inspect a local, frozen owner projection without ever extending its subtotal."""

from __future__ import annotations

import json
from decimal import Decimal, DecimalException
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from crossby.models.usage_history import UsageAttempt
from crossby.services.usage_history import query_usage_attempts
from crossby.services.usage_stats import groups


class _Record(BaseModel):
    model_config = ConfigDict(strict=True)


class _Member(_Record):
    attempt_id: str = Field(min_length=1)
    status: str
    reported_cost_usd: str | None


class _Cost(_Record):
    amount: str | None
    reported: int = Field(ge=0)
    unit: Literal["USD"]


class _Metrics(_Record):
    reported_cost_usd: _Cost


class _Summary(_Record):
    version: Literal[1]
    owner: Literal["magoo", "comitia"]
    run: int = Field(gt=0)
    segment: Literal["review", "panel"]
    revision: int = Field(ge=0)
    scope: Literal["invocation"]
    source: Literal["owner"]
    frozen: bool
    returned: int = Field(ge=0)
    uncertain: int | None = Field(ge=0)
    metrics: _Metrics
    membership: Literal["complete", "partial", "unknown"] = "unknown"


def _usd(value: str | None) -> Decimal | None:
    if value is None:
        return None
    amount = Decimal(value)
    if not amount.is_finite() or amount < 0:
        raise ValueError
    return amount


def _matches(call: UsageAttempt, member: _Member) -> bool:
    usage = call.usage
    if call.outcome != member.status or (usage and usage.scope != "invocation"):
        return False
    amount = usage.reported_cost_usd if usage else None
    native = Decimal(str(amount)) if amount is not None else None
    return native == _usd(member.reported_cost_usd)


def reconcile(path: Path, project: Path, by: str) -> dict[str, Any]:
    """Require exact app, project, IDs, outcomes and USD. Return no member IDs."""
    try:
        raw = json.loads(path.read_bytes())["usage_summary_v1"]
        if raw.get("withheld") is True or raw.get("membership") == "withheld":
            return {"status": "withheld"}
        summary = _Summary.model_validate(raw)
        if summary.segment != ("review" if summary.owner == "magoo" else "panel"):
            raise ValueError
        cost = summary.metrics.reported_cost_usd
        subtotal = _usd(cost.amount)
        result: dict[str, Any] = {
            "owner": summary.owner,
            "run": summary.run,
            "segment": summary.segment,
            "revision": summary.revision,
            "reported_cost_usd": str(subtotal) if subtotal is not None else None,
            "status": "incomplete",
        }
        if not summary.frozen or summary.membership != "complete" or summary.uncertain != 0:
            return result
        members = [_Member.model_validate(m) for m in raw["members"]]
        keys = {m.attempt_id for m in members}
        amounts = [_usd(m.reported_cost_usd) for m in members if m.reported_cost_usd is not None]
        total = sum((n for n in amounts if n is not None), Decimal(0)) if amounts else None
        if (
            len(keys) != len(members)
            or len(keys) != summary.returned
            or len(amounts) != cost.reported
            or total != subtotal
        ):
            return {**result, "status": "disagreement"}
    except (
        AttributeError,
        KeyError,
        TypeError,
        DecimalException,
        ValueError,
        OSError,
        RecursionError,
    ):
        raise ValueError("Expected a local owner report with a valid usage_summary_v1.") from None
    from crossby.services.usage_history import UsageHistoryError

    try:
        history = query_usage_attempts(project=project, include_details=True)
    except (UsageHistoryError, OSError):
        return {**result, "status": "missing_history"}
    selected = {
        a.attempt_id: a for a in history.attempts if a.app == summary.owner and a.attempt_id in keys
    }
    if selected.keys() != keys:
        return {**result, "status": "missing_history"}
    if any(not _matches(selected[m.attempt_id], m) for m in members):
        return {**result, "status": "disagreement"}
    report = history.model_copy(update={"attempts": tuple(selected.values())})
    return {**result, "status": "matched", "group_by": by, "groups": groups(report, by)}
