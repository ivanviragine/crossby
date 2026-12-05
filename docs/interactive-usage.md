# Interactive usage accounting

Interactive launch and resume still run the native terminal application, with
its existing approval and planning behavior. Token accounting is a separate,
read-only operation. A terminal capture does not always contain the native usage
ledger, and a context-window percentage is not the number of tokens spent.

## Exact native sessions

When the caller already knows the full native session ID, use:

```python
from pathlib import Path
from crossby.ai_tools import AbstractAITool

usage = AbstractAITool.get("grok").read_session_usage(
    "11111111-1111-4111-8111-111111111111",
    working_dir=Path("/path/to/project"),
)
```

The equivalent command is:

```bash
crossby stats --tool grok --session FULL_SESSION_UUID --directory /path/to/project
```

These are **cumulative native session snapshots**, including earlier resumed turns.
Reading the same session twice does not create two new usage events. Callers
must not add successive snapshots or add the session total to its individual
turns. Forked histories can also retain pre-fork counters or messages with
rewritten IDs. These snapshots are not suitable for summing spend across a
parent and its forks without independently established lineage. This API does not discover which session an interactive launch created,
choose a recent session, accept a title/prefix, or infer an ID from another
project's history. A caller with only terminal output and no exact native ID
still has the coverage described below; it must obtain the ID before using a
native reader.

Unreported fields remain `None`; explicit zero remains zero. A missing per-message
metric makes that aggregate metric unavailable, rather than turning it into a
partial session total. Native totals are preferred over reconstructed sums.
Crossby does not keep model prices or estimate costs. `reported_cost_usd` is
populated only from a numeric native cost.

## Provider audit

| Provider | Exact-session source and scope | Terminal capture / explicit native artifact |
| --- | --- | --- |
| Claude Code | The selected `CLAUDE_CONFIG_DIR` (default `~/.claude`), exact UUID JSONL file, and matching native `cwd`. Sum the latest usage for each assistant message ID; exclude sidechains. | Native assistant JSONL is supported directly. Legacy `in:` / `out:` status lines remain a compatibility format; custom status-line semantics are not a substitute for the native ledger. |
| Codex | The selected `CODEX_HOME` (default `~/.codex`), exact rollout UUID and matching session metadata/cwd. Read the latest `total_token_usage` snapshot, not the sum of snapshots or `last_token_usage`. | Native rollout JSONL or the last `Token usage:` exit footer. A capture with several different resume IDs does not get an inferred session ID. |
| Grok Build | `grok --no-auto-update usage FULL_UUID`; require the returned `sessionId` to match. Use its `session` totals once, not `session` plus `turns`. | The usage command's JSON artifact is supported. Ordinary TUI/context output has no supported spent-token parser. Legacy Cursor and Grok Build remain separate tools. |
| OpenCode | `opencode export FULL_SESSION_ID`; require the exported session ID and project directory to match. Sum unique assistant message IDs belonging to that session; foreign session records are excluded. Rewritten fork history remains part of the native snapshot; it is not new fork spend. | Native export JSON is supported. Ordinary TUI output is unavailable. The reader uses the export dialect verified for the installed 1.x CLI; incompatible newer command/schema versions return unavailable. |
| GitHub Copilot CLI | No independently verified exact-session ledger reader. | Native exit summaries report tokens and estimated premium requests. These are the provider's printed summary, not independently verified billing. Generic prose is not a provider usage summary. |
| Legacy Cursor | No trustworthy interactive usage source verified. | Unavailable. Its structured **headless** result is a separate supported accounting path. |
| Antigravity CLI | No trustworthy persisted spent-token source verified. | Unavailable. `/context` and status-line context counters are not promoted into spent tokens. Use the structured headless or collected-plan API when it reports usage. |
| Antigravity IDE / VS Code | No terminal session accounting contract. | Unavailable. |

Cache semantics remain provider- and source-specific. Codex rollout and Grok
ledger input counts already include cache reads, so cache is a subset and must
not be added again. Codex's terminal exit footer instead prints non-cached input
and a blended total excluding cache; its compatibility parser retains those
printed values. Use the exact-session reader for the raw cumulative counters.
Claude assistant `input_tokens` and OpenCode export `tokens.input` are retained
as reported, with cache reads in `cached_tokens`. Cache creation and reasoning
are not silently relabeled as cache reads or output. A source lacking a total
does not acquire one by treating missing categories as zero.

## Existing transcript clients

`adapter.parse_transcript(path)` remains supported. It accepts the provider's
recognized native JSON/JSONL artifact as well as the terminal summaries listed
above, and never queries an ambient native session. Use `--tool` with
`crossby stats path/to/export.json` to select its provider. The generic text
parser remains available for compatibility when the caller explicitly wants
best-effort keyword extraction; it is not authoritative provider accounting.

Consumers such as WADE that pass only captured terminal text do not
automatically gain native-ledger coverage for Grok Build or OpenCode. Those
callers need an exact native ID and the new reader, or an explicitly exported
native artifact. Missing evidence stays unavailable instead of matching a
global latest session. Interactive planning has the same accounting boundary;
managed headless and collected-plan results already carry their own optional
usage separately.

## Evidence and approach

- [Grok's session guide](https://github.com/xai-org/grok-build/blob/main/crates/codegen/xai-grok-pager/docs/user-guide/17-sessions.md) documents persistent sessions and `grok usage`. Grok Build 2.0.9 was checked against an exact disposable session: its native ledger returned input 12,899, output 23, cache reads 5,760 and total 12,922. Session queries already emit JSON; `--json` is for the separate account-quota query and is rejected with a session ID.
- [OpenCode CLI commands](https://opencode.ai/docs/cli/commands/) document explicit session exports. OpenCode's evolving CLI dialect is why Crossby validates the export shape rather than guessing a storage layout or selecting the newest database row.
- [Antigravity's status-line contract](https://antigravity.google/docs/cli/statusline/) describes context-window metadata; the [context command](https://antigravity.google/docs/cli/commands/context/) describes context occupancy. Neither establishes a cumulative spent-token ledger for these terminal captures.
- [ccusage's source criteria](https://ccusage.com/guide/source-support-qa) require identifiable native accounting records and reject estimates from transcript length. Its [OpenCode adapter](https://ccusage.com/guide/opencode/) also handles message identity, fork boundaries where recorded, and costs. [OpenCode fork-accounting reports](https://github.com/anomalyco/opencode/issues/31032) document versions that rewrite copied IDs without lineage; Crossby preserves that native history scope and does not claim a post-fork spending delta. Crossby uses the native export where available, avoiding a second private database schema implementation.
- [Codex's TUI token formatter](https://github.com/openai/codex/blob/main/codex-rs/tui/src/token_usage.rs) distinguishes blended display counters from raw native totals. These remain upstream-reported snapshots, not independent billing reconciliation; [upstream compaction-accounting reports](https://github.com/openai/codex/issues/47003) show why unrelated usage records must not be added speculatively.
- OpenCode 1.19.6 was checked in a disposable project with `opencode/deepseek-v4.1-flash-free`. The completed session's exact export reported input 3,880, output 3, cache reads 1,792, total 5,675 and native cost zero. An earlier advertised free backend returned HTTP 400; its failed session exported native zero counters. No successful interactive model run is claimed for that failed backend.

Regression tests cover native bindings, conflicting session metadata, duplicate
messages/snapshots, zero and missing metrics, foreign records and inherited history, bounded native
query failures, custom native homes, legacy footer layouts and CLI availability.
