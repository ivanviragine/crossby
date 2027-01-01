# Headless sessions

## Managed headless sessions

Library consumers have a typed boundary for an ordinary, non-Plan agent
session, implemented by every terminal adapter:

```python
from pathlib import Path

from crossby.ai_tools import (
    AbstractAITool,
    HeadlessInteractionMode,
    HeadlessNativeOutput,
    HeadlessSessionRequest,
    preflight_headless_session,
)

request = HeadlessSessionRequest(
    prompt="Implement the approved change",
    working_dir=Path.cwd(),
    native_output=HeadlessNativeOutput.TEXT,
    interaction_mode=HeadlessInteractionMode.UNATTENDED,
    timeout_seconds=600,
    idle_timeout_seconds=120,
)
adapter = AbstractAITool.get("codex")
if adapter.capabilities().supports_managed_headless_session:
    preflight = preflight_headless_session("codex", request)
    result = adapter.run_headless_session(request)
```

`HeadlessSessionRequest`, `HeadlessSessionPreflight`, `HeadlessEvent`, and
`HeadlessSessionResult` are frozen models that reject unknown fields. Native
text/JSON/JSONL selection is independent from an optional caller-provided JSON
Schema. One absolute monotonic deadline covers validation, version probing,
startup, callbacks, output parsing, and collection; idle and interaction
timeouts can only shorten it. `UNATTENDED` fails an unexpected question and
denies unresolved permissions. `BROKERED` requires an explicit interaction
handler. Expected cancellation, timeout, native failure, and invalid output are
terminal result statuses; unrecoverable spawn, protocol, or handler failures
raise `HeadlessTransportError` with a bounded, prompt-free partial result.
`final_json_present` distinguishes an explicit JSON `null` result from missing
structured output.

Claude Code JSONL and brokered runs may include `account_usage` when the native
turn reports quota windows. The snapshot includes its observation time, usage
percentages, and reset times when available. The separate `usage` field reports
tokens consumed by the session. Use `crossby usage --tool claude` to refresh the
current account quota on demand.

Existing `supports_headless` / `headless_flag` command construction, interactive
`launch()`, collected Plan sessions, and handoff summarization are unchanged.

### Verified unattended support matrix

Every row was verified against the exact CLI build named in `verified_version`,
which is also the runtime floor: an older install fails preflight with the
adapter's remediation rather than running with a guessed contract.

| Tool | Verified build | Native command | Prompt | Native outputs | Response schema | Unattended policy |
| --- | --- | --- | --- | --- | --- | --- |
| Claude Code | 2.1.263 | `claude --print` | stdin | text (from the json result), json, stream-json | `--json-schema` | `--permission-prompts none` denies anything that would prompt; `permission_denials` are reported |
| Codex CLI | 0.154.0 | `codex exec --json` | stdin (`-`) | text, jsonl | `--output-schema` | no approval channel exists in `exec`; the requested `--sandbox` and pinned `network_access` are the whole policy |
| Legacy Cursor | 2026.11.05-86047df | `agent --print` | stdin | text (from the stream-json result), json, stream-json | not supported | `--trust` clears the workspace-trust gate; `--force`/`--yolo` is never granted, so shell commands are refused, but print mode still applies file edits (use `read_only`) |
| Grok Build (`grok`) | 2.0.9 | `agent --single -` | stdin | text (from the stream-json result), json, stream-json | not supported | `--permission-mode dontAsk` declines interactive approvals. `read_only` narrows the tools to read and search and blocks web search, subagents, and MCP calls. |
| GitHub Copilot CLI | 1.0.105 | `copilot -s --output-format json` (prompt mode) | stdin | text (from the JSONL final answer) | not supported | `--no-ask-user` removes `ask_user`; `--allow-all-tools` is never emitted, so tools outside the session command policy are denied and counted as denials |
| OpenCode | 1.18.31 | `opencode run --format json` | stdin | text, jsonl | not supported | `--auto` is never emitted, so OpenCode's own noninteractive permission behavior stands |
| Antigravity CLI | 1.5.4 | `agy --print= --input-format stream-json` | stdin (one stream-json message) | text, json and stream-json, all from the stream-json result | `--json-schema` | `--print-timeout` carries the session's overall Crossby deadline (it bounds the whole run, not one idle stretch); a native waiting state fails the session instead of stalling |

No tool takes its prompt on the command line: argv is bounded by the OS
(32,767 UTF-16 units for a whole Windows command line) and visible to other
users in the process list. Every prompt is written to the child's stdin, so a
managed session's prompt has no size limit of its own. The command-line checks
that remain cover only adapter flags, such as a response schema.

Two request fields need a newer build than the row above on Claude Code, Codex
CLI and OpenCode (on legacy Cursor, Grok Build, Copilot and Antigravity CLI the row's build is
where they were verified); each adapter checks it before spawning anything and
names the build where it was verified.
`resume_id` continues that exact native session; the result must report the
same session, or it is invalid output. `read_only=True` applies the adapter's
verified read-only profile, or refuses the request; it is never approximated
with prompt text. The ask guide lists the read-only profiles by tool
and build. [Read-only profiles](ask.md#read-only-profiles)

Claude keeps Skill by default. Set `allow_skills=False` on an AskRequest or a
read-only HeadlessSessionRequest to keep Read, Grep, Glob and project instructions
without Skill. For optional Git, file listing and search, see
[project inspection](ask.md#inspecting-a-project-from-python).

The runtime evidence covers both read-only profiles and native resume.
[Unattended verification](unattended-headless-verification.md)

Every unattended child also gets `PWD` set to its working directory: OpenCode takes
its working directory from an inherited `PWD` rather than from the process
cwd, so it would otherwise act on the caller's folder.

Unattended behavior is uniform above the adapters. An unattended run never
inherits parent stdin — its prompt is written to a pipe that is then closed.
A failed or short prompt write is a
transport failure, never an eligible native success. An unexpected native
question fails the session; an unresolved permission is denied. A native
terminal error, waiting state, or missing, repeated, or conflicting terminal
evidence is never reported as success just because the exit status was `0`.
For framed output, Claude Code, legacy Cursor, Grok Build, Antigravity CLI, and OpenCode reject
every later frame after their terminal result or stop; Codex rejects every later
typed frame. A timeout or cancellation kills the whole owned process group and returns
a bounded, prompt-free result that keeps the session, thread, or conversation
ID observed before the deadline. Native stderr is reported only as a fixed
diagnostic, so caller-visible warnings cannot echo session content. Codex native
error and failed-turn messages are likewise summarized without copying native
text.

Claude Code, Codex CLI, and Antigravity CLI accept `response_schema` for
unattended sessions. Claude and Antigravity also
require JSON or streaming-JSON output for a schema, because that is the only
wire on which each exposes structured output. With a schema, `final_json` is
the validated structured output; otherwise `TEXT` returns the final response
text and `JSON`/`JSONL` return the native object that carried it, exactly as
the CLI emitted it.

### Brokered sessions

Set `interaction_mode=BROKERED` and supply an interaction handler to select
the brokered transport.

| Tool | Brokered transport | Verified build | Output | Native interactions | Resume | Native abort |
| --- | --- | --- | --- | --- | --- | --- |
| Claude Code | optional Agent SDK | CLI 2.1.263; SDK 0.2.165 (deterministic fixtures) | text, JSON, JSONL; response schemas | `AskUserQuestion` and tool permissions | exact session | SDK `interrupt()` |
| GitHub Copilot | optional Python SDK | runtime 1.0.97; SDK 1.0.21 | text | legacy questions, permissions and supported SDK UI forms | exact session | SDK `abort()` |
| Codex CLI | app-server | 0.162.1 | text | questions, command/file and built-in permissions, MCP form/URL elicitation | exact thread | exact `turn/interrupt` |
| Legacy Cursor | ACP | 2026.09.10-fd3934a | text | questions and permissions | exact session via `session/load` | exact `session/cancel` |
| Grok Build (`grok`) | ACP | 2.0.9 | text | permission requests | exact session via `session/load` | exact `session/cancel` |
| OpenCode | authenticated loopback server | 1.19.0 | text | session questions and permissions | exact session | session abort for newly created sessions |
| Antigravity CLI | JSON/stream-JSON continuation | 1.2.6 | JSON, JSONL | questions only | exact conversation ID | no native abort |

Brokered requests reject unsupported output, schema, resume, approval, sandbox,
and command policy combinations during preflight. Codex and Cursor preserve
native request and option IDs; OpenCode binds assistant completion and pending
interactions to the submitted user message ID through each assistant's native
`parentID`, and replies through the pending request ID;
Antigravity permits at most nine invocations under one deadline.
Each Antigravity continuation is checked against native command-size limits;
an oversized answer or option label fails the session before another process starts.
Antigravity exposes no authoritative permission channel, so it never advertises
permission brokering. Codex, legacy Cursor, Grok Build, and OpenCode accept only text in brokered
mode; Antigravity accepts JSON or JSONL, including schema-constrained output.
Legacy Cursor rejects model or effort overrides on a loaded session. Grok Build
accepts a plain model ID for a new brokered session and uses the model's default
effort. Resuming a Grok Build session keeps its original model. OpenCode
rejects new command rules on a resumed session. OpenCode does not send a
session-wide abort for resumed sessions because another client may be using
the same session; cancellation still cleans up this run's server process.
See [brokered verification](brokered-headless-verification.md) for terminal
bindings and limitations.

Install `pip install "crossby[claude-sdk]"` to enable Claude's brokered profile.
The SDK is optional and pinned to `0.2.165`; a missing, broken, or incompatible
install fails brokered preflight with remediation while unattended and
interactive launches remain available. The installed `claude` CLI must also
meet the version floor. SDK dispatch is tested with deterministic child-process
fixtures; this is not a claim of live model verification.

Install `pip install "crossby[copilot-sdk]"` for Copilot's brokered profile.
It requires exactly `github-copilot-sdk==1.0.21`, Copilot CLI/runtime `1.0.97`
and protocol 3. Missing or incompatible support fails before the task starts;
the installed CLI is used with automatic updates disabled. This integration
accepts text output and the `ON_REQUEST` approval posture. Response schemas,
JSON/JSONL, effort, explicit network access and disabling the tool-managed
sandbox are unsupported. URL elicitation and unaudited MCP form dialects fail
closed with guidance to use a native UI host. The pinned
Copilot CLI is older than the default minimum for `crossby ask`, so one
installation cannot serve both.

`HeadlessSessionRequest.launch_context` accepts a frozen `HeadlessLaunchContext`
with native `allow_tools`, `allow_urls` and resolved `excluded_mcp_servers`.
The helper `crossby.ai_tools.copilot_sdk.launch_context(scene=..., ...)` converts
existing scene/profile inputs. Rules are added only to native session scope;
existing denials and managed restrictions remain authoritative. Other transports
reject nonempty context instead of silently dropping it. Tool approval rules
control permission, independently from model tool visibility.

Copilot questions preserve exact choice strings and native freeform permission.
Permissions preserve the original native input and authoritative resolved cwd
or path when supplied. SDK UI form metadata is retained for the handler;
suggested enum values do not prohibit freeform answers. Form responses use
`SessionInteractionResponse.content`, while a legacy question uses a native
option ID or permitted answer. Cancellation invokes SDK abort before owned
process cleanup, and retains safely observed session IDs for resume.

Claude preserves the native wire request ID separately from the tool-use ID.
Question text is the native answer key, and option labels are the native option
identities. Multi-select responses use arrays of labels; free text is forwarded
verbatim. Permissions require explicit approval; `operation.native_input`
contains detached authoritative tool arguments, including edit contents.
Explicit command allowlists use native Bash rules and exclude ambient settings;
Claude may execute pre-authorized tools without a permission callback.
`AskUserQuestion` is always routed to the handler. Usage events retain native
cost as `payload.cost_usd`; cost payloads that reproduce the protected prompt
are omitted. Token counts and exact session ID are in the result.
Claude's sandbox remains tool-managed; `sandbox=False` and
`network_access=True` are unsupported. The shared headless request has no scene
or arbitrary tool-list field, so those launch concerns cannot be forwarded here.

```python
from pathlib import Path

from crossby.ai_tools import AbstractAITool
from crossby.models.ai import (
    AIToolID,
    HeadlessInteractionMode,
    HeadlessSessionRequest,
    PlanInteractionOutcome,
    SessionInteractionResponse,
)


def answer_native_request(interaction):
    # Replace this with your application's question and permission decisions.
    return SessionInteractionResponse(
        outcome=PlanInteractionOutcome.CANCELLED,
    )

tool = AbstractAITool.get(AIToolID.CODEX)
request = HeadlessSessionRequest(
    prompt="Review this module and summarize the changes",
    working_dir=Path.cwd(),
    interaction_mode=HeadlessInteractionMode.BROKERED,
)
result = tool.run_headless_session(request, interaction_handler=answer_native_request)
```

The handler receives a `SessionInteraction` with native IDs and returns a
`SessionInteractionResponse`. It should choose an offered option ID or provide
an allowed free-form answer. Permission decisions require an explicit native
option or approval of a structured built-in request. A denied or skipped Codex
built-in permission sends an empty turn-scoped grant; a missing, late, or invalid
answer never becomes a native approval. Legacy Cursor, Grok Build, and Antigravity
CLI require a model when an unattended headless request specifies `effort`.
Grok Build sends the exact `reasoning_effort` in the native model selector.
The CLI validates the tier for that model. Legacy Cursor accepts the request only when the model encodes the requested
tier exactly: matching `[effort=…]` overrides and registered bare-medium
families are preserved, while `auto`, malformed or conflicting overrides,
unknown models, and unavailable tiers fail before spawning. For Antigravity,
the model must be a Gemini family with the requested native tier, and an
already-suffixed ID must encode the same effort. Otherwise the request fails
before spawning. With no separate `effort`, a suffixed Antigravity model must
still be a known valid native tier (apart from the fixed provider ID
`gpt-oss-120b-medium`); Crossby rejects a suffix it would otherwise normalize
or drop rather than launch a different model.

`docs/unattended-headless-verification.md` records exactly what was probed on
each build, including the two places where a live capture was unavailable and a
documented contract was used instead.

## Runtime subagent readiness

Agent-definition sync and conversion do not establish that a tool can spawn an
independent agent context. Library callers can check the exact ordinary launch:

```python
from crossby.ai_tools import AbstractAITool, HeadlessSessionRequest

adapter = AbstractAITool.get(selected_tool)
request = HeadlessSessionRequest(prompt="Review the change", working_dir=project_dir)
status = adapter.subagent_spawning_status(request=request)
manifest["subagent_spawning"] = status.model_dump(mode="json")
if status.is_available:
    # The caller may request delegation in this context.
    result = adapter.run_headless_session(request)
```

Only `available` is truthy. `disabled`, `unsupported`, and `unknown` all fail
closed; an audited family declaration alone never grants readiness. This is
capability/readiness evidence, not proof that a particular run actually delegated.

Codex checks native effective configuration, managed requirements, feature state,
and the selected model's delegation metadata through bounded read methods. It
creates no thread, starts no model turn, invokes no tool, and does not edit or
enable user configuration. Native startup can contact the installed tool's usual
service and refresh its catalog/cache. Claude reports `unknown` when its effective
managed policy cannot be established, or `disabled` for an explicit native tool-pool
exclusion. Other unaudited adapters report `unknown`. Brokered, resumed, planning,
and unmodeled launch contexts fail closed. See the [developer API contract](
../CONTRIBUTING.md#runtime-subagent-readiness) for supported contexts and probe bounds.
