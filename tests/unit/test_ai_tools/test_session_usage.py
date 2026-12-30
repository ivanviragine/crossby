"""Exact native accounting identities and per-provider snapshot semantics."""

import json
import subprocess
from pathlib import Path
from unittest.mock import Mock

import pytest

from crossby.ai_tools import AbstractAITool
from crossby.ai_tools.grok_build import GrokBuildAdapter
from crossby.ai_tools.plan_process import CapturedProcess
from crossby.models.ai import AIToolID

SESSION = "11111111-1111-4111-8111-111111111111"
OTHER = "22222222-2222-4222-8222-222222222222"


def claude_row(message_id="msg-1", session_id=SESSION, cwd="/workspace", **usage):
    return {
        "type": "assistant",
        "sessionId": session_id,
        "cwd": cwd,
        "message": {"id": message_id, "usage": usage},
    }


def codex_rows(cwd="/workspace", session_id=SESSION):
    return [
        {"type": "session_meta", "payload": {"id": session_id, "cwd": cwd}},
        {
            "type": "event_msg",
            "payload": {
                "type": "token_count",
                "info": {
                    "total_token_usage": {
                        "input_tokens": 100,
                        "output_tokens": 5,
                        "cached_input_tokens": 80,
                        "total_tokens": 105,
                    },
                    "last_token_usage": {"input_tokens": 100, "output_tokens": 5},
                },
            },
        },
        {
            "type": "event_msg",
            "payload": {
                "type": "token_count",
                "info": {
                    "total_token_usage": {
                        "input_tokens": 200,
                        "output_tokens": 9,
                        "cached_input_tokens": 180,
                        "total_tokens": 209,
                    },
                    "last_token_usage": {"input_tokens": 100, "output_tokens": 4},
                },
            },
        },
    ]


def grok_document(session_id=SESSION):
    return {
        "sessionId": session_id,
        "session": {
            "inputTokens": 12899,
            "outputTokens": 23,
            "cachedReadTokens": 5760,
            "totalTokens": 12922,
        },
        "turns": [
            {
                "inputTokens": 12899,
                "outputTokens": 23,
                "cachedReadTokens": 5760,
                "totalTokens": 12922,
            }
        ],
    }


def opencode_message(message_id="msg-1", session_id="ses_123", **tokens):
    return {
        "info": {
            "id": message_id,
            "role": "assistant",
            "sessionID": session_id,
            "tokens": tokens,
            "cost": 0,
        }
    }


def write_jsonl(path: Path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(row) for row in rows))


def test_claude_uses_last_snapshot_per_message_and_preserves_missing_totals(tmp_path):
    path = tmp_path / "native.jsonl"
    rows = [
        claude_row(input_tokens=10, output_tokens=1, cache_read_input_tokens=0),
        claude_row(input_tokens=10, output_tokens=3, cache_read_input_tokens=0),
        claude_row("msg-2", input_tokens=7, output_tokens=2, cache_read_input_tokens=0),
        {**claude_row("child", input_tokens=9999), "isSidechain": True},
    ]
    write_jsonl(path, rows)
    usage = AbstractAITool.get("claude").parse_transcript(path)
    assert usage.session_id == SESSION
    assert usage.input_tokens == 17 and usage.output_tokens == 5
    assert usage.cached_tokens == 0 and usage.total_tokens is None
    assert usage.raw_transcript_path == path


def test_claude_missing_metric_in_one_message_is_not_zero_or_partial_total(tmp_path):
    path = tmp_path / "native.jsonl"
    write_jsonl(
        path, [claude_row(input_tokens=10, output_tokens=3), claude_row("msg-2", output_tokens=0)]
    )
    usage = AbstractAITool.get("claude").parse_transcript(path)
    assert usage.input_tokens is None and usage.output_tokens == 3
    assert usage.cached_tokens is None


def test_ambiguous_claude_native_file_is_unavailable(tmp_path):
    path = tmp_path / "native.jsonl"
    write_jsonl(
        path, [claude_row(input_tokens=10), claude_row("msg-2", session_id=OTHER, input_tokens=999)]
    )
    usage = AbstractAITool.get("claude").parse_transcript(path)
    assert usage.input_tokens is None and usage.session_id is None


def test_codex_cumulative_snapshots_are_replaced_not_added_and_cache_is_subset(tmp_path):
    path = tmp_path / "rollout.jsonl"
    rows = codex_rows()
    write_jsonl(path, [*rows, rows[-1]])
    usage = AbstractAITool.get("codex").parse_transcript(path)
    assert usage.session_id == SESSION
    assert usage.total_tokens == 209
    assert usage.input_tokens == 200 and usage.output_tokens == 9
    assert usage.cached_tokens == 180


def test_codex_mismatched_metadata_is_unavailable(tmp_path):
    path = tmp_path / "rollout.jsonl"
    write_jsonl(path, [*codex_rows(), codex_rows(session_id=OTHER)[0]])
    usage = AbstractAITool.get("codex").parse_transcript(path)
    assert usage.total_tokens is None and usage.session_id is None


def test_opencode_export_deduplicates_messages_and_excludes_foreign_records(tmp_path):
    path = tmp_path / "export.json"
    path.write_text(
        json.dumps(
            {
                "info": {"id": "ses_123", "directory": "/workspace"},
                "messages": [
                    opencode_message(input=10, output=1, cache={"read": 0}),
                    opencode_message(input=10, output=3, cache={"read": 0}),
                    opencode_message("msg-2", input=7, output=0, cache={"read": 4}),
                    opencode_message("parent", "ses_parent", input=9999),
                ],
            }
        )
    )
    usage = AbstractAITool.get("opencode").parse_transcript(path)
    assert usage.session_id == "ses_123"
    assert usage.input_tokens == 17 and usage.output_tokens == 3
    assert usage.cached_tokens == 4 and usage.total_tokens is None
    assert usage.reported_cost_usd == 0


def test_grok_export_uses_session_totals_without_adding_turns_or_cache_twice(tmp_path):
    path = tmp_path / "usage.json"
    path.write_text(json.dumps(grok_document()))
    usage = AbstractAITool.get("grok").parse_transcript(path)
    assert usage.session_id == SESSION
    assert usage.input_tokens == 12899 and usage.total_tokens == 12922
    assert usage.cached_tokens == 5760 and usage.output_tokens == 23


@pytest.mark.parametrize(
    "tool", ["grok", "cursor", "opencode", "antigravity-cli", "codex", "copilot", "claude"]
)
def test_context_or_generic_prose_is_not_provider_spent_usage(tmp_path, tool):
    path = tmp_path / "terminal.log"
    path.write_text("Context: 50% of 200000 tokens\nTotal tokens: 100000\nInput tokens: 99999\n")
    usage = AbstractAITool.get(tool).parse_transcript(path)
    assert usage.total_tokens is None and usage.input_tokens is None
    assert usage.raw_transcript_path == (None if tool == "antigravity-cli" else path)


@pytest.mark.parametrize("tool", ["grok", "opencode", "codex", "claude"])
def test_malformed_native_artifact_is_not_reparsed_as_generic_prose(tmp_path, tool):
    path = tmp_path / "native.log"
    path.write_text('{"payload":"Total tokens: 99999", not valid JSON}')
    usage = AbstractAITool.get(tool).parse_transcript(path)
    assert usage.total_tokens is None


def test_grok_exact_session_query_is_bounded_and_checks_returned_identity(tmp_path, monkeypatch):
    run = Mock(return_value=CapturedProcess(0, json.dumps(grok_document()), ""))
    monkeypatch.setattr("crossby.ai_tools.session_usage.run_captured", run)
    adapter = GrokBuildAdapter("grok")
    usage = adapter.read_session_usage(SESSION, working_dir=tmp_path)
    assert usage.total_tokens == 12922
    assert run.call_args.args[0][-2:] == ["usage", SESSION]
    assert "--json" not in run.call_args.args[0]
    assert run.call_args.kwargs == {"cwd": tmp_path.resolve(), "timeout": 10}
    run.return_value = CapturedProcess(0, json.dumps(grok_document(OTHER)), "")
    assert adapter.read_session_usage(SESSION, working_dir=tmp_path).total_tokens is None


@pytest.mark.parametrize("session_id", ["", "latest", "--help", "../foreign", SESSION[:8]])
def test_native_queries_never_accept_implicit_or_prefix_session_selection(
    tmp_path, monkeypatch, session_id
):
    run = Mock()
    monkeypatch.setattr("crossby.ai_tools.session_usage.run_captured", run)
    for tool in ("grok", "opencode", "claude", "codex"):
        assert (
            AbstractAITool.get(tool)
            .read_session_usage(session_id, working_dir=tmp_path)
            .total_tokens
            is None
        )
    run.assert_not_called()


@pytest.mark.parametrize(
    "failure",
    [
        PermissionError("denied"),
        subprocess.TimeoutExpired("native", 10),
        ValueError("malformed native output"),
    ],
)
def test_native_query_failure_is_unavailable_without_exposing_payload(
    tmp_path, monkeypatch, failure
):
    monkeypatch.setattr("crossby.ai_tools.session_usage.run_captured", Mock(side_effect=failure))
    usage = GrokBuildAdapter("grok").read_session_usage(SESSION, working_dir=tmp_path)
    assert usage.total_tokens is None and usage.session_id is None


def test_opencode_query_requires_exact_id_and_project(tmp_path, monkeypatch):
    document = {
        "info": {"id": "ses_123", "directory": str(tmp_path.resolve())},
        "messages": [opencode_message(input=0, output=0)],
    }
    run = Mock(return_value=CapturedProcess(0, json.dumps(document), ""))
    monkeypatch.setattr("crossby.ai_tools.session_usage.run_captured", run)
    adapter = AbstractAITool.get("opencode")
    assert adapter.read_session_usage("ses_123", working_dir=tmp_path).input_tokens == 0
    assert run.call_args.args[0] == ["opencode", "export", "ses_123"]
    document["info"]["directory"] = "/foreign"
    run.return_value = CapturedProcess(0, json.dumps(document), "")
    assert adapter.read_session_usage("ses_123", working_dir=tmp_path).input_tokens is None


@pytest.mark.parametrize("tool", ["claude", "codex"])
def test_native_log_lookup_uses_exact_id_project_and_selected_home(tmp_path, monkeypatch, tool):
    home = tmp_path / "selected-home"
    if tool == "claude":
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home))
        path = home / "projects" / "project" / f"{SESSION}.jsonl"
        rows = [claude_row(cwd=str(tmp_path), input_tokens=0, output_tokens=0)]
        duplicate = path.with_name(OTHER + ".jsonl")
    else:
        monkeypatch.setenv("CODEX_HOME", str(home))
        path = home / "sessions" / "2026" / f"rollout-2026-12-05-{SESSION}.jsonl"
        rows = codex_rows(cwd=str(tmp_path))
        duplicate = path.with_name(f"rollout-2026-12-04-{OTHER}.jsonl")
    write_jsonl(path, rows)
    write_jsonl(duplicate, rows)
    usage = AbstractAITool.get(tool).read_session_usage(SESSION, working_dir=tmp_path)
    assert usage.session_id == SESSION and usage.input_tokens is not None
    assert usage.raw_transcript_path == path
    assert (
        AbstractAITool.get(tool).read_session_usage(OTHER, working_dir=tmp_path).session_id is None
    )
    assert (
        AbstractAITool.get(tool).read_session_usage(SESSION, working_dir=home).input_tokens is None
    )


def test_unsupported_native_session_sources_remain_explicitly_unavailable(tmp_path):
    for tool in (AIToolID.CURSOR, AIToolID.ANTIGRAVITY_CLI, AIToolID.COPILOT):
        usage = AbstractAITool.get(tool).read_session_usage(SESSION, working_dir=tmp_path)
        assert usage.input_tokens is None and usage.session_id is None


def test_codex_terminal_last_footer_wins_without_double_counting_cache(tmp_path):
    path = tmp_path / "terminal.log"
    path.write_text(
        "Token usage: total=105 input=100 (+ 80 cached) output=5\n"
        "Token usage: input=200 (+ 180 cached) output=9\n"
    )
    usage = AbstractAITool.get("codex").parse_transcript(path)
    assert usage.total_tokens == 209 and usage.cached_tokens == 180


def test_codex_terminal_reported_zero_is_not_missing(tmp_path):
    path = tmp_path / "terminal.log"
    path.write_text("Token usage: total=0 input=0 output=0\n")
    usage = AbstractAITool.get("codex").parse_transcript(path)
    assert usage.total_tokens == 0 and usage.input_tokens == 0


@pytest.mark.parametrize(
    "tool,filename,expected",
    [
        ("grok", "grok_usage.json", (12899, 23, 5760, 12922)),
        ("opencode", "opencode_export.json", (3880, 3, 1792, 5675)),
    ],
)
def test_sanitized_native_usage_fixtures(tool, filename, expected):
    path = Path(__file__).parents[2] / "fixtures" / "transcripts" / filename
    usage = AbstractAITool.get(tool).parse_transcript(path)
    assert (
        usage.input_tokens,
        usage.output_tokens,
        usage.cached_tokens,
        usage.total_tokens,
    ) == expected


def test_copilot_repeated_summary_is_not_added_twice(tmp_path):
    path = tmp_path / "terminal.log"
    path.write_text(
        "Total usage est. 2 Premium requests\n"
        "gpt-4.1 100 in, 10 out, 50 cached (Est. 2 Premium requests)\n"
        "Total usage est. 0 Premium requests\n"
        "gpt-4.1 0 in, 0 out, 0 cached (Est. 0 Premium requests)\n"
    )
    usage = AbstractAITool.get("copilot").parse_transcript(path)
    assert usage.input_tokens == 0 and usage.output_tokens == 0
    assert usage.premium_requests == 0 and usage.total_tokens is None


@pytest.mark.parametrize("tool", ["claude", "codex", "opencode"])
def test_native_directory_binding_resolves_symlinks_and_rejects_foreign_paths(tmp_path, tool):
    from crossby.ai_tools import session_usage

    project = tmp_path / "project"
    project.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(project, target_is_directory=True)
    stored = str(alias) + "/"
    if tool == "claude":
        text = json.dumps(claude_row(cwd=stored, input_tokens=0))
        reader = session_usage.claude_usage
    elif tool == "codex":
        text = "\n".join(json.dumps(row) for row in codex_rows(cwd=stored))
        reader = session_usage.codex_usage
    else:
        text = json.dumps(
            {
                "info": {"id": "ses_123", "directory": stored},
                "messages": [opencode_message(input=0)],
            }
        )
        reader = session_usage.opencode_usage
    usage = reader(text, working_dir=project)
    assert usage is not None and usage.input_tokens is not None
    rejected = reader(text, working_dir=tmp_path)
    assert rejected is None or rejected.input_tokens is None


def test_opencode_snapshot_retains_native_history_when_a_fork_rewrites_ids(tmp_path):
    path = tmp_path / "fork.json"
    path.write_text(
        json.dumps(
            {
                "info": {"id": "ses_fork", "directory": "/workspace"},
                "messages": [
                    opencode_message("rewritten-history", "ses_fork", input=10),
                    opencode_message("new", "ses_fork", input=3),
                ],
            }
        )
    )
    # Native 1.x exports do not prove the fork boundary. Never invent a delta.
    assert AbstractAITool.get("opencode").parse_transcript(path).input_tokens == 13


@pytest.mark.parametrize(
    "tool,filename", [("grok", "grok_usage.json"), ("opencode", "opencode_export.json")]
)
def test_native_exports_accept_utf8_bom(tmp_path, tool, filename):
    source = Path(__file__).parents[2] / "fixtures" / "transcripts" / filename
    path = tmp_path / "export.json"
    path.write_bytes(b"\xef\xbb\xbf" + source.read_bytes())
    assert AbstractAITool.get(tool).parse_transcript(path).input_tokens is not None


@pytest.mark.parametrize(
    "tool,footer",
    [
        ("claude", "in: 10 out: 2"),
        ("codex", "Token usage: total=12 input=10 output=2"),
        (
            "copilot",
            "Total usage est. 0 Premium requests\n"
            "gpt-4.1 10 in, 2 out, 0 cached (Est. 0 Premium requests)",
        ),
    ],
)
def test_large_terminal_capture_retains_its_exit_summary(tmp_path, tool, footer):
    path = tmp_path / "large-terminal.log"
    with path.open("wb") as stream:
        stream.write(b"Terminal session\n")
        stream.seek(17 * 1024 * 1024)
        stream.write(("\n" + footer + "\n").encode())
    usage = AbstractAITool.get(tool).parse_transcript(path)
    assert usage.input_tokens == 10 and usage.output_tokens == 2


def test_common_parser_preserves_full_opencode_id():
    from crossby.ai_tools.transcript import extract_token_usage_from_text

    usage = extract_token_usage_from_text("opencode -s ses_sanitized_123-suffix")
    assert usage.session_id == "ses_sanitized_123-suffix"


@pytest.mark.parametrize("tool", ["claude", "codex"])
def test_native_logs_stream_final_usage_past_16_mib(tmp_path, monkeypatch, tool):
    from crossby.ai_tools.claude import _plan_session_usage

    if tool == "claude":
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
        path = tmp_path / "projects" / "project" / f"{SESSION}.jsonl"
        rows = [claude_row(cwd=str(tmp_path), input_tokens=n) for n in (100, 200)]
    else:
        monkeypatch.setenv("CODEX_HOME", str(tmp_path))
        path = tmp_path / "sessions" / f"rollout-2026-{SESSION}.jsonl"
        rows = codex_rows(cwd=str(tmp_path))
    adapter = AbstractAITool.get(tool)
    write_jsonl(path, rows)
    expected = adapter.parse_transcript(path)
    with path.open("w", encoding="utf-8-sig") as stream:
        stream.write(json.dumps(rows[0]) + "\n")
        block = '{"text":"' + "x" * 8180 + '🌻"}\n'
        for _ in range(2200):
            stream.write(block)
        for row in rows[1:]:
            stream.write(json.dumps(row) + "\n")
    assert path.stat().st_size > 17 * 1024 * 1024
    assert adapter.parse_transcript(path) == expected
    assert adapter.read_session_usage(SESSION, working_dir=tmp_path) == expected
    assert expected.input_tokens == 200
    if tool == "claude":
        assert _plan_session_usage(tmp_path, SESSION).input_tokens == 200


def test_usage_read_failure_warns_once_without_transcript(tmp_path, caplog):
    path = tmp_path / "broken.jsonl"
    path.write_text(json.dumps(claude_row(input_tokens=42)) + '\n{"private message"')
    usage = AbstractAITool.get("claude").parse_transcript(path)
    assert usage.input_tokens is None
    assert caplog.text.count(str(path)) == 1
    assert "private message" not in caplog.text
