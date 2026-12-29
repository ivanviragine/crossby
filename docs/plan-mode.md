# Plan mode

## Native plan mode

Native planning has two deliberately separate surfaces:

- `launch(..., plan_mode=True)` enters native plan mode for a human and keeps the
  historical exit-code return value. `supports_plan_mode` is this
  **activation-only** compatibility view.
- `run_plan_session(PlanSessionRequest(...))` owns activation, interaction,
  exact-session collection, validation, and cleanup, then returns normalized
  Markdown plus provenance. `supports_plan_session` is true only when that full
  lifecycle is deterministic.

A positional prompt containing `/plan` is still ordinary text. Codex interactive
startup instead submits the native slash command separately through its terminal. Plan mode,
sandbox confinement, and approval policy are independent request dimensions; a
collector either preserves a supported choice or rejects it. Static unsupported
requests fail before spawning; native model-availability checks finish before
the first planning prompt.
Unknown and below-floor CLI versions also fail before a harness process starts.
`PlanSessionRequest` rejects unknown fields instead of silently applying a
default. An optional `command_policy=PlanCommandPolicy(...)` preauthorizes only
the named commands for that collected session. It accepts exact simple commands
and the existing canonical `command:arguments:*` form (a trailing ` *` is also
accepted); compound shell syntax, expansions, internal wildcards, blank entries,
and duplicates fail Pydantic validation. Preauthorization suppresses permission
prompts for matched operations. It is not a sandbox and does not claim that an
unmatched command can never run.

Command policy, sandbox, network access, trusted directories, and approval policy
compose independently. Sandbox/network select the execution environment;
`trusted_dirs` extends the directories explicitly available to a collector and,
for callback matching, the valid execution roots; command policy handles only
command preauthorization; `approval_policy` controls unmatched permission
requests. A match never grants file, network, MCP, or extra filesystem targets.
Explicit conflicts fail instead of selecting a broader mode. `tool-managed` in
the matrix describes native harness behavior, not guaranteed confinement.

Grok Build uses `grok` as its Crossby tool ID. Its ACP collector accepts an
optional plain model ID and uses the model's default reasoning effort. It
collects the native plan at the review gate and cancels the turn before
implementation starts.

Legacy Cursor's default ACP collector and Antigravity CLI require an explicit `model` with explicit
`effort`. Legacy Cursor opts into ACP's parameterized model picker, selects the exact
advertised base model, applies the advertised reasoning-effort and optional
thinking/fast variant options, and verifies all returned values before prompting;
`auto`, unavailable models/tiers, and conflicting model-encoded tiers are rejected.
Antigravity
requires a compatible Gemini model whose native effort tier matches the request;
missing, non-Gemini, unavailable, or conflicting model tiers are rejected before
the collector launches. OpenCode collection accepts only `low`, `medium`, and
`high` and passes the exact provider/model and variant to its native session API:
interactive launches retain the legacy `xhigh`/`max` → `high` normalization, but
a collected session rejects tiers the adapter cannot preserve exactly.
OpenCode also requires that the selected model advertise the requested variant
through its native provider API. Disabled or missing variants fail before
prompting. With effort but no explicit model, Crossby uses the native plan
agent's configured model, then the configured default model, and pins the model
it validated. If neither is configured, supply `model="provider/model"`;
Crossby does not guess from private recent-model state. Omitting effort keeps
OpenCode's native default selection unchanged.

Support matrix (contracts verified against the listed builds):

| Tool | Native selector | Collector / exact binding | Interaction | Sandbox / approval | Command preauthorization | Verified floor | Remediation |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Claude Code | `--permission-mode plan` | Interactive CLI; one `.md` in a fresh UUID `plansDirectory` | Native terminal | Tool-managed / tool-managed | Native per-invocation `--allowedTools`; user/project/local settings sources excluded | 2.1.263 | Use a project-contained `plan_output_dir`; replaced directories/files are rejected, and partial artifacts are retained on failure |
| Codex CLI | `collaborationMode.mode = "plan"` | Headerless app-server JSONL; exact thread + turn + completed plan-item IDs, successful turn completion, and zero process exit | Callback | Preserved / preserved (`on-request`, `never`) | Callback matching of authoritative simple commands; approve once only | 0.153.4 | Collection returns only after the bound turn completes successfully, its background terminals are cleaned, and app-server exits cleanly; interactive launch uses the separate terminal startup adapter described below |
| Legacy Cursor CLI | ACP `session/set_mode` → `plan` | ACP; configured model + thought level + thinking/fast state, exact session + blocking `cursor/create_plan` request ID + successful `end_turn` + zero process exit | Callback, including separate final plan outcome | Preserved / preserved (`on-request`, `never`) | Unsupported; verified permission requests omit authoritative command input | 2026.09.02-c22c1a3 | Supply an ACP-advertised model and effort plus a handler for questions and the non-executing final outcome; remove explicit command policy or choose another collector |
| Legacy Cursor CLI (headless opt-in) | `--mode plan --print --output-format stream-json` with a closed `--allowed-tools` set | Fresh session initialization and cwd + successful completed `createPlanToolCall` + final success + zero exit | Unattended; questions fail collection, callback handlers are rejected | Explicit sandbox; read/planning tools only, no implementation approval | Unsupported; shell tools are excluded | 2026.11.22-e9042b2 | Set `transport="headless_cli"` and an explicit model; omit effort for fixed-setting models, or supply an exactly supported tier; use ACP for callbacks |
| Grok Build (`grok`) | ACP `session/set_mode` → `plan` | Exact session and plan tool call from `_x.ai/exit_plan_mode`, then a confirmed cancellation | Permission callbacks | Preserved / preserved (`on-request`, `never`) | Unsupported | 2.0.9 | Use the default ACP transport and the model's default effort |
| GitHub Copilot CLI | Interactive `--plan` | Collected sessions unsupported | Native terminal for interactive launch only | No collected-session policy | Unsupported | 1.0.83 (interactive activation) | Use interactive `launch(..., plan_mode=True)` or another collector; the verified headless transport omits `ask_user`, so native question callbacks and continuation are unavailable |
| OpenCode | Native session API `agent="plan"` | Authenticated loopback server; fresh session ID + completed plan-message ID + `export <exact-id>` | Live question/permission callbacks, including multi-select and separate plan approval | Tool-managed / tool-managed | Native session rules: catch-all ask, then scoped shell allows | 1.18.29 | Exported directories and terminal message must match the launched session; collection uses the native server because `run --format json` disables questions |
| Antigravity CLI | `--mode plan` | Headless JSON; case-insensitive terminal status + exact conversation ID + requested schema echo + `structured_output.plan` | Resumable callback | Tool-managed / tool-managed | Unsupported; no authoritative permission channel | 1.2.0 | Free text and private brain storage are not artifact fallbacks; remove explicit command policy or choose another collector |
| VS Code | Unsupported | None | None | Unsupported | Unsupported | 1.136.1 | Select plan mode manually or use a complete terminal collector |
| Antigravity IDE | Unsupported | None | None | Unsupported | Unsupported | — | Select plan mode manually or use a complete terminal collector |

`tool-managed` means the harness's native plan posture owns that dimension; only
its safe default is accepted.
`preserved` means Crossby enforces the listed caller choices explicitly; an
unlisted approval policy is rejected before collection. Codex explicitly replaces
configured extra writable roots with `trusted_dirs`, including an empty list,
so ambient configuration cannot add unrequested directories.
Copilot reports `supports_plan_session=False` and rejects collection before
spawning, while its interactive native plan selector remains available.
Protocol and resumable collectors never invent an answer or auto-approve
implementation. A missing handler produces
`PlanInteractionRequiredError`, including when the caller's stdin is a TTY. A
caller that intentionally wants terminal input must explicitly pass the
exported `terminal_interaction_handler`. Final plan approval is represented
separately and an `APPROVED` response is refused by collectors where it would
transition into execution. Native option lists are parsed without discarding
malformed entries, and callback option IDs must match those exact choices;
explicit denied, cancelled, or skipped outcomes take precedence over stale
selections. Option-only permission callbacks reject free text before sending an
approval. `PlanInteraction.allow_other` preserves a native free-form-answer
affordance (including Codex `isOther`); callers must not return `answer` text
when it is false.

Permission interactions may include `interaction.operation`. The typed operation
separates authoritative `argv` from an authoritative `shell_expression`, and can
also carry its execution directory, permission targets, operation kind, and
native binding IDs. Missing fields stay missing: display prompts and labels are
never parsed into executable evidence. Consequently, a missing or ambiguous
operation cannot automatically match a callback-backed command policy. Compound
shell expressions also fail closed rather than being split on whitespace or
matched by string prefix.

Consumers that must decide before creating a future worktree can use the public
preflight helper (or the equivalent adapter method):

```python
from pathlib import Path

from crossby.ai_tools import (
    AbstractAITool,
    PlanCommandPolicy,
    PlanSessionRequest,
    preflight_plan_session,
)

future_worktree = Path.cwd() / ".future-plan-worktree"
request = PlanSessionRequest(
    prompt="Plan the change",
    working_dir=future_worktree,
    command_policy=PlanCommandPolicy(
        allowed_commands=("git status", "python:-m pytest:*"),
    ),
)
preflight = preflight_plan_session("codex", request, timeout_seconds=5)
print(preflight.detected_version, preflight.checked, preflight.deferred)

# Only after preflight succeeds does the consumer create/configure its worktree.
future_worktree.mkdir()
result = AbstractAITool.get("codex").run_plan_session(request)
```

Preflight validates complete-session capability, statically knowable request and
command-policy compatibility, and a bounded exact CLI version against the
adapter's published floor. It does not start a planning session or create files,
directories, or configuration; `timeout_seconds` must be positive and finite. Its
result explicitly lists what was checked and what remains deferred: filesystem
state, authentication, model availability, protocol negotiation, and artifact
collection. Runtime repeats static validation and version detection; callers must
not treat a prior result as an authorization token or assume model/effort
availability from static success.

The collected API is the automation surface:

```python
from pathlib import Path

from crossby.ai_tools import (
    AbstractAITool,
    PlanCommandPolicy,
    PlanInteractionKind,
    PlanInteractionOutcome,
    PlanInteractionRequiredError,
    PlanInteractionResponse,
    PlanSessionError,
    PlanSessionRequest,
)


def answer(interaction):
    if interaction.kind is PlanInteractionKind.PLAN_APPROVAL:
        return PlanInteractionResponse(outcome=PlanInteractionOutcome.DENIED)
    # A real integration should obtain this from its user or workflow.
    if interaction.options:
        return PlanInteractionResponse(
            outcome=PlanInteractionOutcome.ANSWERED,
            option_id=interaction.options[0].option_id,
        )
    if interaction.allow_other:
        return PlanInteractionResponse(
            outcome=PlanInteractionOutcome.ANSWERED,
            answer="Use the existing public API",
        )
    return PlanInteractionResponse(outcome=PlanInteractionOutcome.SKIPPED)


adapter = AbstractAITool.get("codex")
try:
    result = adapter.run_plan_session(
        PlanSessionRequest(
            prompt="Plan issue #176",
            working_dir=Path.cwd(),
            command_policy=PlanCommandPolicy(allowed_commands=("git status",)),
        ),
        answer,
    )
except PlanInteractionRequiredError as exc:
    print(f"Waiting for {exc.interaction.question_id}: {exc.interaction.prompt}")
except PlanSessionError as exc:
    print(f"Plan collection failed: {exc}")
else:
    Path("PLAN.md").write_text(result.plan, encoding="utf-8")
    print(result.session_id, result.artifact_source, result.artifact_id)
```

`result.usage` carries optional provider-reported token accounting. Individual
missing fields stay `None`, and reported zeros stay zero. Each collector uses
the accounting associated with its own native run.

| Tool | Source and accounting scope |
| --- | --- |
| Claude Code | Root assistant message usage from the exact fresh session launched with `--session-id`. The collector validates the session UUID and working directory, and counts each message ID once. Session persistence must be enabled. |
| Codex | The latest `thread/tokenUsage/updated` total for the fresh thread and bound planning turn, including updates received during cleanup. Repeated cumulative snapshots replace earlier ones. |
| Legacy Cursor | Headless: final successful print response `usage`, bound to the same fresh session as the completed native plan tool call. ACP: optional `session/prompt` response `usage`, when supplied. Context-window `usage_update.used` is occupancy and cannot supply spent-token counts. |
| Grok Build | Usage from `session/prompt` completion metadata, when present and bound to the planning session. |
| OpenCode | Assistant-message usage in the fresh session export, counted once per message ID across the planning steps. |
| Antigravity CLI | Final cumulative conversation snapshot from the print JSON envelope, including earlier exact-conversation question continuations. Never sum successive envelopes. |

Antigravity's result is a cumulative conversation snapshot, including earlier
resumed turns. Missing final fields stay unavailable; earlier fields are not
carried forward or added, and cache reads retain their native category. A final
zero remains zero. The final envelope must pass the existing conversation,
status and schema checks before any usage is returned.

A disposable native check on CLI 1.5.25 resumed the same conversation in two
separate print processes: totals rose from 14,215 to 19,054; output from 572 to
646; cache reads from 9,133 to 28,746. The final report already included the
first invocation. This matches the cumulative-envelope semantics documented in
[Antigravity headless mode](https://antigravity.google/docs/cli/headless/).
The question callback tests exercise multiple continuations with these native
counter shapes; the live probe used successful print turns, not a captured
`WAITING_FOR_INPUT` event. A later question request also returned `SUCCESS` on
this CLI, so no native waiting-event claim is made for that probe.

Claude's log and OpenCode's export may provide input, output, and cache-read
counts without a total. Crossby preserves those fields individually. Claude's
separate subagent transcripts are outside the root-session accounting.

Local checks on Cursor `2026.11.22-e9042b2`, repeated on December 3, 2026,
received a blocking `cursor/create_plan` request followed by `stopReason` and no
`usage`. Counts remain unavailable through the legacy Cursor ACP collector. The
collector accepts the optional ACP usage object when a server supplies it.
[Cursor support confirms the ACP omission](https://forum.cursor.com/t/cursor-agent-acp-never-reports-token-usage-over-acp-though-p-output-format-json-does/171923).

On legacy Cursor, select the headless collector to obtain print-mode usage:

```python
result = AbstractAITool.get("cursor").run_plan_session(
    PlanSessionRequest(
        prompt="Create a native implementation plan. Do not implement.",
        working_dir=Path.cwd(),
        model="composer-2.5",  # Must be available on your account.
        transport="headless_cli",
    )
)
print(result.plan, result.usage)
```

Omitting `transport` uses the adapter's default collector. Legacy Cursor advertises
`headless_cli` in `plan_mode.additional_transports`; preflight returns the selected
transport's capability and version floor. Other adapters reject unsupported
transport selections.

Legacy Cursor headless planning requires an explicit model. Effort is optional, and an
explicit effort must resolve exactly. The collector pipes the prompt on stdin,
uses a closed set of read/search and planning tools, and excludes edits, shell,
MCP, subagents, and mode switching. `--mode plan` alone does not prevent print-mode
edits. A successful plan tool call acknowledges creation of the plan; it grants
no implementation permission. Headless collection rejects callback handlers and
raises `PlanInteractionRequiredError` if Cursor asks a question, even if print
mode subsequently skips it. Use the default ACP collector for native questions
and final plan-outcome callbacks.

Live checks on the listed build returned a completed native plan plus token
counts through the public collector. A prompt requesting edits through shell,
MCP, or a subagent still returned only a plan and left the fixture README
unchanged. Project-level `stop` and `afterAgentResponse` hooks produced no records
in separate ACP probes, including with `--trust`.

Crossby returns Markdown and the available session, turn, item, conversation,
or path evidence. It does not impose WADE validation and does not require the
harness itself to create `PLAN.md`. `timeout_seconds` is one collector deadline
shared by the version probe, initial invocation, question continuations,
protocol waits, file-backed artifact collection, and subprocess-backed export.
Caller-visible timeout errors omit subprocess command arguments because those
arguments can contain prompts or continuation answers.
Callback-based collectors also bound the time spent waiting for the interaction
handler. Handlers run on daemon worker threads; timeout unwinds collection and
closes the native process, and a late callback result is never forwarded.
Python cannot forcibly stop caller code, so integrations must make external
input waits cancellable or independently bounded and must not assume callback
execution on the main thread. Claude's explicit native-terminal consent remains
unchanged.
Headless subprocess capture is also bounded to 8 MiB of stdout and 1 MiB of
stderr. Captured, interactive, and protocol POSIX children use isolated process
groups; cleanup kills remaining group members even if the server has already
exited. Worker joins are bounded, and cleanup never closes a pipe while a reader
or writer still holds its lock. Codex and legacy Cursor also require a zero process exit
after their successful protocol event before reporting success. Protocol writes
share the session deadline.
Each JSON-RPC frame is capped before queueing and an oversized frame terminates
the owned protocol group. OpenCode interrupts status/header parsing at the
absolute deadline and reads response bodies incrementally against that same
deadline; like Claude file-backed plan artifacts, bodies are capped at
8 MiB. Claude anchors POSIX artifact reads to a directory handle
opened before launch, validates file identity, and removes only empty run
directories after failure.
OpenCode selects the unique exported record matching the completed native message
ID. Earlier progress and clarification messages are not competing plan artifacts;
duplicate records of the completed message are rejected even when identical.
Caller-supplied artifact-location failures remain `PlanArtifactLocationError`
and are also caught by the collected API's `PlanSessionError` integration
boundary.

For activation-only CLI use, continue calling `adapter.launch(...,
plan_mode=True)` or `adapter.build_launch_command(..., plan_mode=True)` and
handle `PlanModeLaunchError`. Interactive planning composes with native approval
options listed below. Unsupported combinations fail before launch instead of
replacing Plan mode or silently downgrading. `--plan-output-dir <dir>` remains a
launch option only for Claude. The collected Claude API also accepts a
project-contained `plan_output_dir`, but creates a unique run-owned child
directory within it so a concurrent or newer artifact cannot be selected.
Existing callers that omit `command_policy` keep the prior collected-session
behavior. Ordinary `launch(..., allowed_commands=...)` also remains unchanged;
new collected-session consumers should use `PlanCommandPolicy`, inspect
`capabilities().plan_mode.command_policy_support`, and handle the exported
`PlanCommandPolicyUnsupportedError` instead of translating private flags or
writing persistent tool permissions.

When a Claude scene also narrows skills, Crossby combines `plansDirectory` and
the scene's `skillOverrides` into one `--settings` JSON source. Claude treats
repeated `--settings` occurrences as replacement, so emitting two would discard
the requested plan destination.

## Interactive planning and approvals

`crossby launch --tool <tool> --plan` opens the terminal UI in native Plan mode
on the CLIs below. The table lists the approval flags each backend can combine
with Plan mode.

| CLI | Native Plan selector | With Crossby `--yolo` | With Crossby `--auto` |
| --- | --- | --- | --- |
| Claude Code | `--permission-mode plan` | `--allow-dangerously-skip-permissions` | `--settings '{"useAutoModeDuringPlan":true}'` |
| Legacy Cursor | `--mode plan` | `--force` | `--auto-review` |
| Grok Build (`grok`) | `--permission-mode plan` | Unsupported | Unsupported |
| GitHub Copilot | `--plan` | `--yolo` | Unsupported |
| OpenCode | `--agent plan` | `--auto` | Unsupported |
| Antigravity CLI | `--mode plan` | `--dangerously-skip-permissions` | Unsupported |
| Codex CLI (POSIX) | Terminal `/plan`, then the task | `-a never` | `-a on-request -c approvals_reviewer='"auto_review"'` |

Verified startup builds include Claude 2.1.263, legacy Cursor 2026.09.02-c22c1a3,
Grok Build 2.0.9, Copilot 1.0.83, OpenCode 1.18.29, and Antigravity CLI 1.2.3.
Codex terminal startup requires 0.154.0 or newer. See the
[verification notes](codex-terminal-plan-verification.md) for the tested
layouts through 0.180.0. GUI activation remains unsupported.
`capabilities().plan_mode.supported_launch_approval_modes` declares the supported
combinations; collected-session approval policies are independent and unchanged.
These combinations are interactive-only (`initial_message`, not the builder's
headless `prompt`).

Claude's ordinary `--dangerously-skip-permissions` replaces Plan mode, so its
Plan launch uses `--allow-dangerously-skip-permissions`: the native interactive
CLI keeps Plan selected and makes bypass available during planning. Native
Plan instructions still guide the model; bypass is not filesystem confinement.
Claude's classifier requires an eligible account/model; native policy and any
`useAutoModeDuringPlan: false` setting can prevent classifier approval. Cursor's
classifier is likewise controlled by its native account and organization policy.
OpenCode calls its skip-approval flag `--auto`; Crossby maps it to `--yolo`,
not to Crossby's classifier-based `--auto`. Explicit native denials still apply.
Folder trust and plan/implementation decisions remain native user interactions.

Copilot additionally supports `--plan --accept-edits` through `--allow-tool write`,
subject to its Plan restrictions. Codex supports it through `-a on-request` with
its existing sandbox composition. Other CLIs reject that combination. In
particular, Claude and Antigravity use one selector for Plan and accept-edits;
Crossby never emits competing selectors. Multiple approval flags retain the
usual `yolo > auto > accept-edits` precedence while keeping Plan selected.

To exercise a real interactive session through the public API, using your
normal native authentication:

```bash
uv run python scripts/probe_native_plan.py --tool claude --approval yolo
uv run python scripts/probe_native_plan.py --tool cursor --model auto --approval yolo
```

The probe uses a temporary workspace and a read-only shell command, saves the
launch argv and terminal transcript, and reports whether the command's unique
output appeared. Inspect the native Plan/approval indicators and actual shell
call; token presence alone is not proof of execution. Exit normally without
approving implementation. See [verification notes](native-plan-launch-verification.md)
for the tested scope and remaining limits.

## Codex interactive Plan startup and events

Codex has no native `--plan` launch flag. Crossby opens the real Codex UI
in an inline terminal, submits `/plan` by itself, waits for its rendered Plan
indicator, and then submits the initial message. Long prompts use bracketed
paste after activation. The user then interacts with Codex normally, including
native questions and approvals. No conversation text is turned into a plan file
by this adapter.

This temporary adapter requires a POSIX terminal (macOS/Linux), Codex 0.154.0 or newer,
and the main Python thread. It rejects headless/detached launches and older
versions; newer versions are not pinned, because an unrecognized UI already fails
closed. Startup has a 120-second deadline; unexpected input, an unrecognized
screen, or early exit fails without resubmitting the task.

On Codex 0.180.0, wait for Crossby to send `/plan`. The empty prompt can
appear before Codex finishes loading. If the model row stays at `default`
and startup tips are disabled, select an explicit reasoning effort for the
planner or enable tips before trying again.

Before the composer opens, you can answer folder trust, login and version
update prompts in the terminal. If Codex offers an update, choose **Skip**
to continue with the current version. Crossby waits for your choice within
the startup deadline and sends no input to the menu. If you choose to update
and Codex exits, start a new session once the update finishes.

Startup messages must be ordinary nonblank text, at most
100,000 UTF-8 bytes, without terminal control characters (newline/tab allowed).
Paste confirmation must distinguish the task from the empty-composer label
`Ask Codex to do anything`. If a short task's visible first line is exactly that
label, the text-only handshake remains ambiguous unless Codex displays a native
pasted-content placeholder. Startup then fails within its deadline without
sending Enter, changing the message, or retrying it; continuation lines alone
do not resolve this adapter's first-line ambiguity.

Callers can pass `prompt=` as usual or own deferred delivery through the public
startup callback:

```python
from pathlib import Path
from crossby.ai_tools import (
    AbstractAITool, InteractiveLaunchEvent, InteractiveLaunchEventKind,
    InteractiveSession,
)

prompt = "Inspect this project and propose a plan."

def on_event(event: InteractiveLaunchEvent, session: InteractiveSession) -> None:
    if event.kind is InteractiveLaunchEventKind.PLAN_READY:
        session.send_message(prompt)

exit_code = AbstractAITool.get("codex").launch(
    Path.cwd(), plan_mode=True, on_event=on_event,
)
```

`capabilities().plan_mode.supports_ready_event` declares this optional API.
`PLAN_READY` allows exactly one synchronous `send_message()` call; omitting it
opens an empty Plan session. `MESSAGE_SUBMITTED` reports the observed start of
the first native Plan turn. These are Crossby startup events derived from the
terminal display, not Codex app-server events. Callbacks must return promptly
and must not read/write the terminal. They cannot be combined with `prompt=`;
subsequent conversation belongs to the native UI. `build_launch_command()`
returns a Python module wrapper for this mode, so executing the built command
performs the same startup handshake.

The app-server collected API remains available independently, with its existing
0.153.4 version floor and exact artifact binding. Terminal startup does not
promise a custom plan-file destination. Plan `--auto` uses Codex's native
`approvals_reviewer="auto_review"` setting; ordinary non-Plan auto behavior stays
as documented above. Plan effort is applied to Codex's separate
`plan_mode_reasoning_effort` setting as well as ordinary model effort.
