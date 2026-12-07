"""Current account quota in terminal and machine-readable form."""

from __future__ import annotations

import json
import re
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import typer
from rich.table import Table
from rich.text import Text

from crossby.models.usage import QuotaWindow, UsageStatus
from crossby.ui.console import console

_STATUS_TEXT = {
    UsageStatus.AVAILABLE: "Available",
    UsageStatus.PARTIAL: "Partial",
    UsageStatus.NOT_INSTALLED: "CLI not found",
    UsageStatus.NOT_SIGNED_IN: "Sign-in required",
    UsageStatus.UNSUPPORTED: "Usage command unavailable in this CLI",
    UsageStatus.UNAVAILABLE: "No quota reading available",
    UsageStatus.TIMED_OUT: "Timed out",
}
_WARNING_THRESHOLDS = (80, 90, 95)
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_CLAUDE_RESET = re.compile(
    r"(?:(?P<month>[a-z]{3}) (?P<day>[0-9]{1,2}) at )?"
    r"(?P<hour>1[0-2]|[1-9])(?::(?P<minute>[0-5][0-9]))? ?(?P<meridiem>am|pm)"
    r" \((?P<zone>[a-z0-9_+/-]+)\)",
    re.IGNORECASE,
)


def usage(
    tool: list[str] | None = typer.Option(
        None, "--tool", "-t", help="Query only these tool IDs. Repeat for multiple tools."
    ),
    as_json: bool = typer.Option(False, "--json", help="Print machine-readable usage readings."),
) -> None:
    """Show current account quota for Claude, Codex, Copilot, Antigravity CLI, and Grok."""
    from crossby.ai_tools.account_usage import USAGE_TOOLS, read_account_usage, usage_tool_name

    selected = USAGE_TOOLS
    if tool:
        allowed = {item.value: item for item in USAGE_TOOLS}
        invalid = [name for name in tool if name not in allowed]
        if invalid:
            raise typer.BadParameter(
                f"Unsupported usage tool {invalid[0]!r}. Choose from {', '.join(allowed)}.",
                param_hint="--tool",
            )
        selected = tuple(dict.fromkeys(allowed[name] for name in tool))

    readings = read_account_usage(selected)
    if as_json:
        typer.echo(
            json.dumps(
                [
                    {"tool": item.value, **reading.model_dump(mode="json")}
                    for item, reading in readings
                ],
                allow_nan=False,
            )
        )
    else:
        table = Table(title="Account usage", header_style="header.title")
        table.add_column("Tool")
        table.add_column("Quota")
        table.add_column("Used", justify="right")
        table.add_column("Reset", no_wrap=True)
        now = datetime.now(UTC).astimezone()
        for index, (item, reading) in enumerate(readings):
            if index:
                table.add_section()
            name = usage_tool_name(item)
            if not reading.windows:
                table.add_row(name, _STATUS_TEXT[reading.status], "—", "—")
                continue
            if reading.status is UsageStatus.PARTIAL:
                name += " (partial)"
            for window in reading.windows:
                table.add_row(
                    Text(name),
                    Text(_quota_title(window)),
                    _used(window),
                    _reset(window, now, reading.observed_at or now),
                )
                name = ""
        console.out.print(table)
    if not any(reading.windows for _, reading in readings):
        raise typer.Exit(1)


def _quota_title(window: QuotaWindow) -> str:
    period = window.period
    if window.window_minutes is not None:
        if window.window_minutes % 1440 == 0:
            period = f"{window.window_minutes // 1440}d"
        elif window.window_minutes % 60 == 0:
            period = f"{window.window_minutes // 60}h"
        else:
            period = f"{window.window_minutes}m"
    return f"{window.name} · {period}" if period else window.name


def _used(window: QuotaWindow) -> Text:
    amounts = _spend_amounts(window)
    if window.unlimited:
        return Text(f"Unlimited · {amounts} used" if amounts else "Unlimited")
    percent, used, limit = window.used_percent, window.used, window.limit
    if percent is not None:
        label = f"{percent:.1f}%"
        cell = Text(f"{label} · {amounts}" if amounts else label)
        warnings = sum(percent > threshold for threshold in _WARNING_THRESHOLDS)
    elif used is not None and limit is not None:
        cell = Text(amounts or f"{used:,} / {limit:,}")
        warnings = (
            sum(used * 100 > limit * threshold for threshold in _WARNING_THRESHOLDS)
            if limit > 0
            else 0
        )
    elif used is not None:
        return Text(amounts or f"{used:,} {window.unit or ''}".strip())
    else:
        return Text("—")
    if warnings:
        cell.append(" " + "⚠" * warnings, style="warning")
    return cell


def _spend_amounts(window: QuotaWindow) -> str | None:
    if window.unit not in ("credits", "usd") or window.used is None:
        return None
    fmt, unit = (",.0f", "credits") if window.unit == "credits" else (",.2f", "USD")
    amount = format(window.used, fmt)
    if window.limit is not None and not window.unlimited:
        amount += f" / {window.limit:{fmt}}"
    return f"{amount} {unit}"


def _reset(window: QuotaWindow, now: datetime, observed_at: datetime) -> str:
    reset_at = window.resets_at
    label = window.reset_label
    if reset_at is None:
        if label is None:
            return "—"
        try:
            reset_date = date.fromisoformat(label)
        except ValueError:
            reset_at = _claude_reset_at(label, observed_at)
            if reset_at is None:
                return label
        else:
            days = (reset_date - now.date()).days
            if days > 0:
                return f"in {_quantity(days, 'day')}"
            return "today" if days == 0 else "time passed"

    seconds = (reset_at.astimezone(UTC) - now.astimezone(UTC)).total_seconds()
    if seconds <= 0:
        return "time passed"
    minutes = int(seconds // 60)
    if not minutes:
        return "in less than a minute"
    hours, minutes = divmod(minutes, 60)
    days, hours = divmod(hours, 24)
    units = ((days, "day"), (hours, "hour")) if days else ((hours, "hour"), (minutes, "minute"))
    return "in " + " and ".join(_quantity(value, unit) for value, unit in units if value)


def _quantity(value: int, unit: str) -> str:
    return f"{value} {unit}{'s' if value != 1 else ''}"


def _claude_reset_at(label: str, observed_at: datetime) -> datetime | None:
    """Resolve a Claude usage label relative to the local day of the reading."""
    match = _CLAUDE_RESET.fullmatch(label)
    if match is None:
        return None
    month, day, hour, minute, meridiem, zone = match.groups()
    try:
        observed = observed_at.astimezone(UTC if zone.upper() == "UTC" else ZoneInfo(zone))
        reset_month = _MONTHS.index(month.lower()) + 1 if month else observed.month
        # A dated window around New Year can name a month in the adjacent year.
        year = observed.year + (observed.month == 12 and reset_month == 1)
        year -= observed.month == 1 and reset_month == 12
        reset = observed.replace(
            year=year,
            month=reset_month,
            day=int(day) if day else observed.day,
            hour=int(hour) % 12 + (12 if meridiem.lower() == "pm" else 0),
            minute=int(minute or 0),
            second=0,
            microsecond=0,
            fold=0,
        )
        if day is None and reset < observed.replace(second=0, microsecond=0):
            reset += timedelta(days=1)
    except (ValueError, ZoneInfoNotFoundError):
        return None
    return reset if reset.utcoffset() == reset.replace(fold=1).utcoffset() else None
