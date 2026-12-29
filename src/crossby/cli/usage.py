"""Current account quota in terminal and machine-readable form."""

from __future__ import annotations

import json
import re
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import typer
from rich.table import Table
from rich.text import Text

from crossby.models.ai import EffortLevel
from crossby.models.capacity import CapacityTarget, CapacityWindow
from crossby.models.usage import QuotaWindow, UsageStatus
from crossby.services.plan_prices import detected_price, price_info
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
_QUOTA_UNIT_LABELS = {"ai_credits": "AI credits", "usd": "USD"}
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
    model: str | None = typer.Option(
        None, "--model", help="Preview a quota for this native model."
    ),
    effort: EffortLevel | None = typer.Option(None, "--effort", case_sensitive=False),
    workflow: str | None = typer.Option(
        None, "--workflow", help="Match the workflow name in recorded usage history."
    ),
    directory: Path | None = typer.Option(
        None,
        "--directory",
        exists=True,
        file_okay=False,
        resolve_path=True,
        help="Native launch directory for a capacity preview. Defaults to the current directory.",
    ),
    diff_lines: int | None = typer.Option(
        None, "--diff-lines", min=0, help="Diff size for matching comparable recorded runs."
    ),
    cursor_usage_file: Path | None = typer.Option(
        None,
        "--cursor-usage-file",
        exists=True,
        dir_okay=False,
        help="Show a saved Cursor GetCurrentPeriodUsage response alongside native quota readings.",
    ),
) -> None:
    """Show current account quota or preview capacity for a specific workload."""
    from crossby.ai_tools.account_usage import (
        USAGE_TOOLS,
        read_account_usage,
        read_cursor_usage_file,
        usage_tool_name,
    )
    from crossby.models.ai import AIToolID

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

    if model is not None:
        if cursor_usage_file is not None:
            raise typer.BadParameter(
                "Saved Cursor quota is for account display.", param_hint="--cursor-usage-file"
            )
        if len(selected) != 1:
            raise typer.BadParameter("Choose one --tool with --model.", param_hint="--tool")
        if not model.strip():
            raise typer.BadParameter("Provide a native model ID.", param_hint="--model")
        if workflow is not None and not workflow.strip():
            raise typer.BadParameter("Provide a workflow name.", param_hint="--workflow")
        _show_capacity(
            CapacityTarget(
                tool=selected[0],
                model=model.strip(),
                effort=effort,
                workflow=workflow,
                working_dir=directory or Path.cwd(),
                diff_lines=diff_lines,
            ),
            as_json,
        )
        return
    if any(option is not None for option in (effort, workflow, directory, diff_lines)):
        raise typer.BadParameter("Pass --model to preview capacity for a workload.")

    if cursor_usage_file is None:
        readings = read_account_usage(selected)
    else:
        if AIToolID.CURSOR not in selected:
            raise typer.BadParameter(
                "Include Cursor in the selected tools.", param_hint="--cursor-usage-file"
            )
        try:
            cursor_reading = read_cursor_usage_file(cursor_usage_file)
        except (OSError, ValueError, RecursionError) as exc:
            raise typer.BadParameter(
                "Could not read the Cursor usage response JSON.", param_hint="--cursor-usage-file"
            ) from exc
        native = dict(
            read_account_usage([item for item in selected if item is not AIToolID.CURSOR])
        )
        native[AIToolID.CURSOR] = cursor_reading
        readings = [(item, native[item]) for item in selected]
    if not tool:
        readings = [
            (item, reading)
            for item, reading in readings
            if reading.status is not UsageStatus.NOT_INSTALLED
        ]
    if as_json:
        typer.echo(
            json.dumps(
                [
                    {
                        "tool": item.value,
                        **reading.model_dump(mode="json"),
                        "plan_price": price_info(item.value, reading),
                    }
                    for item, reading in readings
                ],
                allow_nan=False,
            )
        )
    elif not readings:
        console.out.print("No supported AI CLIs found.")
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
            if cursor_usage_file is not None and item is AIToolID.CURSOR:
                name += " (saved)"
            if not reading.windows:
                status = _STATUS_TEXT[reading.status]
                if reading.plan:
                    status = f"{reading.plan} · No quota reading available"
                table.add_row(Text(name), Text(status), "—", "—")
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
        for item, reading in readings:
            if price := detected_price(item.value, reading):
                console.out.print(
                    Text(
                        f"{usage_tool_name(item)} · {price.plan} [Provider tier] · "
                        f"USD {price.usd}/month [Public US price]"
                    )
                )
    if not any(reading.windows or reading.plan for _, reading in readings):
        raise typer.Exit(1)


def _show_capacity(target: CapacityTarget, as_json: bool) -> None:
    from crossby.ai_tools.account_usage import usage_tool_name
    from crossby.services.capacity import preview_capacity

    (preview,) = preview_capacity([target])
    if as_json:
        typer.echo(json.dumps(preview.model_dump(mode="json"), allow_nan=False))
    else:
        title = Text(f"{usage_tool_name(target.tool)} · {target.model}")
        if target.effort is not None:
            title.append(f" · {target.effort.value}")
        if target.workflow is not None:
            title.append(f" · {target.workflow}")
        table = Table(title=title, header_style="header.title")
        table.add_column("Quota")
        table.add_column("Used", justify="right")
        table.add_column("Reset", no_wrap=True)
        table.add_column("Runs left", justify="right")
        now = datetime.now(UTC).astimezone()
        observed_at = preview.observed_at or now
        for window in preview.windows:
            table.add_row(
                Text(_quota_title(window.reading)),
                _used(window.reading),
                _reset(window.reading, now, observed_at),
                _runs_label(window),
            )
        for reading in preview.unbound_windows:
            table.add_row(
                Text(_quota_title(reading)), _used(reading), _reset(reading, now, observed_at), "—"
            )
        if preview.windows or preview.unbound_windows:
            console.out.print(table)
        if preview.reason:
            console.out.print(Text(preview.reason))
        limiting = preview.limiting_window
        if limiting is not None:
            reading = limiting.reading
            info = _quota_title(reading) + " · reset " + _reset(reading, now, observed_at)
            if limiting.estimate:
                info += f" · {limiting.estimate.confidence} confidence"
                info += f" · {_quantity(limiting.estimate.sample_count, 'sample')}"
            console.out.print(Text("Limiting quota · " + info))
        if preview.history_skipped_records:
            console.out.print(
                f"Invalid history records skipped · {preview.history_skipped_records}"
            )
        runs = preview.estimated_runs_left
        if runs == 0:
            console.out.print("Estimated included runs left · 0")
        elif runs is not None:
            console.out.print(f"About {_quantity(runs, 'comparable run')} left on included quota.")
        elif preview.history_status == "unavailable":
            console.out.print("Usage history is unavailable.")
        elif preview.windows and not any(window.stable_pool for window in preview.windows):
            console.out.print(
                "This quota supports a current reading only. Run estimates are unavailable."
            )
        elif preview.windows and target.workflow is None:
            console.out.print("Pass --workflow to match recorded runs for an estimate.")
        elif preview.windows:
            console.out.print(
                "Comparable quota measurements are needed for all applicable windows."
            )
    if not (preview.windows or preview.unbound_windows):
        raise typer.Exit(1)


def _runs_label(window: CapacityWindow) -> str:
    runs = window.estimated_runs_left
    if runs is None:
        return "—"
    if window.estimate is not None:
        return f"~{runs:,} · {_quantity(window.estimate.sample_count, 'sample')}"
    return str(runs)


def _quota_title(window: QuotaWindow) -> str:
    period = window.period
    if window.window_minutes is not None:
        if window.window_minutes % 1440 == 0:
            period = f"{window.window_minutes // 1440}d"
        elif window.window_minutes % 60 == 0:
            period = f"{window.window_minutes // 60}h"
        else:
            period = f"{window.window_minutes}m"
    label = f"{window.name} · {period}" if period else window.name
    if window.plan and window.plan.casefold() != window.name.casefold():
        label += f" · {window.plan}"
    return label


def _used(window: QuotaWindow) -> Text:
    percent, used, limit = window.used_percent, window.used, window.limit
    unit = _QUOTA_UNIT_LABELS.get(window.unit or "", window.unit)
    suffix = f" {unit}" if unit else ""
    if window.unlimited:
        if used is not None:
            return Text(f"{_amount_label(used)}{suffix} used · Unlimited")
        return Text("Unlimited")
    if used is not None and limit is not None:
        cell = Text(f"{_amount_label(used)} / {_amount_label(limit)}{suffix}")
        if percent is not None:
            cell.append(f" ({percent:.1f}%)")
    elif percent is not None:
        cell = Text(f"{percent:.1f}%")
        if limit is not None:
            cell.append(f" of {_amount_label(limit)}{suffix}")
    elif used is not None:
        return Text(f"{_amount_label(used)}{suffix}")
    elif limit is not None:
        return Text(f"— / {_amount_label(limit)}{suffix}")
    else:
        return Text("—")

    warnings = 0
    if percent is not None:
        warnings = sum(percent > threshold for threshold in _WARNING_THRESHOLDS)
    elif used is not None and limit is not None and limit > 0:
        warnings = sum(used * 100 > limit * threshold for threshold in _WARNING_THRESHOLDS)
    if warnings:
        cell.append(" " + "⚠" * warnings, style="warning")
    return cell


def _amount_label(amount: int | Decimal) -> str:
    return format(amount, ",f" if isinstance(amount, Decimal) else ",")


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
