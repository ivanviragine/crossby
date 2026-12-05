"""crossby stats — parse session transcripts for token usage."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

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
) -> None:
    """Parse a session transcript and display token usage statistics.

    Automatically detects the transcript format (Claude, Copilot, Codex, or
    generic). Optionally specify --tool for tool-specific parsing.
    """
    from crossby.ai_tools.base import AbstractAITool
    from crossby.ai_tools.transcript import (
        format_count,
        parse_copilot_transcript,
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
            usage = parse_copilot_transcript(transcript_path)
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
