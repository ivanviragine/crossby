"""Read usage from a transcript, a native session, or shared history."""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import UTC, date, datetime, time
from decimal import Decimal
from pathlib import Path
from typing import Annotated

import typer
from rich.markup import escape
from rich.table import Table
from rich.text import Text

from crossby.models.usage_history import UsageAttempt
from crossby.services.usage_history import (
    UsageHistoryError,
    query_usage_attempts,
)
from crossby.services.usage_stats import GROUPS
from crossby.services.usage_stats import groups as history_groups
from crossby.ui.console import console


def stats(
    transcript_path: Annotated[
        Path | None, typer.Argument(help="Path to a transcript or native usage export.")
    ] = None,
    tool: Annotated[
        str | None, typer.Option("--tool", "-t", help="AI tool that produced the transcript.")
    ] = None,
    session: Annotated[
        str | None, typer.Option("--session", help="Exact native session ID; requires --tool.")
    ] = None,
    directory: Annotated[
        Path,
        typer.Option(
            "--directory",
            exists=True,
            file_okay=False,
            resolve_path=True,
            help="Native session's project directory.",
        ),
    ] = Path("."),
    all_projects: Annotated[
        bool, typer.Option("--all-projects", help="Report usage from shared run history.")
    ] = False,
    project: Annotated[
        Path | None, typer.Option("--project", help="Filter history by a project or worktree path.")
    ] = None,
    since: Annotated[
        str | None, typer.Option("--since", help="First UTC start date to include (YYYY-MM-DD).")
    ] = None,
    until: Annotated[
        str | None, typer.Option("--until", help="First UTC start date to exclude (YYYY-MM-DD).")
    ] = None,
    group_by: Annotated[
        str | None, typer.Option("--group-by", help="History dimension: " + ", ".join(GROUPS))
    ] = None,
    insights: Annotated[
        bool, typer.Option("--insights", help="Explain prices and estimate gaps.")
    ] = False,
    plans: Annotated[
        Path | None,
        typer.Option("--plans", exists=True, dir_okay=False, help="Personal plan periods in JSON."),
    ] = None,
    save_pricing: Annotated[
        bool,
        typer.Option(
            "--save-pricing", help="Remember --plans and detected tiers for offline reports."
        ),
    ] = False,
    detect_plans: Annotated[
        bool,
        typer.Option(
            "--detect-plans", help="Read current account tiers for unpriced periods in --plans."
        ),
    ] = False,
    include_tests: Annotated[
        bool, typer.Option("--include-tests", help="Keep pytest projects in insights.")
    ] = False,
    estimate_members: Annotated[
        bool,
        typer.Option("--estimate-members", help="Include private attempt links in insights JSON."),
    ] = False,
    reconcile: Annotated[
        Path | None,
        typer.Option(
            "--reconcile",
            exists=True,
            dir_okay=False,
            help="Inspect a local owner report exported with --usage-members.",
        ),
    ] = None,
    as_json: Annotated[
        bool, typer.Option("--json", help="Print machine-readable run history.")
    ] = False,
) -> None:
    """Display token usage from a transcript, native session, or run history.

    Automatically detects the transcript format (Claude, Copilot, Codex, or
    generic). Optionally specify --tool for tool-specific parsing.
    """
    if insights and (not all_projects or reconcile is not None):
        raise typer.BadParameter("--insights requires --all-projects without --reconcile.")
    if save_pricing and plans is None:
        raise typer.BadParameter("--save-pricing requires --plans.")
    if detect_plans and plans is None:
        raise typer.BadParameter("--detect-plans requires --plans.")
    if (plans or include_tests or estimate_members) and not insights:
        raise typer.BadParameter("Plan, test and estimate options require --insights.")
    if estimate_members and not as_json:
        raise typer.BadParameter("--estimate-members requires --json.")
    if all_projects:
        if transcript_path is not None or session is not None or tool is not None:
            raise typer.BadParameter(
                "--all-projects cannot be combined with a transcript or session."
            )
        if reconcile is not None:
            if project is None or since is not None or until is not None:
                raise typer.BadParameter(
                    "--reconcile needs --project and the full history without date filters."
                )
            _inspect_report(reconcile, project, group_by or "tool", as_json)
            return
        if insights:
            _insights(
                project,
                since,
                until,
                as_json,
                group_by or "tool",
                plans,
                include_tests,
                estimate_members,
                detect_plans,
                save_pricing,
            )
            return
        _show_history(project, since, until, as_json, group_by)
        return
    if (
        group_by is not None
        or reconcile is not None
        or project is not None
        or since is not None
        or until is not None
        or as_json
    ):
        raise typer.BadParameter("History filters and --json require --all-projects.")

    from crossby.ai_tools.base import AbstractAITool
    from crossby.ai_tools.transcript import (
        format_count,
        parse_transcript_common,
    )

    if session is not None:
        if not tool or transcript_path is not None:
            console.error(
                "--session requires --tool and cannot be combined with a transcript path."
            )
            raise typer.Exit(2)
        try:
            adapter = AbstractAITool.get(tool)
        except (ValueError, KeyError) as err:
            console.error(f"Unknown AI tool: {tool}")
            raise typer.Exit(1) from err
        usage = adapter.read_session_usage(session, working_dir=directory)
    else:
        if transcript_path is None:
            console.error("Provide a transcript path or --session with --tool.")
            raise typer.Exit(2)
        if not transcript_path.exists():
            console.error(f"File not found: {transcript_path}")
            raise typer.Exit(1)
        if tool:
            try:
                adapter = AbstractAITool.get(tool)
                usage = adapter.parse_transcript(transcript_path)
            except (ValueError, KeyError) as err:
                console.error(f"Unknown AI tool: {tool}")
                raise typer.Exit(1) from err
        elif "copilot" in transcript_path.name.lower():
            usage = AbstractAITool.get("copilot").parse_transcript(transcript_path)
        else:
            usage = parse_transcript_common(transcript_path)

    metrics = (
        "total_tokens",
        "input_tokens",
        "output_tokens",
        "cached_tokens",
        "premium_requests",
        "reported_cost_usd",
        "tool_steps",
    )
    if not any(getattr(usage, name) is not None for name in metrics):
        console.warn(
            "No reported usage available for this exact session."
            if session is not None
            else "No token usage data found in transcript."
        )
        raise typer.Exit(0)

    # Display results
    console.header("Session Statistics")

    if session is not None:
        console.kv("Scope", "Native session totals (cumulative)")
    rows: list[tuple[str, str]] = []
    if usage.total_tokens is not None:
        rows.append(("Total tokens", format_count(usage.total_tokens)))
    if usage.input_tokens is not None:
        rows.append(("Input tokens", format_count(usage.input_tokens)))
    if usage.output_tokens is not None:
        rows.append(("Output tokens", format_count(usage.output_tokens)))
    if usage.cached_tokens is not None:
        rows.append(("Cached tokens", format_count(usage.cached_tokens)))
    if usage.premium_requests is not None:
        rows.append(("Premium requests", str(usage.premium_requests)))
    if usage.reported_cost_usd is not None:
        rows.append(("Reported cost (USD)", str(usage.reported_cost_usd)))
    if usage.tool_steps is not None:
        rows.append(("Reported tool steps", str(usage.tool_steps)))
    if usage.session_id:
        rows.append(("Session ID", usage.session_id))

    console.summary_table(rows, title="Token Usage")

    # Model breakdown
    if usage.model_breakdown:
        console.empty()
        breakdown_rows: list[tuple[str, str]] = []
        for mb in usage.model_breakdown:
            tokens = f"in:{format_count(mb.input_tokens)} out:{format_count(mb.output_tokens)}"
            if mb.cached_tokens:
                tokens += f" cached:{format_count(mb.cached_tokens)}"
            if mb.premium_requests:
                tokens += f" ({mb.premium_requests} premium)"
            breakdown_rows.append((mb.model, tokens))
        console.summary_table(breakdown_rows, title="Per-Model Breakdown")


def _inspect_report(path: Path, project: Path, by: str, as_json: bool) -> None:
    from crossby.services.usage_reconcile import reconcile

    if by not in GROUPS:
        raise typer.BadParameter("Choose --group-by from " + ", ".join(GROUPS))
    try:
        result = reconcile(path, project, by)
    except (ValueError, UsageHistoryError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    if as_json:
        typer.echo(json.dumps(result))
        return
    console.out.print(Text("Local evidence · " + result["status"].replace("_", " ")))
    if result["status"] == "withheld":
        return
    amount = result["reported_cost_usd"]
    console.out.print(
        Text(f"Owner subtotal · {amount} USD" if amount is not None else "Owner subtotal unknown")
    )
    for group in result.get("groups", []):
        metric = group["metrics"]["reported_cost_usd"]
        console.out.print(
            Text(
                f"  {by} · {group['key'] or 'unknown'} · {metric['value'] or '—'} USD "
                f"({metric['reported']}/{group['attempts']} priced)"
            )
        )


def _date_boundary(value: str | None, option: str) -> datetime | None:
    if value is None:
        return None
    try:
        day = date.fromisoformat(value)
        if day.isoformat() != value:
            raise ValueError("Expected a calendar date")
        return datetime.combine(day, time.min, tzinfo=UTC)
    except ValueError as exc:
        raise typer.BadParameter("Expected YYYY-MM-DD.", param_hint=option) from exc


def _show_history(
    project: Path | None,
    since: str | None,
    until: str | None,
    as_json: bool,
    group_by: str | None = None,
) -> None:
    try:
        if group_by is not None and group_by not in GROUPS:
            raise ValueError("Choose --group-by from " + ", ".join(GROUPS))
        report = query_usage_attempts(
            include_details=group_by is not None,
            project=project,
            since=_date_boundary(since, "--since"),
            until=_date_boundary(until, "--until"),
        )
    except UsageHistoryError as exc:
        console.error(escape(str(exc)))
        raise typer.Exit(1) from exc
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    if group_by is not None:
        rows = history_groups(report, group_by)
        if as_json:
            typer.echo(
                json.dumps(
                    {
                        "group_by": group_by,
                        "groups": rows,
                        "skipped_records": report.skipped_records,
                    }
                )
            )
            return
        if report.skipped_records:
            console.warn(f"Skipped {report.skipped_records} invalid records.")
        if not rows:
            console.info("No recorded attempts match this history query.")
        for row in rows:
            n = row["attempts"]
            console.out.print(
                Text(
                    f"{group_by} · {row['key'] or 'unknown'} · {n} attempts · "
                    + ", ".join(f"{count} {name}" for name, count in row["outcomes"].items()),
                    style="bold",
                )
            )
            console.out.print(
                f"Elapsed median {row['median_seconds']:.2f}s · p90 {row['p90_seconds']:.2f}s"
            )
            for name, metric in row["metrics"].items():
                amount = metric["value"] if metric["reported"] else "—"
                console.out.print(
                    Text(f"  {name.replace('_', ' ')}  {amount}  ({metric['reported']}/{n})")
                )
            if row["price_bases"]:
                console.out.print(
                    Text(
                        "  USD basis · "
                        + ", ".join(f"{k} ({v})" for k, v in row["price_bases"].items())
                    )
                )
        return
    if as_json:
        typer.echo(report.model_dump_json())
        return
    if report.skipped_records:
        console.warn(f"Skipped {report.skipped_records} invalid usage records.")
    attempts = report.attempts
    if not attempts:
        console.info("No recorded attempts match this history query.")
        return

    groups: dict[tuple[str, str, str, str], list[UsageAttempt]] = defaultdict(list)
    for attempt in attempts:
        key = (
            str(attempt.project),
            attempt.tool.value,
            attempt.model or "—",
            attempt.effort or "—",
        )
        groups[key].append(attempt)

    table = Table(title="Usage history", header_style="header.title")
    table.add_column("Project")
    table.add_column("Tool / model / effort")
    table.add_column("Runs", justify="right")
    table.add_column("Input tokens", justify="right")
    table.add_column("Output tokens", justify="right")
    table.add_column("Total tokens", justify="right")
    table.add_column("Premium requests", justify="right")
    table.add_column("Reported USD", justify="right")
    for (project_path, tool, model, effort), runs in sorted(groups.items()):
        usage = [r.usage for r in runs if r.usage is not None and r.usage.scope == "invocation"]
        table.add_row(
            Text(project_path),
            Text(f"{tool} / {model} / {effort}"),
            str(len(runs)),
            _reported([u.input_tokens for u in usage], len(runs)),
            _reported([u.output_tokens for u in usage], len(runs)),
            _reported([u.total_tokens for u in usage], len(runs)),
            _reported([u.premium_requests for u in usage], len(runs)),
            _reported([u.reported_cost_usd for u in usage], len(runs)),
        )
    console.out.print(table)
    console.info("Fractions show how many runs reported a per-invocation value.")


def _reported(values: list[int | float | None], total_runs: int) -> str:
    known = [value for value in values if value is not None]
    if not known:
        return "—"
    total = sum(known)
    rendered = f"{total:,}" if isinstance(total, int) else f"{total:,.6f}".rstrip("0").rstrip(".")
    return rendered if len(known) == total_runs else f"{rendered} ({len(known)}/{total_runs})"


def _usd(amount: str | None) -> str:
    if amount is None:
        return "—"
    value = Decimal(amount)
    if 0 < value < Decimal("0.0001"):
        return "<0.0001"
    return f"{value:,.4f}"


def _insights(
    project: Path | None,
    since: str | None,
    until: str | None,
    as_json: bool,
    by: str,
    plans: Path | None,
    include_tests: bool,
    members: bool,
    detect_plans: bool,
    save_pricing: bool,
) -> None:
    from crossby.services.usage_insights import parse_pricing, pricing_path, usage_insights

    try:
        raw = plans.read_bytes() if plans else None
        if save_pricing and raw is not None:
            settings = parse_pricing(raw, detect_plans=detect_plans)
            raw = settings.model_dump_json(exclude_defaults=True).encode()
        data = usage_insights(
            project=project,
            since=_date_boundary(since, "--since"),
            until=_date_boundary(until, "--until"),
            by=by,
            plans_json=raw,
            include_tests=include_tests,
            members=members,
            detect_plans=detect_plans and not save_pricing,
        )
        if save_pricing and raw is not None:
            import os

            target = pricing_path()
            target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            try:
                fd = os.open(target, os.O_CREAT | os.O_WRONLY | os.O_EXCL, 0o600)
            except FileExistsError as exc:
                raise ValueError(f"Pricing already exists. Edit {target} directly.") from exc
            with os.fdopen(fd, "wb") as stream:
                stream.write(raw)
    except (UsageHistoryError, ValueError, OSError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    if as_json:
        typer.echo(json.dumps(data))
        return
    console.out.print(
        Text(
            f"{data['excluded_tests']} pytest attempts excluded · "
            f"{data['estimation_skipped_records']} invalid history records skipped"
        )
    )
    for row in data["groups"]:
        price = row["metrics"]["reported_cost_usd"]
        failed = row["unsuccessful"]
        methods = ", ".join(f"{n} {method}" for method, n in row["methods"].items())
        console.out.print(
            Text(f"{by} · {row['key'] or 'unknown'} · {row['attempts']} calls", style="bold")
        )
        console.out.print(
            Text(
                f"  {price['reported']} reported · {row['estimated']} calculated"
                f"{f' ({methods})' if methods else ''} · {row['unpriced']} unknown"
            )
        )
        percentages = row["coverage"]["percentages"]
        console.out.print(
            Text(
                "  Coverage · "
                + " · ".join(f"{name} {value:.1f}%" for name, value in percentages.items())
            )
        )
        for reason, count in row["gaps"].items():
            console.out.print(Text(f"  {reason.replace('_', ' ')} · {count}"))
        for source, amount in row["cost_sources"].items():
            label = {
                "provider": "Provider",
                "calculated_manual": "Calculated · manual fee",
                "calculated_public": "Calculated · public price",
                "calculated_api": "Calculated · API equivalent",
                "calculated_manual_api": "Calculated · custom API equivalent",
                "calculated_history": "Calculated · history",
            }[source]
            console.out.print(Text(f"  [{label}] USD {_usd(amount)}"))
        if failed["attempts"]:
            console.out.print(
                Text(
                    f"  Unsuccessful · USD {_usd(failed['reported_usd'])} reported "
                    f"({failed['priced']}/{failed['attempts']} priced, included)"
                )
            )
    console.out.print("API equivalents use standard rates. Estimates are not bills.")
