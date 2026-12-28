"""Read quota for managed candidates and evaluate measured run demand."""

from __future__ import annotations

import os
import re
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from fractions import Fraction
from hashlib import sha256
from typing import Literal, TypedDict
from uuid import uuid4

from crossby.ai_tools.account_usage import USAGE_TOOLS, AccountScope, read_capacity_usage
from crossby.ai_tools.antigravity_cli import antigravity_quota_model
from crossby.data import get_models_for_tool
from crossby.models.ai import AIToolID
from crossby.models.capacity import (
    CapacityEstimate,
    CapacityPreview,
    CapacityTarget,
    CapacityWindow,
)
from crossby.models.usage import AccountUsage, QuotaCharge, QuotaSpend, QuotaWindow, UsageStatus
from crossby.models.usage_history import UsageAttempt, UsageHistoryReport
from crossby.routes import RouteError, claude_subscription_context, route
from crossby.services.usage_history import UsageHistoryError, query_usage_attempts

_GROK_INCLUDED_MODELS = frozenset({"grok-4.7", "grok-4.6", "grok-4.5", "composer-2.5"})
_GROK_INDIVIDUAL_PLANS = frozenset({"Free", "Plus", "Premium", "Super", "Ultra"})
_GROK_COMPOSER_FAST_PLANS = frozenset({"Premium", "Super", "Ultra", "Teams", "Enterprise"})
_GROK_EFFORT_VARIANT = re.compile(
    r"(?P<base>grok-4\.[567])(?:-(?:low|medium|high|xhigh|max)"
    r"|\[reasoning_effort=(?:low|medium|high|xhigh|max)\])"
)
_SCOPED_TOOLS = frozenset({AIToolID.GROK, AIToolID.ANTIGRAVITY_CLI})
_AUTH_OVERRIDES = {
    AIToolID.GROK: (
        "XAI_API_KEY",
        "GROK_API_KEY",
        "CURSOR_API_KEY",
        "CURSOR_API_KEY_FILE",
        "CURSOR_SERVICE_ACCOUNT_KEY",
        "GROK_XAI_API_BASE_URL",
        "GROK_MODELS_BASE_URL",
        "GROK_MODELS_LIST_URL",
    ),
    AIToolID.ANTIGRAVITY_CLI: (
        "ANTIGRAVITY_API_KEY",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "GOOGLE_APPLICATION_CREDENTIALS",
    ),
}
_MAX_READING_AGE = timedelta(minutes=2)
_MAX_CAPTURE_GAP = timedelta(minutes=2)
_HISTORY_RANGE = timedelta(days=90)
_MIN_DELTA_SAMPLES = 3


class _Evidence(TypedDict):
    source: str
    observed_at: datetime | None
    usage_status: UsageStatus
    paid_usage: tuple[QuotaSpend, ...]
    history_status: Literal["not_requested", "available", "unavailable"]
    history_skipped_records: int | None


def _context_can_bind(target: CapacityTarget) -> bool:
    if target.launch != "managed" or not target.working_dir.is_dir():
        return False
    if any(os.environ.get(name) for name in _AUTH_OVERRIDES.get(target.tool, ())):
        return False
    if target.tool is AIToolID.CLAUDE:
        try:
            return claude_subscription_context(target.working_dir)
        except (RouteError, OSError, RecursionError):
            return False
    if target.tool is not AIToolID.GROK:
        return True
    try:
        return route(target.tool, target.model, project=target.working_dir).companies == ("xai",)
    except RouteError:
        return False


def _model_id(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.casefold()).strip("-")


def _account_scope(target: CapacityTarget) -> AccountScope:
    tool = target.tool
    directory = target.working_dir if tool in _SCOPED_TOOLS else None
    return tool, directory


def _grok_included_model(model: str) -> bool:
    variant = _GROK_EFFORT_VARIANT.fullmatch(model)
    base = variant["base"] if variant is not None else model
    return base in _GROK_INCLUDED_MODELS


def _claude_windows(model: str, usage: AccountUsage) -> tuple[QuotaWindow, ...]:
    """Bind included limits only. Paid spend is never additional headroom."""
    if not usage.account_key or usage.source != "claude get_usage":
        return ()
    family = next(
        (
            name.split("-")[1]
            for name in get_models_for_tool("claude")
            if name.startswith(("claude-opus-", "claude-sonnet-"))
            and model in (name, name.replace(".", "-"))
        ),
        None,
    )
    if family is None:
        return ()
    required = {"five_hour", "seven_day"}
    relevant = required | {f"seven_day_{family}"}
    windows = tuple(w for w in usage.windows if w.window_id in relevant)
    ids = {w.window_id for w in windows}
    if not required.issubset(ids) or len(ids) != len(windows):
        return ()
    if any(
        w.pool_id != "claude-code" or w.resets_at is None or w.used_percent is None for w in windows
    ):
        return ()
    return windows


def _matching_windows(target: CapacityTarget, usage: AccountUsage) -> tuple[QuotaWindow, ...]:
    if target.tool is AIToolID.CLAUDE:
        return _claude_windows(target.model, usage)
    if target.tool is AIToolID.GROK:
        if usage.account_key is None:
            return ()
        return tuple(
            w
            for w in usage.windows
            if w.pool_id == "included"
            and (
                _grok_included_model(target.model)
                or (target.model == "composer-2.5-fast" and w.name in _GROK_COMPOSER_FAST_PLANS)
            )
        )
    if target.tool is AIToolID.ANTIGRAVITY_CLI:
        model = _model_id(antigravity_quota_model(target.model))
        candidates = tuple(
            w
            for w in usage.windows
            if w.pool_id and w.window_id and model in {_model_id(name) for name in w.models}
        )
        if len({w.pool_id for w in candidates}) == 1:
            return candidates
    return ()


def _read_history(now: datetime) -> UsageHistoryReport | None:
    try:
        return query_usage_attempts(since=now - _HISTORY_RANGE, until=now)
    except UsageHistoryError:
        return None


def preview_capacity(
    targets: Sequence[CapacityTarget],
    *,
    estimate_runs: bool = True,
) -> list[CapacityPreview]:
    """Read current quota without launching a model, with one read per known scope.

    Pass all candidates for one scheduling decision together to reuse account
    snapshots for identical native launch scopes. When the probe cannot bind a pool to
    the target, its windows remain informational. Candidate eligibility and
    policy about paid usage belong to the caller.
    """
    candidates = tuple(targets)
    context = tuple(_context_can_bind(target) for target in candidates)
    scopes = tuple(
        _account_scope(target) if can_bind and target.tool in USAGE_TOOLS else None
        for target, can_bind in zip(candidates, context, strict=True)
    )
    readings = read_capacity_usage(tuple(dict.fromkeys(scope for scope in scopes if scope)))
    now = datetime.now(UTC)
    history = (
        _read_history(now)
        if estimate_runs
        and any(
            target.workflow and scope in readings
            for target, scope in zip(candidates, scopes, strict=True)
        )
        else None
    )
    observation = uuid4().hex
    reports = []
    for target, scope, can_bind in zip(candidates, scopes, context, strict=True):
        usage = readings.get(scope) if scope is not None else None
        if usage is None:
            reason = (
                "No native quota reading is supported for this tool."
                if can_bind
                else "The native launch context could not be matched to the default account."
            )
            reports.append(CapacityPreview(target=target, status="unknown", reason=reason))
            continue
        reports.append(
            _preview(
                target,
                usage,
                now,
                f"{observation}:{scope}",
                history,
                history_requested=estimate_runs and target.workflow is not None,
            )
        )
    return reports


def _preview(
    target: CapacityTarget,
    usage: AccountUsage,
    now: datetime,
    observation: str,
    history: UsageHistoryReport | None,
    *,
    history_requested: bool,
) -> CapacityPreview:
    history_status: Literal["not_requested", "available", "unavailable"] = "not_requested"
    if history_requested:
        history_status = "available" if history is not None else "unavailable"
    evidence: _Evidence = {
        "source": usage.source,
        "observed_at": usage.observed_at,
        "usage_status": usage.status,
        "paid_usage": usage.paid_usage,
        "history_status": history_status,
        "history_skipped_records": history.skipped_records if history is not None else None,
    }
    if (
        usage.status not in (UsageStatus.AVAILABLE, UsageStatus.PARTIAL)
        or usage.observed_at is None
    ):
        return CapacityPreview(
            target=target,
            status="unknown",
            reason=f"No current quota reading ({usage.status.value}).",
            unbound_windows=usage.windows,
            **evidence,
        )
    if not timedelta(0) <= now - usage.observed_at <= _MAX_READING_AGE:
        return CapacityPreview(
            target=target,
            status="stale",
            reason="The quota reading is outside its freshness window.",
            unbound_windows=usage.windows,
            **evidence,
        )
    matched = _matching_windows(target, usage)
    if not matched:
        return CapacityPreview(
            target=target,
            status="unknown",
            reason="The provider quota could not be matched to this model and account.",
            unbound_windows=usage.windows,
            **evidence,
        )
    windows = tuple(
        _window(target, item, usage.account_key, observation, now, history) for item in matched
    )
    stale_windows = any(w.reading.resets_at and w.reading.resets_at <= now for w in windows)
    missing_reset = any(w.stable_pool and w.reading.resets_at is None for w in windows)
    partial = usage.status is UsageStatus.PARTIAL
    if target.tool is AIToolID.ANTIGRAVITY_CLI:
        partial = partial or not {10080, 300}.issubset({item.window_minutes for item in matched})
    reason = None
    if stale_windows:
        reason = "A quota window has reset since the reading."
    elif missing_reset:
        reason = "The provider reported headroom without a reset time for usage sampling."
    elif partial:
        reason = "The provider returned only part of the expected quota reading."
    complete = not (partial or stale_windows or missing_reset)
    return CapacityPreview(
        target=target,
        status="available" if complete else "partial",
        reason=reason,
        windows=windows,
        unbound_windows=tuple(w for w in usage.windows if w not in matched),
        limiting_window=_limiting_window(windows),
        estimated_runs_left=_runs_left_across_windows(windows, complete=complete),
        **evidence,
    )


def _window(
    target: CapacityTarget,
    item: QuotaWindow,
    account_key: str | None,
    observation: str,
    now: datetime,
    history: UsageHistoryReport | None,
) -> CapacityWindow:
    # Batch-only keys allow a panel to add demand for seats sharing the same
    # reading. Only a verified account can consume historical observations.
    # Plan changes can shift the scale of a percentage even with the same account.
    plan = item.name if target.tool is AIToolID.GROK else ""
    stable_pool = account_key is not None and plan in _GROK_INDIVIDUAL_PLANS
    account = account_key if stable_pool else observation
    pool_key = sha256(f"{target.tool.value}:{account}:{item.pool_id}:{plan}".encode()).hexdigest()
    window_id = item.window_id or item.period or item.name
    fresh = item.resets_at is None or item.resets_at > now
    remaining_percent = None
    remaining_requests = None
    estimate = None
    if fresh and not item.unlimited:
        request_limit = (
            item.limit if item.unit == "requests" and isinstance(item.limit, int) else None
        )
        if request_limit is not None and isinstance(item.used, int):
            remaining_requests = max(0, request_limit - item.used)
        if item.used_percent is not None:
            remaining_percent = max(0.0, float(100 - Fraction(str(item.used_percent))))
        elif remaining_requests is not None and request_limit:
            remaining_percent = 100.0 * remaining_requests / request_limit
        if history is not None and stable_pool and target.workflow is not None:
            estimate = _estimate(target, pool_key, window_id, history)
    return CapacityWindow(
        reading=item,
        pool_key=pool_key,
        window_id=window_id,
        account_verified=account_key is not None,
        stable_pool=stable_pool,
        can_measure_account_delta=(
            stable_pool
            and item.resets_at is not None
            and fresh
            and not item.unlimited
            and (remaining_percent is not None or remaining_requests is not None)
            and (remaining_percent is None or remaining_percent > 0)
            and (remaining_requests is None or remaining_requests > 0)
        ),
        remaining_percent=remaining_percent,
        remaining_requests=remaining_requests,
        estimate=estimate,
        estimated_runs_left=_runs_left_in_window(remaining_percent, remaining_requests, estimate),
        fit=_fit(item.unlimited and fresh, remaining_percent, remaining_requests, estimate),
    )


def _runs_left_in_window(
    remaining_percent: float | None,
    remaining_requests: int | None,
    estimate: CapacityEstimate | None,
) -> int | None:
    headroom = remaining_requests if remaining_requests is not None else remaining_percent
    if headroom == 0:
        return 0
    if estimate is None or estimate.quantity == 0:
        return None
    remaining = remaining_requests if estimate.unit == "requests" else remaining_percent
    if remaining is None:
        return None
    return Fraction(str(remaining)) // Fraction(str(estimate.quantity))


def _runs_left_across_windows(windows: tuple[CapacityWindow, ...], *, complete: bool) -> int | None:
    estimates = [window.estimated_runs_left for window in windows if not window.reading.unlimited]
    if 0 in estimates:
        return 0
    if not complete or any(estimate is None for estimate in estimates):
        return None
    return min((estimate for estimate in estimates if estimate is not None), default=None)


def _fit(
    unlimited: bool,
    remaining_percent: float | None,
    remaining_requests: int | None,
    estimate: CapacityEstimate | None,
) -> Literal["fits", "exceeds", "unknown"]:
    if unlimited:
        return "fits"
    if estimate is None:
        return "unknown"
    remaining = remaining_requests if estimate.unit == "requests" else remaining_percent
    if remaining is None:
        return "unknown"
    return "fits" if estimate.quantity <= remaining else "exceeds"


def _limiting_window(windows: tuple[CapacityWindow, ...]) -> CapacityWindow | None:
    comparable = []
    for window in windows:
        remaining = window.remaining_percent
        if remaining is None:
            continue
        estimate = window.estimate
        limit = window.reading.limit
        if estimate is not None:
            if estimate.unit == "percentage_points":
                remaining -= estimate.quantity
            elif window.reading.unit == "requests" and isinstance(limit, int) and limit:
                remaining -= 100.0 * estimate.quantity / limit
        comparable.append((remaining, window))
    if comparable:
        return min(comparable, key=lambda pair: pair[0])[1]
    return windows[0] if len(windows) == 1 and windows[0].remaining_requests is not None else None


def _overlaps(
    attempt: UsageAttempt, start: datetime, end: datetime, history: Sequence[UsageAttempt]
) -> bool:
    return any(
        peer.attempt_id != attempt.attempt_id
        and peer.tool is attempt.tool
        and peer.started_at < end
        and peer.finished_at > start
        for peer in history
    )


def _estimate(
    target: CapacityTarget,
    pool_key: str,
    window_id: str,
    history: UsageHistoryReport,
) -> CapacityEstimate | None:
    samples: list[QuotaCharge] = []
    for attempt in history.attempts:
        if (
            attempt.tool is not target.tool
            or attempt.model != target.model
            or attempt.effort != target.effort
            or attempt.workflow != target.workflow
            or not _comparable_size(target.diff_lines, attempt.diff_lines)
        ):
            continue
        samples.extend(
            charge
            for charge in attempt.quota_charges
            if charge.pool_key == pool_key
            and charge.window_id == window_id
            and (
                charge.source == "native_charge"
                or not _overlaps(
                    attempt, charge.observed_from, charge.observed_to, history.attempts
                )
            )
        )
    if not samples or len({sample.unit for sample in samples}) != 1:
        return None
    sources = {sample.source for sample in samples}
    if sources != {"native_charge"} and len(samples) < _MIN_DELTA_SAMPLES:
        return None
    if sources == {"native_charge"}:
        source: Literal["native_charge", "account_delta", "mixed"] = "native_charge"
    elif sources == {"account_delta"}:
        source = "account_delta"
    else:
        source = "mixed"
    return CapacityEstimate(
        quantity=max(sample.quantity for sample in samples),
        unit=samples[0].unit,
        sample_count=len(samples),
        source=source,
        confidence=(
            "medium"
            if source == "native_charge" and len(samples) >= 3 and not history.skipped_records
            else "low"
        ),
    )


def _comparable_size(candidate: int | None, sample: int | None) -> bool:
    if candidate is None:
        return True
    return sample is not None and max(candidate, sample) <= 2 * min(candidate, sample)


def measure_capacity_charges(
    attempt: UsageAttempt,
    before: CapacityPreview,
    after: CapacityPreview,
    *,
    overlapping: bool = False,
) -> tuple[QuotaCharge, ...]:
    """Attribute a fresh, same-window change when the run can be identified.

    Supply the attempt's native working directory. Set `overlapping` if
    another invocation was active against the account.
    Append the returned charges to the recorded attempt. Historical estimates
    also check for overlapping attempts recorded later. Other account activity
    may be invisible to Crossby, so deltas always have low confidence.
    """
    start, end = before.observed_at, after.observed_at
    target = before.target
    if (
        overlapping
        or before.status not in ("available", "partial")
        or after.status not in ("available", "partial")
        or target != after.target
        or target.tool is not attempt.tool
        or target.model != attempt.model
        or target.effort != attempt.effort
        or attempt.working_dir is None
        or start is None
        or end is None
        or not timedelta(0) <= attempt.started_at - start <= _MAX_CAPTURE_GAP
        or not timedelta(0) <= end - attempt.finished_at <= _MAX_CAPTURE_GAP
    ):
        return ()
    try:
        if target.working_dir != attempt.working_dir.resolve():
            return ()
    except (OSError, RuntimeError):
        return ()
    later = {(w.pool_key, w.window_id): w for w in after.windows}
    charges = []
    for item in before.windows:
        other = later.get((item.pool_key, item.window_id))
        if (
            other is None
            or not item.stable_pool
            or not other.stable_pool
            or item.reading.limit != other.reading.limit
        ):
            continue
        charge = _window_charge(attempt, item, other, start, end)
        if charge is not None:
            charges.append(charge)
    return tuple(charges)


def _window_charge(
    attempt: UsageAttempt,
    before: CapacityWindow,
    after: CapacityWindow,
    start: datetime,
    end: datetime,
) -> QuotaCharge | None:
    left, right = before.reading, after.reading
    usage = attempt.usage
    source: Literal["native_charge", "account_delta"] = "account_delta"
    unit: Literal["requests", "percentage_points"]
    quantity: float
    if left.unit == right.unit == "requests":
        unit = "requests"
        if (
            left.pool_id == "premium_interactions"
            and usage is not None
            and usage.scope == "invocation"
            and usage.premium_requests is not None
        ):
            source = "native_charge"
            quantity = usage.premium_requests
        elif isinstance(left.used, int) and isinstance(right.used, int):
            quantity = right.used - left.used
        else:
            return None
    elif left.used_percent is not None and right.used_percent is not None:
        unit = "percentage_points"
        quantity = right.used_percent - left.used_percent
    else:
        return None
    if source == "account_delta":
        # A capped meter can hide additional consumption beyond included quota.
        exhausted = (right.used_percent is not None and right.used_percent >= 100) or (
            right.limit is not None and right.used is not None and right.used >= right.limit
        )
        if (
            quantity <= 0
            or exhausted
            or not before.can_measure_account_delta
            or not after.can_measure_account_delta
            or left.resets_at is None
            or left.resets_at != right.resets_at
            or left.resets_at <= end
        ):
            return None
    return QuotaCharge(
        pool_key=before.pool_key,
        window_id=before.window_id,
        unit=unit,
        quantity=quantity,
        source=source,
        observed_from=start,
        observed_to=end,
    )
