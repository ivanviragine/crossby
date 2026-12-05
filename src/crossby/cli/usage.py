"""Current account quota in terminal and machine-readable form."""

from __future__ import annotations

import json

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
        table.add_column("Reset")
        for item, reading in readings:
            name = usage_tool_name(item)
            if not reading.windows:
                table.add_row(name, _STATUS_TEXT[reading.status], "—", "—")
                continue
            if reading.status is UsageStatus.PARTIAL:
                name += " (partial)"
            for window in reading.windows:
                table.add_row(Text(name), Text(_quota_title(window)), _used(window), _reset(window))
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


def _used(window: QuotaWindow) -> str:
    if window.unlimited:
        return "Unlimited"
    if window.used_percent is not None:
        return f"{window.used_percent:.1f}%"
    if window.used is not None and window.limit is not None:
        return f"{window.used:,} / {window.limit:,}"
    if window.used is not None:
        return f"{window.used:,} {window.unit or ''}".strip()
    return "—"


def _reset(window: QuotaWindow) -> str:
    if window.resets_at is not None:
        return window.resets_at.astimezone().strftime("%Y-%m-%d %H:%M %Z")
    return window.reset_label or "—"
