# Contributing to crossby

Thanks for your interest in contributing. This document is the maintainer/developer guide — architecture, conventions, and how to extend crossby safely. If you're looking for usage docs, see [README.md](README.md).

## Codex terminal startup

`ai_tools/codex_terminal.py` owns the temporary POSIX PTY startup adapter.
It observes Codex (0.154.0 or newer) screen state, submits `/plan`, and exposes typed
`PLAN_READY` / `MESSAGE_SUBMITTED` events through `ai_tools.interactive`.
Consumers own the initial task via the one-shot input port; native questions
and subsequent keyboard input remain in Codex. Keep only a version floor (no
exact-version allowlist; unrecognized screens already fail closed) and replace this adapter when a native pre-prompt Plan selector is verified.
Plan activation and task acknowledgement are separate startup boundaries. Once
activation is observed, a later redraw may omit the Plan footer. Confirm the
paste in the native composer and acknowledge the submitted turn from the native
working row beside the cleared composer, or directly beside the recognized
model/effort/directory footer when the composer is hidden. Task/body mentions of
interrupt are insufficient. Observe each completed synchronized redraw, rather than assuming
one PTY read contains one native frame. Retain the input guard until acknowledgement.
The empty-composer label cannot confirm a short paste, even if it matches the
task's first-line prefix. A visible first line identical to that label remains
ambiguous; fail closed within the existing deadline unless a native pasted-content
placeholder proves receipt. Preserve the task text and one-shot delivery.
For startup compatibility reviews, compare changed positive fixtures with their
base versions. Exercise the old supported layouts as well as new ones; passing
only the branch's rewritten fixtures does not establish compatibility.
Deterministic tests use nested PTYs and a fake CLI; live evidence is documented
in `docs/codex-terminal-plan-verification.md`. The separate app-server collector
retains its own `collector_verified_version` floor.

## Development Setup

Requires Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/ivanviragine/crossby
cd crossby
uv sync --extra dev
```

## Running Checks

| Command                | What it does                                 |
| ---------------------- | -------------------------------------------- |
| `./scripts/test.sh`    | Run the full test suite                      |
| `./scripts/check.sh`   | Lint (ruff) + type check (mypy strict)       |
| `./scripts/fmt.sh`     | Auto-format with ruff                        |
| `./scripts/check-all.sh` | Tests + lint + format check + type check  |

Run `./scripts/check-all.sh` before opening a PR.

To refresh the model catalog, follow the [update-models skill](.agents/skills/update-models/SKILL.md)
and run `uv run python scripts/probe_models.py` with network access and
signed-in CLIs. Codex discovery combines its local cache with published
guidance, so an older cache cannot hide a new release; Copilot discovery
combines the CLI command reference with the supported-models per-client matrix.
Google's retirement parser accepts HTML and Markdoc tables. Keep models that
are merely not returned, apply provider-confirmed retirements, and preserve the
existing exclusion of Claude models older than 4.6 (except Haiku 4.5).

`tomli-w` is a base dependency (required for Codex MCP sync), so a plain `uv sync` pulls in everything the test suite needs.

MCP discovery normalizes native Codex fields in `sync/mcp_codex.py` before model validation. Keep the reader matched to the Codex writer in `sync/mcp.py`: environment references must remain references, never resolved secrets. Codex `env` and `http_headers` values are literal, so a `${...}` literal cannot safely enter Crossby's interpolation-shaped canonical maps. Unrepresentable entries are excluded as a whole, with field-name-only diagnostics carried through `SyncData.mcp_warnings` to reports, including explicit `--to`, dry-run, and wizard paths; retain source precedence and ledger ownership rules.

`SyncData.mcp_sources` records each validated server's winning source. `sync/mcp_cursor.py` bridges the bounded Claude/Cursor environment-reference grammar; discovery normalizes Cursor before model validation and its writer renders native `${env:NAME}` syntax. `run_sync()` preflights per-target portability for explicit source and wizard paths: refuse unsupported Cursor rendering/reverse Codex shapes while retaining the conservative Codex/Cursor-source guard for Copilot and Antigravity CLI. Refused servers preserve target entries and ownership, without resolving values or changing Claude-to-Codex's existing fallback reports. Cursor's unrepresentable native fields remain in scene inventory. See the [reference audit and limits](docs/mcp-environment-references.md).

Explicit command validation is the separate environment-lookup boundary: `sync/validate.py` expands only supported Cursor `${env:NAME}` references once for `shutil.which`, keeps literal dollar forms and original diagnostic text, and warns when a reference is unset. Never reuse that lookup in discovery or writers.

Scenes use `discover_mcp_names()` to inventory native declarations independently of portable sync definitions. Unsupported Codex fields must never hide a server from launch or persistent scene restrictions. A strict launch config that would omit a selected native-only definition requests the existing persistent fallback instead of rendering a partial config.

## Wade execution defaults

The repository's `.wade.yml` selects Codex with `gpt-6.1-sol` and `high`
reasoning for every Wade AI phase and complexity tier. Explicit session flags
can override these defaults; external GitHub review services keep their own
model settings.

For autonomous backlog work, stop review/fix cycles when reviewers find no
impactful issues or only cosmetic nits. Allow up to 10 cycles across planning,
implementation, and PR feedback; if impactful findings remain at cycle 10,
allow at most 5 more, then report the remaining blockers. The configured
`done.max_review_passes: 10` is Wade's local implementation-review ceiling,
not an enforcement mechanism for the whole cross-phase budget. The session
owner tracks the total and may raise that local ceiling to 15 only for the
conditional extension. A timeout, missing review, or exhausted budget is not
a clean result and must not authorize merging unresolved impactful findings.

## Architecture

### Directory Layout

```
src/crossby/
├── cli/          # Typer commands (entry point: cli/main.py:cli_main)
├── services/    # High-level orchestrators (sync, launch, handoff)
├── ai_tools/     # Per-tool adapters (Claude, Copilot, Codex, Antigravity CLI, …)
├── sync/         # Sync writers — translate and write config per tool
├── subagents/    # Subagent format translation (canonical IR + parsers/emitters)
├── handoff/      # Session readers, summarizer, prompt loader, handoff writer
├── config/       # .crossby.yml loading and Pydantic models
├── models/       # Shared data models (AIToolID, capabilities, …)
├── data/         # Static model catalog and bundled prompt presets
├── ui/           # Rich/questionary UI components
├── web/          # Local browser UI (crossby ui) — HTTP + PTY broker
└── logging/      # structlog configuration
```

### Subagent format translation

Definition translation neither implies nor is implied by
[runtime subagent readiness](#runtime-subagent-readiness). Keep these contracts
independent when auditing a new adapter.

`src/crossby/subagents/` translates a single subagent definition between
Claude Code, Cursor, Copilot, and Codex.  The architecture is a
canonical intermediate representation (`SubagentIR`) with one parser and one
emitter per tool — no pairwise converters.  Tool-specific fields that don't
generalize live in `SubagentIR.extras` and are only re-emitted when the
target tool matches the original source.

Lossy translations surface as `ConversionWarning(severity=lossy|dropped)`
rather than silent drops — Cursor (no tool allowlist), Codex (only
`sandbox_mode`), and Copilot's required `description` are the main offenders.

Codex is the asymmetric case: its emitter returns a `CodexEmission`
containing both the agent `.toml` body and a `[agents.<name>]` fragment for
`~/.codex/config.toml`.  Orchestration features (`/fleet`, `/multitask`,
Codex `max_depth`) are out of scope and documented as not translatable.

CLI: `crossby agents convert --from <tool> --to <tool> <input>`.

### Request Flow

```
CLI command
  → service (e.g. run_sync)
    → AI tool adapter (AbstractAITool — auto-registered via __init_subclass__)
      → sync writer (AbstractSyncWriter, keyed by (tool_id, concern) in SyncRegistry)
```

### Key Concepts

- **`AIToolID`** (`models/ai.py`) — a `StrEnum`. Works as both an enum member and a string key.
- **`AbstractAITool`** (`ai_tools/base.py`) — every adapter subclasses this. Setting the `TOOL_ID` class variable auto-registers the adapter via `__init_subclass__` — no other file needs to change. Its launch contract keeps sandbox selection separate from autonomy: the keyword-only `sandbox` input is translated only when `supports_sandbox_toggle=True`; false-capability adapters retain their existing trusted-directory composition, including legacy `sandbox_config_args()` overrides. Ordinary automation uses the separate `AIToolCapabilities.headless` declaration and `run_headless_session()` managed boundary; its conservative default is unavailable and does not follow from the legacy `supports_headless` flag. Native planning has two fail-closed views: `supports_plan_mode` describes activation-only `launch()`, while `supports_plan_session` requires a native selector, collector transport, and exact binding for `run_plan_session()`. The latter performs one version probe, common request validation, and centralized result/provenance validation before returning Markdown. `preflight_plan_session()` shares the static request/capability/version boundary without requiring the prospective working directory to exist; runtime always repeats it. `AIToolCapabilities.plan_mode` declares these dimensions, including `command_policy_support`, independently; capability models forbid unknown fields so stale constructor keywords fail loudly instead of being ignored.
- **`SyncRegistry`** (`sync/base.py`) — maps `(tool_id, concern)` → writer instance. Populated in `sync/__init__.py`; `run_sync()` orchestrates matching writers and collects `SyncResult`s.
- **`SyncConcern`** — enumeration of what a writer handles: `RULES`, `AGENTS`, `SKILLS`, `PERMISSIONS`, `HOOKS`, `MCP`, `PLUGINS`. `PLUGINS` is detect-only — `run_sync()` injects findings via `sync/plugins.py` after the regular writer pass.
- **Canonical agent IR** lives in `subagents/` (PR #46): `SubagentIR` plus one parser and one emitter per tool. `sync.agents._sync_translate` / `CodexAgentsWriter` delegate to `subagents.api.convert` for cross-tool translation; `ConversionWarning`s with `severity=lossy|dropped` are turned into `<!-- crossby:manual-fix -->` blocks by `_ir_body_with_manual_fix` before emit so the lossy edge surfaces inside the artifact, not just on the terminal.
- **Canonical skill model** (`sync/agent_models.py`) — `SkillDefinition` is a tool-neutral dataclass plus `parse_markdown_skill` / `render_markdown_skill` / `translate_skill_for_target`. Skills use the same on-disk SKILL.md shape across every tool today, so the canonical layer exists only to attach manual-fix notes for fields the target tool doesn't honour (Claude `allowed-tools` on non-Claude targets).
- **Manual-fix block** (`sync/manual_fix.py`) — when a writer can't faithfully translate a source field, it embeds a stable `<!-- crossby:manual-fix:start --> ... <!-- crossby:manual-fix:end -->` block in the rendered file. The block survives markdown rendering, sits inside TOML multi-line strings without escaping, and is replaced 1:1 on re-runs (`strip_manual_fix_blocks` + `append_manual_fix_block` + `find_manual_fix_blocks`).
- **Cross-provider mappings** (`sync/translation.py`) — Claude↔Codex family table for `model`, family-aware `effort` bias, and `permissionMode` ↔ `sandbox_mode`. Used by both the agents writer and `crossby launch`'s `build_launch_command` for cross-provider model translation.
- **Pre-write inspection** (`sync/plan.py`, `sync/validate.py`) — `--plan` summarizes a dry-run by concern + manual-fix count; `--doctor` adds validation findings and a coarse `high`/`medium`/`low` readiness rating; `--validate-target` re-parses every synced file (TOML / JSON parseability, agent required fields, skill frontmatter, MCP `command` on PATH, instruction file size).
- **Persistent reports** (`sync/report.py`) — every real (non-dry-run) sync writes `.crossby/sync-report.md` with a portable `| Status | Item | Notes |` table. Statuses: `Added`, `Check before using`, `Not Added` — driven by `(action, file_path)` rather than message-substring matching.
- **`.crossby.yml`** is loaded by `config/loader.py` into Pydantic v2 models. **Sync does not depend on it** — it reads each tool's native config directly from standard paths. The config is consulted by `crossby launch` for defaults and by `crossby scene` for the `scenes:` definitions it activates.
- **Symlinks are always relative** (`os.path.relpath`, `config/linker.py`) so they survive repo moves.
- **Sync is idempotent** — re-running on already-linked files is a no-op. Translate writers hash-compare rendered output before deciding `created` / `updated` / `skipped`.

### Headless vs. interactive launches

`build_launch_command` takes two distinct prompt-related parameters:
- `prompt` — used for batch/headless invocations (one-shot runs, CI), gated by the tool's `headless_flag`.
- `initial_message` — used for interactive sessions, placed as the first positional arg before any flags.

Keep these separate when adding launch logic.

### Owned isolated launches

`scenes/worktree.py` freezes HEAD and validates source bundles and committed cwd
before allocation, resolving committed symlink chains without relying on lexical
normalization. Inspect effective last-value Git filter configuration and HEAD
attributes via `check-attr --source` before allocation; account for repository
info/global attributes, preserve the original index, and allow unused or locally
disabled drivers. Allocate with `worktree add --no-checkout`, establish ownership,
then recheck effective filters and hooks in that worktree before populating it.
Conditional includes can change configuration by Git directory or branch; the
original checkout alone cannot authorize population. Strip `GIT_ATTR_SOURCE`
from Git subprocesses and pin `attr.tree` during population to keep validation
and checkout on the same frozen tree, including conditional configuration.
Resolve hook paths through committed symlink components before checking their
mode in the unpopulated target; a filesystem existence check cannot do this.
Use literal Git pathspecs for filenames from HEAD or configuration, including
hook targets beginning with pathspec magic such as `:(literal)`. Refuse
case/Unicode-normalization aliases of committed link components and duplicate
link identities conservatively, so validation also holds on macOS filesystems.
Check hook aliases against all committed paths, including regular directories
and files. Git subprocess transport must preserve CR/LF and arbitrary filename
bytes; text-mode universal-newline conversion changes attribute query inputs.
Bulk Git operations have a finite 600-second deadline; metadata queries retain
30 seconds. Normalize reciprocal Gitlinks relative to their
containing directories, including after native relative-path repair.
Frozen explicit payloads include executable file modes. Ownership
lives outside the checkout in a private temporary
container and is repeated in Git's per-worktree directory. Cleanup must validate
both receipts, registration and reciprocal `.git` links before asking Git to
remove a disposable checkout; never fall back to recursive container deletion.
This shares Git metadata and is not a security sandbox. Do not copy dirty or
untracked project state, run setup hooks, commit, or push automatically.

`cli/launch.py` maps the cwd and scene root into the checkout, injects explicit
bundles into the same effective source used by projection (including safe
committed source symlinks), then reuses scene resolution and per-tool compilation.
Report recovered retained paths even when allocation never yields. An isolated
`SceneLaunchContext` skips shared `info/exclude` writes and global pruning;
Codex renders native `-c` overrides instead of a global profile. Its override
parser splits keys on literal dots without parsing TOML key quotes: use bare
paths for simple names, or one partial `mcp_servers` inline table for complex
names. Native config-read evidence and preservation checks are recorded in
[the isolated-launch audit](docs/isolated-scene-launches.md). Concern-scoped
persistent fallback is allowed only inside the owned checkout, and partial
activation errors prevent dispatch. Keep fatal `SceneLaunchInputError` behavior.
Pass the explicit `concerns` scope through activation to the engine's declaration,
projection and removal phases, and record only those concerns in persistent
state. `concerns=None` preserves ordinary persistent scene behavior; changing
only `ResolvedScene.configured_concerns` does not scope engine phases.

`utils/owned_launch.py` owns the subprocess group/tree through exit and
cancellation before checkout deletion. POSIX plain launches hand off and restore
the controlling terminal's foreground group. Transcript launches own the CLI's
PTY directly: BSD `script` puts the tool in another process group, so killing the
wrapper's group alone leaks descendants. Preserve actual redirected stdin and
EOF rather than replacing a pipe with an un-fed PTY. Observe the leader without
reaping it
until the last group signal, and retain the checkout on teardown failure. A
failed kqueue registration with ESRCH means the leader already exited; close the
unregistered watcher instead of blocking on it. Forward SIGWINCH to the owned
transcript PTY and restore the prior handler. Terminal Plan launches reuse their
existing managed PTY transport, which completes group teardown before returning;
regressions cover actual adapter dispatch and cancellation with descendants.
Keep BSD-only `kqueue` calls behind explicit platform narrowing as well as the
runtime `waitid` capability check. Validate `uv run mypy --platform linux
src/crossby/` when editing this fallback on macOS; native Mac typing alone misses
Linux's narrower standard-library stubs.
Regression tests use temporary Git repositories and local stub executables in
`test_scenes/test_worktree_launch.py`; never substitute live paid agent turns.

### Browser terminal (`crossby ui`)

`crossby/web/` serves a loopback page that runs one AI tool per pseudo-terminal.
Three pieces:

- **`utils/pty_runner.py`** — `PtySession`. The counterpart to
  `utils/process.py`: that module runs a child on *this* process's stdio, this
  one allocates a PTY so a caller with no terminal can host one. Three details
  carry the whole feature and are easy to regress:
  - `start_new_session=True` makes the child a session leader, but a session
    leader does **not** acquire a controlling terminal just by inheriting the
    slave as fd 0/1/2. `preexec_fn` issues `TIOCSCTTY` to close that gap.
    Without it `Ctrl-C` generates no `SIGINT` and `SIGWINCH` reaches nobody —
    and nothing else looks wrong, so a test asserts `/dev/tty` is openable in
    the child.
  - `TIOCSWINSZ` on the master both records the size and makes the kernel
    deliver `SIGWINCH`. A session that never sets it inherits 0x0.
  - Output is **bytes end to end**. A read boundary routinely splits a UTF-8
    sequence or an escape, so nothing decodes per chunk; the browser decodes.
- **`web/sessions.py`** — validates a request against the adapter's own
  `AIToolCapabilities` *before* spawning, then builds argv through
  `build_launch_command()`. A session runs in any directory at or below an
  allowed root (`--path` plus any `--allow-dir`), resolved and containment-checked
  before anything is spawned — the browser chooses within that boundary, never
  outside it.
- **`web/server.py`** — stdlib `ThreadingHTTPServer`. Output streams as
  base64 inside SSE frames, input and resize come back as POSTs. No new
  dependency, and no asyncio next to an otherwise synchronous codebase.

**One stream carries every session** (`MultiplexedStream`). This is not
premature generality: a browser allows roughly six HTTP/1.1 connections per
origin, and a stream per session spends one apiece. Measured, the sixth open
terminal exhausts the pool and stalls *every* other request — including the
POSTs carrying keystrokes, so typing silently stops working. One pump thread per
session feeds a shared queue; sessions opened while the stream is live arrive
through `SessionManager.add_listener`, and closing the stream detaches every
subscription, which also releases pumps parked on a quiet session. Do not
reintroduce per-session streams.

**Replay geometry is load-bearing** (frontend). Scrollback is a raw byte stream
containing absolute cursor-positioning escapes computed for the size the tool
was drawing at. A restored tab therefore constructs its `Terminal` with the
session's *server-reported* `cols`/`rows` and only refits once it is activated.
Replaying into xterm's 80x24 default silently puts the content off-screen — the
buffer ends up genuinely empty, which looks exactly like a lost session. For the
same reason, a session the page has not seen buffers its frames until
`GET /api/sessions/{id}` returns the real geometry.

**xterm does not paint into a hidden container** and does not repaint merely on
becoming visible, so `activate()` forces `term.refresh()`. Panes are hidden with
`visibility`, not `display: none`, so they keep their dimensions — which also
means a background pane still occupies layout, so `.panes` clips with
`overflow: hidden` (without it a background tab left at a larger geometry
stretched the page and produced a horizontal scrollbar).

**Terminal reports are filtered while the tty echoes** (`pty_runner.write`).
A tool enables focus reporting, the browser answers, and roughly a millisecond
later the tool turns the mode off again — which re-enables echo. The reply lands
after that flip and the kernel prints it as a literal `^[[I` / `^[[?1;2c`. A
local terminal answers in microseconds and wins the race; a browser never can,
so the fix belongs on the server: if the payload is *only* an emulator-generated
report (focus, device attributes, cursor position) and `termios.tcgetattr` on the
master says ECHO is on, drop it. The tool is not reading raw replies in that
window and re-queries once it is back in raw mode. Where termios cannot be read
through the master, `_echo_enabled()` returns `None` and nothing is filtered —
never guess, since the cost of a wrong guess is swallowed keystrokes.

**Scrollback is a cushion, not a transcript.** It is bounded, and a tool with an
idle animation (Codex: ~10.8 KB/s doing nothing) fills it with animation in
seconds, so a reattaching viewer must *force a redraw* — the page nudges the
terminal size, and the tool repaints from its own state. The trim also resumes
at the next ESC rather than an arbitrary byte, because cutting mid-sequence made
the replay open with a fragment rendered as garbage.

**Working directories are operator-bounded, not page-chosen.** A session may run
anywhere at or below `--path` or an `--allow-dir` root, and nowhere else.
`SessionManager.resolve_workdir` resolves the request first and only then checks
containment via `assert_within`, so a symlink pointing out of a root is refused
rather than followed; `browse()` applies the same check and withholds the parent
at a root, so the picker cannot be used to enumerate the filesystem. Relaxing
this to arbitrary paths would mean a leaked token buys the whole filesystem
rather than a known tree — keep the boundary.

**Tab shortcuts are bound twice on purpose.** `Cmd`/`Ctrl` + `1`-`9` is what
people expect, and `Cmd` is the only modifier macOS never delivers to a terminal
application — so it cannot collide with the tool's own keys. It is confirmed working in ordinary Chrome on macOS, but
some browsers claim it for their own tab strip and handle it in the browser
process where a page cannot intercept it (`preventDefault()` does nothing), so
`Cmd`/`Ctrl`+`Alt`+`1`-`9` is registered alongside as the always-available one.
Match on `event.code`, never `event.key`: with Option held, macOS reports
Option+1 as `¡`. Each terminal's `attachCustomKeyEventHandler` returns false for
these combinations so a tab switch cannot leak a digit into the running tool.

**Autonomy is one exclusive choice** (`Autonomy` in `web/sessions.py`), not
independent booleans: plan mode is exclusive and the rest have a fixed
precedence, exactly as `crossby launch` treats them. Modelling it as a ladder
makes the contradictory combinations unrepresentable. `build_launch_command`
runs the adapter's own plan-mode gate, whose `PlanModeLaunchError` is translated
into a 400 rather than escaping as a server error.

**Why this does not call `cli/launch.py`.** That function resolves
interactively, prints Rich markup and raises `typer.Exit` — none of which
survives a browser. Adapters, by contrast, import nothing from `crossby.ui`, so
the web layer talks to them directly. Richer launch behaviour (scenes,
profiles, transcripts) should arrive by **extracting that orchestration into
`services/`** returning result objects, the way `activate_scene()` already
returns a `SceneActivationOutcome` — not by calling the command function.

**Security invariants.** These are load-bearing; the server spawns AI tools with
filesystem access. Loopback binding only (`serve()` refuses anything else); a
`secrets` token on every **API** request compared with `compare_digest`; `Host`
validation (DNS rebinding); and `Origin` rejection (CSRF), enforced on the static
shell too. Static files resolve through `config/json_utils.assert_within`.
`tests/integration/test_web_server.py` drives a real socket for each of these;
keep it that way.

**The static shell is intentionally unauthenticated.** It was once covered by a
`SameSite=Strict` cookie, which failed in practice: cookies ignore the port, so
they outlive a restart and leak between concurrent servers, while every run mints
a fresh token. A reload from a bookmark, or a cached shell after a restart, then
401'd the stylesheet and script while the HTML still loaded — a blank broken page
with no explanation. The shell is vendored xterm.js, this project's own CSS/JS,
and a page that does nothing without a token; the thing worth guarding is the
API, and it still demands one. Do not reintroduce cookie auth. The index is
served `no-store` so a stale copy cannot mask a token change.

**Vendored frontend.** `data/ui/vendor/` holds xterm.js, committed rather than
fetched so `pip install crossby` yields a working offline UI with no npm and no
CDN dependency. `data/ui/vendor/README.md` records versions and the refresh
command.

**Backpressure is not drop-oldest.** The obvious policy for a slow subscriber —
discard its oldest pending chunk — is wrong here. Terminal output is a stateful
escape-sequence stream, so dropping bytes mid-sequence desynchronizes that
viewer's emulator permanently *and invisibly*. An overrun subscriber is cut with
`SubscriberDesyncError` instead; the server ends the SSE response without an
exit frame, `EventSource` reconnects on its own, and the fresh scrollback plus
the next repaint restores a correct screen. Preserve that property if you touch
`_offer`/`_broadcast`.

**No web test may need an AI tool installed.** CI runners have none, and a
developer machine usually does — so a test that spawns `claude`, or that asserts
on real argv or a detected tool version, passes locally and fails on CI. Six did
exactly that. Use the `stub_tool` fixture (patches `build_launch_command` to a
harmless local process) for anything that needs a live session, stub
`capabilities()` when asserting on what a tool supports, and assert on the flags
handed to the adapter rather than the argv it produces — turning flags into argv
is the adapter's contract, tested in its own suite. To check before pushing, run
the suite with the tools off `PATH`; `AbstractAITool.detect_installed()` should
return `[]`.

**Testing the terminal.** Unit tests drive a real child on a real PTY, because
the behaviours that matter (controlling terminal, SIGWINCH, signal-generated
exits) are invisible to mocks. Beyond that, the stack has been driven in a real
browser against real full-screen TUIs — `vim`, `top`, `less` — which is what
validates the parts a line-oriented stub cannot: alternate screen, modal input,
self-driven repaint, mouse reporting, and resize confirmed against the running
program's own `columns`/`lines`. A line-oriented fake binary proves the PTY and
the transport and nothing about TUI rendering; do not treat it as sufficient.
Interactive login flows for the real AI CLIs remain unverified.
### Native interactive Plan launch

`launch()` and `build_launch_command(initial_message=...)` retain the native
terminal UI. `PlanModeCapability.supported_launch_approval_modes` declares which
approval tiers coexist with Plan. `plan_approval_args()` handles native
combinations that differ from ordinary launch, such as Claude's bypass-available
flag and Plan-specific classifier setting. Keep the Plan selector independent
of approval precedence, reject unsupported combinations before launch, and do
not assume interactive approval semantics for headless or collected sessions.
Native permissions, account eligibility, folder trust, and explicit deny rules
remain authoritative. Do not emulate unavailable modes with prompt text or
terminal input. The reusable real-CLI probe is `scripts/probe_native_plan.py`.

### Managed ordinary headless sessions

`run_headless_session(request, interaction_handler, event_handler,
cancel_event=...)` is the ordinary automation boundary. It is independent from
interactive `launch()`, legacy prompt-to-command construction, and collected
Plan mode. An adapter integration must declare `AIToolCapabilities.headless`
truthfully and implement `_run_headless_session(request, version, context)`.
Do not advertise support merely because a CLI has a `--print`, `exec`, or
similar legacy headless flag.

The base class starts the absolute deadline before request validation, repeats
all preflight checks, performs one bounded version probe, and executes the
protected hook in an isolated worker so startup or collection cannot outlive
the request. Adapter code obtains every blocking budget from
`HeadlessRuntimeContext.remaining_seconds()`, emits only bounded normalized
events, resolves interactions through `context.interact()`, registers one
ordered cleanup sequence, and constructs the result through
`context.complete()`. Never put native frames, prompt/answer text, argv, or
command rendering in an event, warning, denial, or exception.

`UNATTENDED` questions fail and permissions deny without consulting parent
stdin. `BROKERED` callbacks and event callbacks run in daemon workers and are
bounded by the idle, interaction, and overall deadlines. A late answer is never
returned to the adapter. Handler exceptions are `HeadlessTransportError`s with
a safe partial snapshot. Cancellation and timeout call native abort once when
declared, then close input, terminate/kill the owned process group, reap the
direct child, and bound worker joins. Terminal-event evidence, native status,
exit status, and caller schema validation are reconciled before exactly one
terminal event is delivered.

Brokered profiles live in `HeadlessCapability.brokered`; the legacy flat fields
remain the unattended contract. Preflight and runtime use the selected profile,
including its version floor and interaction kinds. Protocol adapters use
`ProtocolSessionController` to register one cleanup chain, track live JSON-RPC
request IDs, and block late or duplicate replies. Antigravity uses
`ResumableManagedCLIController` to rotate continuation processes under the same
deadline and cleanup registration. Revalidate complete continuation argv with
the mapped answer and conversation ID before launching; callback text and native
option labels must satisfy both per-argument and aggregate platform limits.
Preserve exact native session, turn,
conversation, request, and option IDs. Derive executable command fields only
from native raw input; display text is never authority for command policy.
Collected-plan entry points retain their artifact checks and native plan-mode
selection. Codex and Cursor share app-server/ACP setup payload builders across
the two paths; Antigravity shares native question-to-continuation mapping.
Keep the ordinary brokered path free of plan mode and plan artifacts.
Exercise lifecycle invariants with real child processes and blocked pipes or
sockets, as in `test_brokered_transport_safety.py`; protocol mocks alone cannot
verify native deadlines, backpressure, or descendant cleanup. Check related
read/write/reply paths and every adapter that shares a helper when fixing a
permission, binding, resource-limit, or timeout defect. Permission option
display labels must never choose an implicit allow or deny decision.
The checked behavior and version floors are documented in
`docs/brokered-headless-verification.md`.

Claude's alternate transport requires the optional `claude-sdk` extra. Run
`uv run --extra claude-sdk pytest tests/unit/test_ai_tools/test_claude_sdk.py`
to exercise the actual SDK dispatcher against deterministic child JSONL
fixtures. Tests for missing/incompatible dependencies always run; SDK dispatch
tests skip when the extra is absent. CI installs all extras. Keep the SDK pin,
distribution/API gate, command builder and transport interface in agreement;
the upstream custom transport API is explicitly unstable.

The bridge captures native wire IDs before the SDK constructs callbacks,
because `ToolPermissionContext` exposes only the tool-use ID. Use the shared
optional `SessionOperation.native_input` for detached, bounded authoritative
tool arguments; it is handler-only evidence and must never enter events or
diagnostics. Forced runtime stops retain their timeout/cancellation status even
when a profile requires a native terminal event for normal completion.
Native transports can pass `request_cancel_event` to `interact()` or
`native_interaction_response()` to stop the bridge's wait when a request is
withdrawn without cancelling the session. `interact()` carries that signal through
its interaction-event observers as well as the interaction handler; `emit()`
accepts the same optional signal for request-bound notifications. The caller's
handler remains isolated in its daemon worker; a late answer cannot re-enter dispatch. `JsonRpcProcess.send`
accepts an optional `write_guard` which commits response rights inside the actual
writer, after send-lock/executor waits. Existing callers retain their prior
behavior. Claude synchronizes that guard with native withdrawal and closure.
`send()` also accepts an optional `before_stop` hook for a bounded native abort
attempt before cancellation or expiry forces a partial writer's process teardown.
The transport must bound that hook; hard kill/join still run if it raises. Claude
uses its existing once-owned interruption with a separate 0.2-second cleanup
budget for both ordinary and approval writes. Other callers retain their prior
stop behavior, and partial frames are never retried.

Copilot's alternate transport requires `copilot-sdk`, pinned to 1.0.21 and
runtime 1.0.97/protocol 3. Run `uv run --all-extras pytest
tests/unit/test_ai_tools/test_copilot_sdk.py` to exercise actual SDK
create/resume, incoming request dispatch, generated RPC decisions and native
event parsing against a deterministic Content-Length child. CI installs all
extras; keep the exact version/API gate and private per-instance seams aligned.
`ContentLengthJsonRpcProcess` extends the shared process boundary and retains
bounded framing, process-tree ownership, write commitment and abort-before-kill.
Its reads poll closure/current idle authority; executor cancellation alone
cannot wake a blocked physical reader or handler.

`HeadlessLaunchContext` carries resolved profile approvals and MCP exclusions;
unsupported transports reject it. Copilot adds rules with native session scope
and never replaces inherited denied rules, URLs or content exclusions. Preserve
raw permission/form input before generated DTO conversion, which can omit
unknown fields. SDK UI elicitation is a presentation dialect: suggestions are
not automatically JSON Schema constraints. Refuse URL/MCP/unknown form dialects
before calling the handler when their semantics cannot be represented safely.

Each `HeadlessCleanupHooks` operation receives a `HeadlessCleanupContext` with
its cleanup-stage deadline and cancellation signal. Hooks must use that budget
for blocking work and exit when cancelled; the runtime continues hard process
teardown after a bounded cooperative wait.

Use `ai_tools/session_process.py` for shared captured/JSON-RPC primitives. It is
the same live module as the historical `ai_tools/plan_process.py` path, keeping
existing Plan imports and safety-limit patches compatible. Carry the runtime's
absolute deadline and cancellation event into version probes, prompt writes,
protocol reads/writes, parsing, and final collection.

#### Restrictions, `require_blocked` and session environments

`HEADLESS_READ_ONLY_RESTRICTIONS` declares, per `RestrictionChannel`, what an
adapter's unattended read-only profile does, as `(state, native mechanism)`.
`headless_restrictions()` returns it only for an unattended read-only request
on a build at or above the read-only floor; every other session, and every
channel left out, is `UNKNOWN`. Claim `ENFORCED` only for a mechanism crossby
itself passes that holds whatever the user's configuration says (a closed tool
set, an OS sandbox, a session-only deny rule), verified live on the read-only
floor and recorded in `docs/unattended-headless-verification.md`. A native
default the user's settings can loosen is `UNKNOWN`, even when a probe saw it
block. `require_blocked` is checked in `_validate_headless_mode_version`, after
the version probe and before any spawn, so a requirement is always resolved
against the build that would run.

`HeadlessSessionRequest.environment` adds crossby's own `CROSSBY_*` markers to
one session's child process. Any other name is rejected, so a session can never
change which executable runs or how it loads (`PATH`, `NODE_OPTIONS`, loader
variables) and the version probe always describes the program that runs. Only
`HEADLESS_CLI` transports pass it on; others reject a nonempty environment at
validation. `run_managed_command(extra_env=...)` merges
`os.environ`, then the request's `environment`, then the adapter's own
`extra_env`, then `PWD`, so an adapter-owned variable such as `NO_COLOR` or
OpenCode's session config always wins. Never mutate `os.environ` to reach a
child: concurrent sessions in one process would see and undo each other's
values (`ask`/`converse` pass `CROSSBY_CONVERSE_DEPTH` this way).

#### Failure reasons

`HeadlessSessionResult.failure_reason` says why a failed, invalid or timed-out
session failed, when the tool said so recognizably. Adapters never expose
native error text; they hand it to `context.note_failure_evidence()` (text, an
HTTP status, or a reason detected structurally), and `run_managed_command`
already notes every run's stderr. `frame_streamer(failure_text_of=...)` notes
streamed error frames live, so a timeout during retries keeps the reason. The
runtime classifies once in `complete()` with `ai_tools/failure_reasons.py`,
and a recognized refusal with no output becomes `FAILED` rather than
`INVALID_OUTPUT`. Add a pattern only with a live capture recorded in
`docs/unattended-headless-verification.md#failure-reasons` (mark an inferred
one as such), and match each tool's wording only against that tool.

#### Persona folders

`OWNED_WORKSPACE_LAYOUT` on each adapter names the instruction file and
skills directory the tool reads from a plain folder, and the oldest build that
was verified on; declare it only with a live probe in a folder without Git
(see `docs/unattended-headless-verification.md#persona-folders`).
`services/workspaces.py` writes exactly the planned files with `O_EXCL` and
`O_NOFOLLOW`, never follows links in skill sources, and keeps ownership in the
returned manifest only: no receipt file goes into the folder, because the
agent would read it. Drift is any changed, missing or extra file, link or
directory. `cleanup` verifies first and removes only manifest files and the
directories they leave empty; never fall back to recursive deletion.

#### Project hooks

`ai_tools/hook_inspection.py` lists the project hook sources a tool would
load. `AbstractAITool._project_hooks_warning` runs after the version probe for
every read-only request whose resolved `hooks` restriction is not enforced, and
the session runs with that warning in its result's (or preflight's) `warnings`
unless `allow_project_hooks` is set. A caller that wants a refusal requires the
`hooks` channel blocked. `HeadlessProjectHooksError` is kept for compatibility
but no longer raised. Add a
source only with a sentinel probe recorded in
`docs/unattended-headless-verification.md#project-hooks`; an unparseable file
is reported, never treated as clear, and user-level files are not inspected.

#### The conversation journal

`services/journal.py` sequences `ConversationEvent`s under one lock, appends
each to `events.jsonl` with a flush before returning, and hands it to sinks on
a single dispatcher thread; a sink that raises is dropped and recorded in
`sink_errors`, never propagated. `run_conversation` emits from its own thread
and from the runtime event handler (content-free `turn.progress` only), so
`emit` must stay bounded. The transcript and `--continue` are built by
`result_from_journal`; a change to an event's fields needs that reader, the
table in `docs/ask.md` and `SCHEMA_VERSION` updated together. Continuing resumes the
recorded sessions and never replays: the next side gets only the message it
was owed.

#### Panels

`services/panel.py` is a separate engine from the two-party `converse`
(unifying them is a follow-up). Members are always read-only and resume their
own sessions; the lead keeps its folder's normal policy. `parse_dispatch` reads
only the lead's last non-blank line and never routes on member text. Replies
are committed and combined in roster order, whatever order they finished in.
The notice wording (`PANEL_NOTICE`, version `PANEL_NOTICE_VERSION`) is
documented in `docs/panels.md`; change both together. The same holds for the notice an
agent member's first message starts with (`MEMBER_NOTICE`,
`MEMBER_NOTICE_VERSION`); a member is never told its @id any other way.

`crossby panel`'s terminal output lives in `cli/panel_view.py`: `PanelView` is
an event sink, so everything it shows comes from journal events, never from the
engine directly. It runs on the journal's dispatcher thread; the live line's
`__rich__` reads only the current `_Activity` (replaced whole, never mutated)
and never takes the view's lock, because stopping the live display joins rich's
refresh thread. A human seat takes `PanelView.hold()` while the person types, so
nothing is drawn over their input, and waits for `wait_announced` before
prompting, so the messages it answers are already on screen.

#### The public API (`crossby.api`)

`src/crossby/api.py` is the only supported library surface besides the
`crossby.ai_tools` exports; it re-exports from `services/ask.py`. Before 1.0 a
change to an exported name or signature needs a migration note in the release
notes. Bump `SCHEMA_VERSION` when a serialized `AskResult` or `PreflightReport`
changes shape, and `ENVELOPE_VERSION` when the instructions envelope's text
changes; `docs/python-api.md` documents the envelope word for word. Public API tests
(`tests/unit/test_services/test_ask.py`) import the product's use case from
`crossby.api` only.

#### The shared unattended CLI transport

Every terminal adapter runs its native non-interactive CLI through
`ai_tools/headless_cli.py`, never its own `subprocess` call. `run_managed_command`
owns one child process group, gives the child a stdin pipe it closes right after
delivering the prompt (or `/dev/null` when there is nothing to deliver), registers
the cleanup sequence *before* the first blocking read, and takes every wait
budget from `context.remaining_seconds()`.

Its `on_stdout_lines` callback is what makes a streaming transport observable.
Native lines are handed to the adapter from the same thread that is waiting on
the child, so provenance is recorded and the idle deadline refreshes while the
run is still in flight — and a timed-out session still returns the session,
thread, or conversation ID it had already seen. `frame_streamer` builds that
callback from a `kind_of`/`provenance_of` pair; only a verified frame *kind*
refreshes the idle deadline and emits a content-free progress event. Unknown
JSON frames remain available to terminal parsing but cannot keep a stalled
process alive, and native frame content is never exposed (Cursor's `user` frame
and agy's `text_delta` are the proof).

`complete_session` then renders the terminal result in the caller's requested
shape: a `response_schema` selects the native structured output for the runtime
to validate, `TEXT` returns the final response text, and `JSON`/`JSONL` return
the native object that carried it. An adapter that cannot honor a schema must
reject it in `_validate_headless_requirements` so the request fails before
version probing or spawn.

Capability declarations are evidence, not aspiration. `verified_version` is the
exact build the flags and envelope were checked against and becomes the runtime
floor, and `successful_native_statuses` may only be declared when *every*
supported native output carries that status. Each fixture's exact provenance is
recorded in `docs/unattended-headless-verification.md`: live captures,
documented Codex success events, or a synthetic Antigravity waiting state. When
a CLI changes its envelope, update the fixture and the verified version
together.

### Collected native plan sessions

`run_plan_session(PlanSessionRequest, interaction_handler)` is the integration
boundary for automation. Do not change `launch()` to return an artifact: its
exit-code behavior is public and intentionally remains suitable for human
interactive sessions. A complete collector must:

1. Activate the documented native mode before the first planning turn. Prompt
   prefixes and slash-command text are never selectors.
2. Declare collector activation, transport, artifact source, exact binding,
   interaction support, sandbox/approval behavior, the exact
   `supported_approval_policies`, and truthful `command_policy_support` plus
   detail in `PlanModeCapability`. If any requested policy cannot be preserved,
   reject it before process creation. A legacy launch flag builder or persistent
   project allowlist does not prove collected-session support.
3. Bind collection to an identifier or isolated location created or returned by
   that invocation. Never inspect a global "latest" plan/session, call an
   ID-less export, use prefix/name matching, or scrape a harness's private
   storage as a fallback.
4. Surface native questions through `PlanInteractionHandler`, preserving native
   question and option IDs plus the native multi-select and free-form-answer
   capabilities. For permission events, attach a `PlanOperation` containing only
   authoritative provider fields: distinguish `argv` from `shell_expression`,
   preserve the execution directory, targets, operation kind, and binding IDs,
   and leave unavailable evidence unset. Never parse display prose into command
   evidence. Model final plan approval as
   `PlanInteractionKind.PLAN_APPROVAL`; collection must never translate it into
   permission to implement. Never infer interactive consent from a TTY: callers
   must explicitly pass `terminal_interaction_handler` when terminal input is
   intentional.
5. Return `PlanSessionResult` with non-blank Markdown, the exact text from the
   single version probe, native-mode evidence, and all available binding IDs.
   Missing, duplicate, malformed, cross-session, non-zero-exit, timeout, and EOF
   cases use the typed errors in `ai_tools/plan_mode.py`.
6. Apply one request-wide deadline to the version probe, initial invocation,
   every protocol read/write or continuation wait, file-backed artifact
   collection, and any subprocess-backed export.
   Always terminate protocol children, isolate captured, interactive, and protocol
   POSIX subprocesses in run-owned process groups, hard-limit captured
   stdout/stderr, redact/truncate diagnostics, and remove only run-owned temporary
   artifacts. Capture-worker joins share the request deadline on every platform;
   on POSIX, a deadline or output overflow must also terminate descendants
   retaining inherited pipes, including when their parent already exited.
   Claude retains successful and partial artifacts and removes only empty UUID
   directories after failure. Catch `subprocess.TimeoutExpired` before
   broader subprocess failures and never stringify it: its command field may
   contain a prompt or continuation answer.

The public preflight boundary validates complete-session capability, the
statically knowable request/policy combination, and a bounded exact CLI version.
Put adapter-only static requirements in
`_validate_collected_plan_requirements()` so preflight can reject them without a
dummy worktree. Do not perform authentication, provider/model discovery,
protocol negotiation, or configuration/artifact writes there. A successful
`PlanSessionPreflight` must continue to report those runtime checks as deferred;
never cache it as authority or skip runtime validation.

`PlanCommandPolicy` accepts only the portable simple-command subset implemented
in `ai_tools/plan_policy.py`: exact commands or one trailing argument wildcard.
Native implementations must scope rules to the new session/invocation and leave
project/global permission files untouched. Callback implementations may approve
only authoritative command operations, only inside the request's working or
trusted directories, only without extra permission targets, and only with a
native one-operation approval. Missing metadata, compound shell syntax, unknown
operation kinds, and unmatched commands stay on the requested approval-policy
path. Command policy never substitutes for sandbox, network, directory trust,
or final plan approval.

Use the stdlib helpers in `ai_tools/plan_process.py` for captured subprocesses,
strict JSONL, versioned line-delimited JSON-RPC, and Codex app-server's separate
headerless JSONL dialect. Captured CLI stdout and stderr have hard byte limits;
protocol stdout has a per-frame cap and a fixed-size queue so a child that keeps
emitting while an interaction callback runs receives pipe backpressure instead
of growing parent-process memory without limit. Protocol stderr is consumed in
bounded chunks and retained only as a tail; a frame overflow terminates the
owned process group. Bound protocol writes too: a server that stops reading
stdin must not trap collection past its deadline. Close stream wrappers only
after their worker threads stop. Read file-backed plan artifacts through the
bounded helper before UTF-8 decoding; check regular-file identity and reject
symlinks/replacements. Claude holds a POSIX directory descriptor from before
launch and reads relative to it so path replacement cannot redirect collection.
Keep progress/transcript parsing out of artifact parsers: only
the adapter's declared authoritative event, export, structured field, or
isolated path may become `result.plan`.

The common session boundary runs callback-based interaction handlers in daemon
workers and waits only until the original request deadline. Never resume the
native session from that worker: only the collecting thread may forward a
timely response. A timeout must unwind the adapter's cleanup even while caller
code remains blocked. Python cannot cancel such code, so caller-owned waits
must support cancellation or their own timeout; callbacks need not run on the
main thread. Keep Claude's terminal-handler identity check intact, since its
actual interactive process is bounded separately.
Claude's collected-session command policy reuses its per-invocation
`--allowedTools` translation and adds `--setting-sources ""` to exclude user,
project, and local settings allowlists. It must not invoke the persistent
permission writer. This extra isolation is policy-only; omitted-policy command
construction remains byte-for-byte compatible.

Lifecycle completion is adapter-specific and must be explicit. Codex waits for
the matching successful `turn/completed`, rejects a second completed plan item,
then acknowledges `thread/backgroundTerminals/clean` and requires app-server to
exit zero before returning. Cursor likewise configures and verifies the requested
model, thought level, and thinking/fast state through ACP and requires a zero
protocol-process exit. Codex must always send the complete
`sandbox_workspace_write.writable_roots` list, including `[]` when no extra roots
were requested: omission lets app-server retain ambient configuration roots.
Codex collected-session command policy is callback-backed: match only a
documented command-approval payload with a simple authoritative shell expression,
an absolute in-scope `cwd`, no additional targets, and an advertised `accept`
decision. Respond with `accept` (once), never `acceptForSession`; unmatched or
ambiguous operations continue through `on-request` or `never` normally. Preserve
representable string `availableDecisions` IDs in callback interactions when
app-server provides them; reject the whole approval request if it also advertises
a structured choice whose required payload cannot be represented.

Copilot supports interactive native `--plan` activation only. CLI 1.0.83's
`--prompt` transport does not expose `ask_user` to the model, so the collected
API fails before spawning. A future collector must verify a real native question
→ callback → continuation → plan flow before declaring support. Local-provider
runs of 1.0.83 emit `result.sessionId` and integer `exitCode` (not
`status="completed"`), and Markdown shares start with `# Copilot CLI Session`
and a quoted `> - **Session ID:**` metadata line. Do not revive the prior
synthetic event/share fixtures or infer question support from a tool allowlist.

OpenCode uses `opencode serve` on a fresh loopback port with a run-owned password,
then creates one native session and selects `agent="plan"` in `prompt_async`.
An explicit command policy is supplied in that session's `permission` ruleset:
put a `bash` catch-all `ask` rule first and the narrow `allow` rules after it,
because OpenCode resolves the last matching rule. Do not write `opencode.json`
or reuse the ordinary launch allowlist path.
The verified `run --format json` command disables questions and cannot implement
the interaction contract. The native question API preserves `multiple` and
returns selected labels as arrays; batched question IDs use the native request ID
plus the question index. Inspect the originating tool call to distinguish
`plan_exit` from an ordinary question, and never approve a switch to building.
After a successful terminal plan message, export only that exact session and
require the exported artifact to match the terminal message ID. Progress before
a clarification/tool call may create several assistant messages. Select the
unique export record with the completed message ID; reject
duplicate records for that ID, not earlier plan-agent prose. Native API calls,
question handling, and export share one deadline. HTTP response bodies are bounded
and read incrementally with that deadline recomputed before each receive; a
deadline timer interrupts status/header parsing that trickles data indefinitely.
Pending question and permission batches reject duplicate request IDs before any
interaction callback runs.

For explicit OpenCode effort, validate the selected model's advertised variants
from `GET /provider` before creating the session or submitting the prompt.
The adapter-wide `low`/`medium`/`high` list is not a model-specific guarantee:
OpenCode silently ignores unavailable variants. Resolve the model from the
request, then the native plan agent (`GET /agent`), then configured default
(`GET /config`), and pin that validated model in the prompt. If no public
configured default exists, reject with explicit-model remediation instead of
scraping recent-model state or choosing an arbitrary provider. No-effort
requests retain native default behavior.

Every complete collector needs sanitized captures from its verified release
under `tests/fixtures/plan_sessions/`, preserving real framing, metadata, and
status casing, plus contract tests covering success, malformed output,
missing/duplicate artifacts, mismatched identifiers,
interaction-required behavior, process cleanup, and independent sandbox and
approval choices. Seed decoy sessions/files to prove exact binding. Tests for an
unknown or below-floor version must assert that no adapter process was created
after the version-probe subprocess.

Treat recognized interaction envelopes as protocol data: required identifiers,
prompts, booleans, and every native option must retain their documented types and
shape. Reject duplicate question IDs before invoking callbacks. Do not silently
drop malformed options, and validate every callback selection against the native
option IDs before resuming or responding. Preserve a native free-form affordance
as `PlanInteraction.allow_other`, and reject answer text when it is false.
This also applies to permission callbacks: reject text on an `ANSWERED` or
`APPROVED` response before sending approval, while keeping explicit denial and
cancellation precedence over stale response fields.

When an upstream protocol changes, capture a sanitized fixture from the new
release, update the parser and positive/negative tests, then raise
`verified_version` to the oldest release whose exact shape the adapter supports.
Do not lower or bypass the runtime gate merely because a similarly named CLI
flag exists in an older build. Record the newly verified selector and protocol
shape in the support matrix in `docs/plan-mode.md`.

Authenticated smoke tests are opt-in because they use the developer's normal
CLI credentials and can consume paid model tokens. Authenticate each selected
harness first (and configure an OpenCode provider/model), then run only the
tools you intend to exercise in disposable temporary repositories:

```bash
CROSSBY_PLAN_SMOKE_TOOLS=codex,cursor \
CROSSBY_PLAN_SMOKE_ANSWER="Use the existing public API" \
  uv run pytest -s tests/integration/test_plan_sessions_smoke.py
```

The answer variable is needed only when a harness asks an open-ended informational
planning question. For option-based questions, the smoke handler selects the first
emitted native option; final plan and permission requests are denied.
Never enable these tests in the default or unauthenticated CI suite.
To exercise Claude's real per-invocation command policy, select Claude alone and
set a canonical pattern; `-s` records the exact detected CLI version:

```bash
CROSSBY_PLAN_SMOKE_TOOLS=claude \
CROSSBY_PLAN_SMOKE_ALLOWED_COMMANDS="git status" \
  uv run pytest -s tests/integration/test_plan_sessions_smoke.py
```

OpenCode also has a deterministic native test that uses a local model stub and
isolated configuration/data directories, without credentials or paid calls:

```bash
CROSSBY_OPENCODE_LOCAL_SMOKE=1 \
  uv run pytest tests/integration/test_opencode_plan_http.py
```

It requires the verified OpenCode binary and exercises a real native multi-select
question with preceding progress text, its reply, and exact-session export. It
also checks supported and disabled effort variants for explicit, default, and
plan-agent models, including the actual local model request options and a native
session-scoped command policy. The current fixture was exercised with OpenCode
1.18.29; it performs real local protocol/model work, not a mocked adapter run.

Codex also has a local policy test with isolated configuration. It checks the
actual app-server sandbox response and stops before any model inference:

```bash
CROSSBY_CODEX_LOCAL_SMOKE=1 \
  uv run pytest tests/integration/test_codex_plan_policy.py
```

The current no-inference check was exercised with Codex CLI 0.154.0 and includes
a public callback-backed command policy. It validates real app-server request
compatibility and sandbox metadata; command matching itself remains deterministic
unit coverage because this smoke deliberately stops before a model turn. Claude
command construction is likewise unit-tested; the authenticated command above is
the opt-in real harness check and must not be reported as run unless it actually
was.

## Adding a New AI Tool

The adapter pattern is designed so adding a tool is a single-file change.

1. Add the tool ID to `AIToolID` in `src/crossby/models/ai.py`.
2. Create `src/crossby/ai_tools/<tool>.py` subclassing `AbstractAITool`:
   - Set `TOOL_ID = AIToolID.<TOOL>` (this auto-registers the adapter).
   - Implement `capabilities()` returning an `AIToolCapabilities` with at minimum `binary`, `display_name`, `model_flag`, and applicable `supports_*` booleans. Declare `plan_mode=PlanModeCapability(...)` explicitly: use `CLI_ARGUMENT` only when a native selector is verified before the first turn, provide the oldest parseable `verified_version` Crossby supports as its conservative runtime floor, and otherwise use `UNSUPPORTED` with actionable remediation.
   - Override the optional hooks that apply — e.g. `yolo_args()`, `effort_args()`,
     `trusted_dirs_args()`, `normalize_model_format()`, `resolve_effort_model()`, and
     `initial_message_args()`. A tool that can explicitly enable and disable its sandbox
     declares `supports_sandbox_toggle=True` and overrides `sandbox_config_args()`;
     Codex owns sandbox mode, writable roots, and network composition there, while Cursor
     maps directly to `--sandbox enabled|disabled`. Do not infer approval flags from this
     hook. Adapters without the capability may retain a pre-toggle
     `build_launch_command()` override: `launch()` does not forward `sandbox` to it.
   - If activation-only native plan mode is supported, override
     `plan_mode_args()` with the real selector. Never synthesize a slash-command
     prompt. For complete collection, also declare the collector fields and
     override `_run_plan_session()` according to the obligations above. The
     shared validators compare the installed `--version` result with
     `verified_version`, so add old/unknown-version no-spawn tests alongside
     command-composition coverage. Add prospective-directory preflight tests,
     declare command-policy support or rejection explicitly, describe artifact
     provenance truthfully, and reject `plan_output_dir` when the requested
     location cannot be guaranteed.
3. If the tool should participate in `crossby sync`, add writers under `src/crossby/sync/<concern>.py` for each concern it supports (see below) and register them in `sync/__init__.py`.
4. If the tool should be a handoff **source**, override `locate_sessions()` and `read_session()` in the adapter.
5. Add static model entries to `src/crossby/data/` if the tool has a known model catalog.
6. Add tests under `tests/` — unit tests for the adapter, and integration tests for any sync writers.

Adapters are imported via `src/crossby/ai_tools/__init__.py`. Make sure to add your import there so `__init_subclass__` runs.

## Adding a New Sync Writer

Sync writers live in `src/crossby/sync/<concern>.py` and subclass `AbstractSyncWriter` (see `sync/base.py`). Each writer:

1. Sets `tool_id: AIToolID` and `concern: SyncConcern`.
2. Implements `sync(data, project_root, *, dry_run, force) -> SyncResult`.
3. Must be idempotent — re-running on unchanged state should return `action="skipped"` (with `file_path` set when the artifact is already in place; `file_path=None` means "nothing was synced for this concern", which the report renderer maps to `Not Added`).
4. Must respect `dry_run` — compute the intended change but make no filesystem writes.
5. On write conflicts, honor `force` (backup + overwrite) vs. raising.
6. If it **overwrites an entire physical artifact** (rules/agents/skills), set `_owns_whole_file = True`. When two such writers share one target path (Codex and Antigravity CLI both own `AGENTS.md` and `.agents/skills/`), `run_sync` groups them by canonical path and lets a single deterministic winner — the first registered — write it; the rest report `skipped` with `message="covered by <winner>"`. **Merge writers** (permissions/MCP/hooks) that co-write a shared file by key (`.claude/settings.json`, `.codex/config.toml`) must leave `_owns_whole_file` at its default `False` so their `target_path()` returns `None` and they are never collapsed.
7. **Must route every filesystem mutation through `sync/safe_write.py`.** All writes/mkdirs/symlinks/deletes/copies/chmods go through the one containment primitive (`safe_write_bytes`/`_text`, `safe_mkdir`, `safe_symlink`, `safe_unlink`, `safe_rmtree`, `safe_copy`, `safe_chmod`), each taking an explicit **scope** — `ProjectScope(project_root)` (default) or `ExternalScope(approved_root)` (the one deliberate off-project write, Cursor `global`-scope permissions). A symlinked **ancestor** between the scope root and the target is refused unconditionally; the **leaf** is governed by a policy: `"refuse"` for shared *merge* config files (rejected *before* the file is read/parsed), `"replace"` for crossby-*owned* whole-file artifacts (the link is replaced in place via `os.replace`, never read through or resolved). Each op returns a would-change bool so `dry_run` reporting aggregates every mutation kind. In practice:
   - **Whole-file writers** (rules/agents/skills): route owned-artifact writes through `file_utils.write_if_different` / `mirror_tree` / `write_managed_marker` (all now take keyword-only `project_root`) or `safe_write_text(ProjectScope(project_root), target, text, leaf_policy="replace")`. `self.contained_or_error(project_root, target)` still refuses a symlinked ancestor up front.
   - **Merge writers** (permissions/MCP/hooks): call `self.merge_target_or_error(project_root, target)` — ancestor **and** leaf-symlink refusal, before the read-modify-write reads the file. Multi-file merge writers (Claude MCP → `.mcp.json` + `.claude/settings.json`; Codex hooks → `.codex/hooks.json` + `.codex/config.toml`) call `self.preflight(project_root, *targets)` so a refused secondary leaves no partial primary write.
   - **Direct invocation** (bypassing `run_sync`'s try/except — e.g. the write-safety matrix) still yields an `error` row because `AbstractSyncWriter.safe_sync()` converts a `SyncContainmentError` into one. Post-writer side effects (`.gitignore`, ledger, report) are guarded too and surface containment failures as `error`/fail-closed rather than escaped exceptions. **Do not** reuse `config/safe_write.py` — it intentionally *follows* symlinks for `.crossby.yml` (the opposite trust boundary). Every registered writer must have a spec in `tests/unit/test_sync/test_write_safety_matrix.py` (a meta-assertion fails otherwise).

Register the instance in `src/crossby/sync/__init__.py` alongside the other writers. `SyncRegistry` enforces uniqueness by `(tool_id, concern)`. Registration order is the documented ownership precedence for shared whole-file targets (Codex is registered before Antigravity CLI).

### Revocation and the ownership ledger

crossby's sync is **additive by default but revocable**: it can take back an entry it wrote earlier (e.g. after `sync --from A` then `sync --from B`, a target reflects B's hooks/permissions, not the union of both). The mechanism is a provenance ledger (`sync/ownership.py` → `.crossby/owned.json`) that records what crossby wrote per `(tool_id, concern)` — hook `(event, command)` pairs, canonical permission patterns, and MCP server names — plus the exact physical-path baselines needed to revert PROJECT scene mechanisms.

The load-bearing rule when adding removal to a writer:

- **Writers must never infer "absent from `data` ⇒ remove".** Revocation is computed **only** in `run_sync()` as `ledger_owned − current_set` and handed to the writer through an explicit, default-empty field on `SyncData` (`hooks_remove`, `permissions_remove`, `mcp_remove`). A writer that inferred removal from its own `data` would be catastrophic: `config/claude_allowlist.configure_plan_hooks` and the Cursor/Copilot equivalents call writers directly with a single-hook `SyncData` on every plan-mode/worktree session setup, and would wipe every other hook in the file.
- **Ownership is what crossby *wrote*, not what matched the source.** Each writer reports the identities it created **fresh** this run via `SyncResult.created` (an entry it appended, a permission/server it added — never one already present). `run_sync()` records `new_owned = (ledger_owned ∩ current) ∪ created`. This is what keeps a hand-authored entry that merely shares a `(event, command)` / pattern / server-name with the source from being claimed — and thereby later narrowed or revoked — by crossby.
- `run_sync()` records new ownership **only** for writers that did not return `error` — an error leaves the ledger untouched so the next run retries cleanly.
- Hook and permission readers distinguish absent input (`None` / empty data) from a present unreadable or invalid JSON source (`SourceReadError`). Discovery can collect per-source diagnostics, and `build_sync_data()` carries them in `SyncData.source_errors`; `run_sync()` refuses every writer for an affected concern before computing revocations or changing ownership. The wizard carries scan errors into the same gate, including when no valid data or ownership exists. Partial multi-source results never authorize that concern's writes; unrelated concerns retain continue-on-error behavior. `discover_hooks()` always validates supported nested identity, scope, and protection fields before using the result as deletion authority. Low-level hook extractors retain a permissive mode for non-destructive extraction; callers must use discovery or `validate=True` when the output can drive revocation. Unknown events, non-command native handler types, and unused optional metadata are not schema errors; effective supported fields cannot be silently skipped. Active source failures also produce a concern-level error when target/writer filtering leaves no matching writer, so inspection cannot report high readiness from an empty result.
- The ledger is **gitignored** (via `gitignore_utils.update_managed_block`) and therefore **per-machine**: a fresh clone starts with an empty ledger and can only *add* until it catches up with what is already on disk — it never revokes an entry it has no record of writing. A truly missing `owned.json` degrades to "own nothing". A malformed ledger is never overwritten: ordinary sync refuses hooks, permissions, and MCP writers before mutation because their ownership could not be persisted, while unrelated whole-artifact writers may still run. Post-writer persistence remains best-effort: an `OSError` while saving a previously valid ledger or updating `.gitignore` is surfaced in result rows without discarding the writes that already succeeded.
- **Scene mutate/revert operations fail *closed* on missing or corrupt recovery authority.** `load_ledger_checked()` marks an existing ledger corrupt when it is a symlink, directory, unparseable/non-object JSON, or contains malformed `scene` or `scene_paths` restore provenance. The `scene_paths` section accepts only registered project-relative targets and exact sibling `.bak[2…]` paths. Each descriptor records true absence, a literal symlink target, a deliberately unchanged canonical source, or a real directory's allocated backup. Directory descriptors also persist the captured device/inode and a pending/completed displacement phase, so a retry can authenticate the exact directory on either side of an interrupted rename and never adopt recreated managed output as the baseline. `use`, `clear`, and their `--plan` paths validate ancestors and descriptors before inspecting or mutating targets; legacy PROJECT output without exact provenance requires manual recovery.
- MCP is narrower than hooks/permissions: it does **not** auto-revoke a server merely absent from the source. Discovery separates native inventory, portable connection data, and activation. `SyncData.mcp_disabled` carries valid native disables even for nonportable configurations; `mcp_remove` bounds deletion by target ownership and excludes the winning native source itself. Successful writers release ownership only for authorized removals. A same-named server a human wrote is never deleted. Hooks and permissions do revoke-on-absence.
- MCP activation readers validate native booleans and sidecar lists without resolving environment references or exposing configuration values. Present malformed files/sections and ambiguous activation refuse MCP through `source_errors`, including inspection and wizard paths. Codex and Antigravity writers retain existing native activation booleans when updating connections; Claude/Cursor sidecars remain untouched, and unreadable target activation refuses writes. The [activation audit](docs/mcp-activation-discovery.md) records the supported locations, native evidence, and limits; do not assign semantics to unaudited fields or private IDE state.
- `ResolvedScene.configured_concerns` records explicit selector scope separately from selected item names. An omitted MCP selector applies no filter, even when discovery contains disabled project servers; an explicit MCP selector still excludes native-disabled entries from strict launch output. Directly constructed resolved scenes retain an optional default for compatibility.
- A revocation-only row classifies as `Removed` (not `Added`) in `sync/report.py`, and `--plan`/`--doctor` count it via `PlanSummary.revoked_count`.
- **The interactive wizard revokes on *environment-wide absence*.** Each revocable concern (hooks, permissions, MCP) dispatches on *data OR ownership*: the wizard loads the ledger once and runs `run_sync()` for a concern when the merged source data is non-empty **or** any installed target still owns entries for it. Because the wizard merges discovery across *all* installed tools (no `--from` scope), "revoke" here means the concern has emptied across the **whole environment** — an entry still present on any installed tool is rediscovered as current and is **not** stripped. This is *not* entry-for-entry `--from` parity (where an entry present only on other tools would be revoked). Two consequences to know: MCP revokes only via `disabled ∩ owned`, so an owned-but-emptied MCP dispatch removes nothing and just emits `skipped`/discovery rows; and declining a still-present port while the ledger owns entries leaves `data` empty for that concern, so the ownership arm fires and revokes the owned copies (a later confirm re-adds them). Hardening "decline ≠ revoke" (e.g. also requiring `not scan.<concern>.found`) is a possible follow-up, not current behavior.

### Scene activation mechanisms

A **scene** narrows what each installed tool sees for one or more concerns
(skills, agents, MCP, hooks, permissions). The resolver
(`services/scene_resolution.py`) decides *what* is selected; the activation
engine (`scenes/`) decides *how* to make each tool honour that selection,
choosing the least-invasive mechanism available per `(tool, concern)` cell. The
matrix lives in `scenes/mechanism.py`:

- **DECLARE** — write the tool's own disable key. Non-destructive and instantly
  reversible; the user's real skill/server/agent files are left untouched.
  Claude `skillOverrides` (skills, gated on `claude >= 2.1.129`),
  `permissions.deny: ["Agent(<name>)"]` (agents), and `disabledMcpjsonServers`
  (MCP); Codex `mcp_servers.<id>.enabled = false`; Antigravity CLI
  `mcpServers.<name>.disabled = true`.
- **PROJECT** — materialise a scene-filtered source tree of relative symlinks
  under `.crossby/scene/active/{skills,agents}` (carrying the `.crossby-managed`
  marker) and re-point the existing sync writers at it, or, for hooks and
  permissions, filter the concern's list and drive `run_sync`'s revocable
  removal channel. No new per-tool path knowledge is added — the engine composes
  the registered writers.
- **UNSUPPORTED** — the tool has no per-item lever (Cursor / Copilot MCP); the
  cell is reported, never silently faked.

| Concern | Claude | Codex | Antigravity CLI | Cursor | Copilot |
|---|---|---|---|---|---|
| skills | DECLARE (`skillOverrides`) | PROJECT | PROJECT | PROJECT | PROJECT |
| agents | DECLARE (`permissions.deny`) | PROJECT | PROJECT | PROJECT | PROJECT |
| mcp | DECLARE (`disabledMcpjsonServers`) | DECLARE (`enabled=false`) | DECLARE (`disabled=true`) | UNSUPPORTED | UNSUPPORTED |
| hooks | PROJECT (removal) | PROJECT (removal) | PROJECT (removal) | PROJECT (removal) | PROJECT (removal) |
| permissions | PROJECT (removal) | UNSUPPORTED | UNSUPPORTED | PROJECT (removal) | UNSUPPORTED |

Rules that keep the matrix honest:

- **Shared paths make PROJECT authoritative.** Codex and Antigravity CLI share
  the literal directory `.agents/skills`. Antigravity has no skills DECLARE
  lever, so PROJECT re-points that physical directory for both — a best-effort
  Codex `[[skills.config]]` toggle could only contradict it, so the cell is
  PROJECT. The rule is general: when tools share a resolved target path and any
  lacks a DECLARE lever, PROJECT wins for the whole group (resolved *after*
  grouping by path, not per-tool in isolation).
- **The canonical source is never re-pointed onto a tree that links into it.**
  The real skills/agents source (e.g. `.claude/skills`) stays real and filters
  itself via DECLARE; only the *other* tools' directories re-point at the scene
  tree. Re-pointing crossby's own symlink always forces (a scene switch must
  replace the prior link); a real, non-crossby directory still honours `--force`
  (refused otherwise, backed up with it).
- **DECLARE provenance is ledgered.** Every DECLARE surface here is new and not
  covered by the revocable-sync ledger's additive concerns, so the five key
  types get their own `scene` section in `.crossby/owned.json` (`SceneDeclareKey`
  in `sync/ownership.py`). `clear_scene` reverts only entries crossby recorded —
  a user's own `skillOverrides`/`deny`/`disabled` value survives untouched.
- **PROJECT baselines are ledgered by physical path.** Capture and save the
  descriptor before changing a target; save the completed directory-displacement
  phase before materialising scene output; and remove the descriptor only after
  the exact baseline is restored. Clear/switch never rediscover a canonical
  source or scan neighboring backups. Partial clears narrow `scene-state.json`
  to mechanisms that still need recovery, and the projection remains until no
  recorded target depends on it.
- **Report honestly.** Plugin-provided skills (reachable by neither mechanism),
  Codex toggles on an untrusted project (silently ignored until trusted), and a
  Claude build below `2.1.129` are each surfaced as report rows rather than a
  quiet no-op. `dry_run` computes the full result set, applies the same ancestor
  and recovery preconditions as a write, and never touches disk; `apply_scene`
  safely resumes authenticated partial work and fails closed on ambiguity.

### Session-scoped scene launch

`crossby launch --scene <name>` prefers a **single-session** scene without
mutating tracked files — the session-scoped counterpart to persistent
`scene use`. Adapters with a launch lever render throwaway artefacts under
`.crossby/scene/<name>/launch/` (kept out of git via `.git/info/exclude`, never
a tracked `.gitignore` edit) and return the flags/env that point their CLI at
them. Tools without a usable lever enter the same recoverable persistent
activation lifecycle as `scene use`; that policy is centralized in
`services/scene_activation.py`, while UI wording and exit behavior stay in the
two CLI modules. The session launch code lives in `scenes/launch.py`
(the `SceneLaunchContext`/`SceneLaunchArgs` types plus rendering, the Codex
profile helpers, and pruning), each adapter's `scene_launch_args`, the
`scene_*` capability fields on `AIToolCapabilities`, and the `--scene` handling
in `cli/launch.py`.

| Tool | Session-scoped lever |
|---|---|
| Claude | `--mcp-config <file> --strict-mcp-config` (selected servers), a `--settings` file of `skillOverrides` (gated on `claude ≥ 2.1.129`), and `--disallowedTools "Agent(<name>)"` per deselected agent |
| Codex | `--profile <name>` layering a generated `$CODEX_HOME/<name>.config.toml` (deselected servers → `enabled = false`); gated on `codex ≥ 0.134.0` |
| Copilot | `--disable-mcp-server <name>` per deselected server (visibility layer); profile-native `allow_tools` approvals travel independently, and entries naming an excluded MCP server are filtered before they are emitted |
| Cursor | none — falls back to persistent activation (`CURSOR_CONFIG_DIR` relocates the whole config base, auth included — not just MCP) |
| OpenCode | none — persistent fallback records lifecycle state but has no tool-config mechanism, so nothing is narrowed and the project's `opencode.json` stays authoritative |
| Antigravity CLI | none — no launch lever; falls back to persistent activation |
| VS Code / Antigravity IDE | none (GUI, override `launch()`); the CLI warns and drops the scene before dispatch |

Rules that keep this honest:

- **Every artefact is temp-file-then-atomic-rename** (`atomic_write_text`), so a
  crash mid-render never leaves a half-written file. Concurrent launches of the
  same scene race to the same paths; the atomic rename removes the torn-read
  failure mode and last-writer-wins on content is accepted rather than locked.
- **`$CODEX_HOME` is the one location exception.** `codex --profile <name>` only
  reads `$CODEX_HOME/<name>.config.toml` (usually `~/.codex`, shared across
  projects), so its profile can't live under `.crossby/scene/`. The generated
  filename is namespaced by a project-root hash
  (`crossby-<slug>-<scene>.config.toml`) so two repos' same-named scenes never
  collide, and the file carries a generated-by header (`CODEX_PROFILE_MARKER`).
- **Pruning is ownership-gated on both sides.** On the next launch,
  `prune_stale_artifacts` removes stale crossby-owned Codex profiles and stale
  local `.crossby/scene/<name>/launch/` trees for scenes no longer defined — but
  each has an ownership test it must pass first: a Codex profile only when its
  first line is the header (`is_crossby_codex_profile`), a local tree only when
  it carries the `.crossby-managed` marker crossby stamps into it. A hand-written
  profile matching the naming pattern, or a hand-made directory under
  `.crossby/scene/`, is therefore never deleted — the filename/path alone is
  never sufficient.
- **One persistent lifecycle.** A terminal tool with no launch lever
  (Antigravity CLI, Cursor, OpenCode) or a runtime gate that failed (Codex too
  old) calls `services.scene_activation.activate_scene`, just like `scene use`.
  The service validates ownership provenance before any engine call, records
  shared-directory effects only for the shared concern, enforces
  single-active-scene switch rules, checks every outgoing path for primary tools
  but only the shared skills path for skills-only co-sharers, reverts the
  affected records, applies, hashes, merges scoped state, and atomically records
  `applied` or `partial`. Preconditions and
  exceptional apply/state failures abort before a child starts; error result
  rows record `partial` and retain the historical launch-anyway policy. If the
  state write fails after apply, the service clears reversible changes and stale
  records for the rolled-back scope while retaining recovery state for untouched
  tools; hook/permission revocations make that rollback explicitly incomplete
  and require `crossby sync` for restoration. An apply exception preserves
  prior revocations in partial recovery state and reports the same clear-then-
  sync remediation.
- **Codex collision is orchestration, not adapter mutation.** A colliding
  hand-written namespaced profile makes `CodexAdapter.scene_launch_args` raise
  `SceneLaunchFallbackError` before subprocess dispatch. `cli/launch.py`
  preserves the file, invokes the shared persistent lifecycle, then dispatches
  once with no `--profile`. `PathContainmentError` remains a separate hard
  failure and never enters fallback.
- **No silent no-op, no silent mutation.** A fallback with no persistent
  mechanism reports the unsupported concern. Any successful or partial
  fallback is visible to `scene status` and is removable with `scene clear`.
  A GUI tool warns that a scene cannot apply and launches without it.
- **Precedence** matches the profile rule: explicit CLI flags > scene > profile
  > `ai:` defaults. A scene may name a default `profile:`; an explicit
  `--profile` (or positional profile name) overrides it. `--scene` targets
  exactly one launch tool. A persistent fallback may expand its recorded skills
  scope to an installed tool sharing the same physical skills directory.

### Scene authoring (writing `.crossby.yml`)

`crossby init` is not the only thing that writes `.crossby.yml` — `crossby scene
create`/`add`/`remove`/`delete` do too, and they run repeatedly. Three pieces make
that safe:

- **One checked-write helper.** `config/safe_write.py:write_config_checked`
  backs up → writes atomically → re-parses (and runs an optional `validate`
  callback, used to resolve a scene's `extends` chain) → restores the previous
  file byte-for-byte on any failure. `init` passes `keep_backup=True` (a
  full-file overwrite deserves a recovery net); the scene commands leave no
  `.bak`. Both callers funnel through it rather than re-implementing the
  sequence. When `.crossby.yml` is a symlink (including a broken one — a
  dotfiles-repo config not yet cloned), the write goes through to the
  resolved real file so the link itself survives; only the re-parse reads
  through the original symlinked path. The backup then sits beside the
  *resolved* target, which can be outside the project root — this is
  intentional, not containment-checked, matching config writes generally.
- **Parse and root discovery stop at the same boundary.** `load_config` and
  `find_config_entry`/`services.scene_resolution.scene_root` both stop at the
  nearest ancestor holding *any* `.crossby.yml` *entry* — a broken (dangling)
  symlink and a direct non-regular file (a plain directory, fifo) both count, so
  discovery never walks *past* one to an ancestor (which would silently load —
  and let an authoring command edit — the wrong file). `load_config` then
  classifies the entry: a *genuinely dangling* symlink (target missing,
  `resolve(strict=True)` raises `FileNotFoundError`) is surfaced as an *empty*
  config rooted at that dir, so a subdir run authors *through* the link and roots
  scan/state there. Every other non-file entry is rejected as a `ConfigError`
  rather than masked as empty: a **direct** non-regular entry (a plain-directory
  `.crossby.yml`), a symlink whose target **exists but is not a regular file**
  (e.g. a link to a directory), a **symlink loop**, or an otherwise unresolvable
  target. (`exists()` alone can't draw this line: it also returns `False` for
  loops, over-long names, and permission errors, which would slip through as
  "dangling".) `write_config_checked`/`resolve_config_target` is the write-path
  safety net for the same target classes (it refuses cleanly rather than
  clobbering a symlink or crashing on a directory). `crossby init` writes its
  target directly rather than through `load_config`, so it repeats the guard
  before *reading* the target to preserve sections. `find_config_file` (which
  does walk past a broken link to a readable ancestor file) is **only** the
  interactive menu's "is there a readable config up-tree?" probe — not parse
  discovery.
- **Scoped splicing, not re-render.** `scenes/authoring.py` rewrites only the
  byte span of the single `scenes.<name>` entry being edited. The span is found
  with `yaml.compose()` node `start_mark`/`end_mark` offsets — **never**
  line-scanning for "the next top-level key", which a block scalar containing a
  `key:`-looking line would break. Everything outside that span (comments in
  `ai:`/`profiles:`/`models:`, sibling scenes) is preserved. A brand-new
  `scenes:` key is appended deterministically after the last top-level key.
  Selector edits enforce the cross-channel rule (adding a pattern to `include`
  drops it from `exclude`, and vice-versa) so the two can never contradict.

Starter scenes are bundled YAML under `src/crossby/data/scenes/` and loaded by
`scenes/starters.py:load_starter_scenes`. Keep them **self-contained** — glob
selectors only, no `extends`/`profile` — so `install-starters` can drop them
into any project and they resolve (with warnings, never errors) where the named
items are absent. Add a starter by dropping a `<name>.yml` (one `<name>: <body>`
mapping) into that directory; the parse test asserts every bundle validates
under the schema.

### Adding a scene mechanism for a new tool

When you teach crossby a new tool (see **Adding a New AI Tool**), give it a
scene cell in the matrix under **Scene activation mechanisms** for each concern:

1. Prefer **DECLARE** — a native, non-destructive disable key. Add the read side
   to the tool's config reader and the write/revert side in `scenes/declare.py`,
   record its provenance as a `SceneDeclareKey` in `sync/ownership.py`, and gate
   it on the minimum tool version in `scenes/versioning.py` if the key is new.
2. If the tool has no per-item key, fall back to **PROJECT**: the engine already
   re-points skills/agents directories and drives the revocable-sync removal
   channel for hooks/permissions — you usually add no per-tool path knowledge,
   just map the concern to PROJECT in `scenes/mechanism.py`.
3. If neither exists, mark the cell **UNSUPPORTED** so it is *reported*, never
   silently faked, and add a row to the matrix in this file and in
   `references/differences.md`.

### Symlink, copy, or translate

Writers that own file-tree concerns (rules, agents, skills) support up to three strategies via `SyncData.<concern>_strategy`:

- **`symlink`** (default): create relative symlinks. Cheapest; edits propagate everywhere; only works when source and target use the same on-disk schema.
- **`copy`**: physical copy with optional per-file rewrite (e.g. translate tool names `Bash`→`Shell` for Cursor). Used when the user wants a real file to commit, or when a marker on the source content would otherwise leak across schemas.
- **`translate`**: agent writers delegate to `subagents.api.convert(from_tool, to_tool, content)` (canonical `SubagentIR` + per-tool parsers/emitters). Skill writers parse via `SkillDefinition` and call `translate_skill_for_target`. Both attach manual-fix notes for fields the target doesn't honour, render back to the target's on-disk shape, hash-compare for idempotency, and remove stale outputs whose source disappeared.

Skills carry the effective source boundary in `SyncData.skills_source_tools`: `None` intentionally discovers commands from every supported source for unscoped API callers, while `()` discovers none. Readers bind explicit sources and the wizard binds its canonical skills selection; writers pass the boundary to secondary slash-command discovery. Translation tracks native-source paths and command-source tools per output in `.crossby-translated-skills.json`, with a whole-tree fingerprint that prevents scoped cleanup or replacement of human edits. Scoped cleanup never treats the directory-level `.crossby-managed` marker as per-source ownership; legacy outputs lacking provenance are retained. Unscoped API flows retain their legacy whole-tree cleanup for unknown stale directories. Duplicate command names and native/command collisions fail before writes. Render the entire source inventory before target cleanup; persist fingerprints for actual tree changes even when a later support-copy operation fails, so a repaired retry recognizes Crossby writes. Only new output directories or trees whose pre-write fingerprint still matches their recorded ownership can receive refreshed cleanup authority. Unscoped updates retain the prior ownership status of dirty or unowned trees, preserving human additions even when generated files change. A completed sync can transfer the source attribution of a verified clean owned output even when rendering is identical; dry-run reports that provenance update.

When you add a new writer that handles one of these concerns, decide which strategies it supports, plumb each through `_sync_symlink` / `_sync_copy` / `_sync_translate` (see `agents.py` / `skills.py` for the existing pattern), and add tests for each strategy plus the no-op idempotent case.

### Adding a manual-fix path

If your writer translates a field that the target tool may not enforce or understand:

1. Build a `ManualFixNote` with a short `category` (e.g. `permissionMode`, `allowed-tools`) and a user-facing `message`.
2. Attach the note via `definition.with_notes([note])` on the canonical model.
3. The renderer (`render_markdown_skill`, `render_markdown_agent`, `render_toml_agent`) appends a `<!-- crossby:manual-fix --> … <!-- /crossby:manual-fix -->` block at the bottom — no extra plumbing needed.

Keep notes short and literal. Avoid Crossby-internal terminology in the message; users editing the file shouldn't need to know about `SubagentIR` or `SkillDefinition` to act on the note.

## Tool Reference

Crossby translates its unified CLI flags into each tool's native syntax. A dash (—) means the tool does not support that feature; crossby raises an error if you pass an explicit flag that the target tool doesn't support (e.g. `--yolo` with OpenCode). The final two rows document the programmatic adapter contract rather than CLI flags.

### Launch Flags

| Crossby Flag  | Claude                             | Copilot           | Antigravity CLI                  | Codex                                      | OpenCode          | Cursor                     | VS Code | Antigravity IDE |
| ------------- | ---------------------------------- | ----------------- | --------------------------------- | ------------------------------------------ | ----------------- | -------------------------- | ------- | --------------- |
| Binary        | `claude`                           | `copilot`         | `agy`                             | `codex`                                    | `opencode`        | `agent`                    | `code`  | `antigravity`   |
| `--model`     | `--model`                          | `--model`         | `--model`                         | `--model`                                  | `--model`         | `--model`                  | —       | —               |
| `--yolo`      | `--dangerously-skip-permissions`   | `--yolo`          | `--dangerously-skip-permissions`  | `-a never` (approval only)                 | —          | `--force`                  | —       | —               |
| `--plan`      | `--permission-mode plan`           | `--plan`          | `--mode plan` (private artifacts) | unsupported                                | `--agent plan`    | `--mode plan`              | unsupported | unsupported   |
| `--plan-output-dir` | `--settings` with project-relative `plansDirectory` | rejected (private store) | rejected (private store) | rejected with `--plan` | rejected (managed plan path) | rejected (session only) | rejected | rejected |
| `--effort`    | `--effort <level>`                 | —                 | model suffix (`-<level>`)          | `-c model_reasoning_effort="…"`            | `--variant <level>` | catalog sibling (`-<level>`) | —       | —               |
| `--prompt`    | positional                         | `-i <prompt>`     | `--prompt-interactive <prompt>`   | positional                                 | `--prompt <prompt>` | positional                | —       | —               |
| `--transcript`| `script` wrapper                   | `script` wrapper  | `script` wrapper                  | `script` wrapper                           | `script` wrapper  | `script` wrapper           | —       | —               |
| `--resume`    | `--resume <id>`                    | `--resume=<id>`   | `--conversation <id>`             | `codex resume <id>` (subcommand)           | `-s <id>`         | —                          | —       | —               |
| `--trusted-dir` | `--add-dir`                      | `--add-dir`       | `--add-dir`                       | `--sandbox workspace-write --add-dir`      | —                 | —                          | —       | —               |
| `--network`   | — (warn+ignore)                    | — (warn+ignore)   | — (warn+ignore)                   | `-c sandbox_workspace_write.network_access=true` | — (warn+ignore) | — (warn+ignore)     | — (warn+ignore) | — (warn+ignore) |
| API `sandbox=True` | —                              | —                 | —                                 | conditional `--sandbox workspace-write`   | —                 | `--sandbox enabled`        | —       | —               |
| API `sandbox=False` | —                             | —                 | —                                 | `--sandbox danger-full-access`             | —                 | `--sandbox disabled`       | —       | —               |

Codex's sandbox argv (mode + writable roots + trusted `--add-dir` + network pin) is composed in **one** place — `CodexAdapter.sandbox_config_args`, reached from `build_launch_command` and `build_resume_command`. With `sandbox=False`, it returns `--sandbox danger-full-access` immediately, before resolving worktree metadata, and emits no `--add-dir` or workspace-write network pin. With `sandbox=True`, it preserves the conditional behavior: a single `--sandbox workspace-write` before any `--add-dir`, then one additive root per trusted dir and out-of-root git-metadata dir (from `utils/git_worktree.outside_root_git_metadata_dirs`), followed by an explicit network pin whenever crossby forces workspace-write. `--add-dir` deliberately adds rather than replaces user-configured writable roots. Approval flags remain owned by `_autonomy_launch_args`; neither sandbox value implies yolo. `--network` is separately capability-gated by `supports_network_access` (Codex-only).

### Effort Level Mapping

| Crossby Level | Claude   | Codex   | OpenCode | Cursor                           | Antigravity CLI (Gemini only) |
| ------------- | -------- | ------- | -------- | -------------------------------- | ----------------------------- |
| `low`         | `low`    | `low`   | `low`    | `<family>-low`                   | `<model>-low`                 |
| `medium`      | `medium` | `medium`| `medium` | `<family>-medium` or bare family | `<model>-medium`              |
| `high`        | `high`   | `high`  | `high`   | `<family>-high`                  | `<model>-high`                |
| `xhigh`       | `xhigh`  | `xhigh` | `high`   | `<family>-xhigh` / `-extra-high` | `<model>-high`                |
| `max`         | `max`    | `xhigh` | `high`   | `<family>-max`                   | `<model>-high`                |

The OpenCode `xhigh`/`max` → `high` entries describe interactive launch
compatibility. Complete collection accepts only `low`, `medium`, and `high`,
because `run_plan_session()` rejects a requested effort tier that OpenCode's
native `variant` value cannot preserve exactly.

Cursor has no effort flag; its catalog encodes effort in the model ID
(`claude-opus-5-5-high-fast`, `claude-opus-5-thinking-xhigh`,
`claude-4.6-sonnet-medium-thinking`). At launch, `CursorAdapter.resolve_effort_model`
swaps the given model for the registered sibling carrying the requested effort,
keeping its `-thinking`/`-fast` choice; a family's bare ID (`gpt-5.3-codex`) is
its medium tier. A family missing the requested tier gets the nearest one (ties
go higher) with a warning, and a model with no registered effort siblings,
`auto`, or bracket overrides (`claude-opus-4-8[effort=high]`, which the CLI
accepts only for some "parameterized" models) passes through unchanged, so the
result is always a registry ID or the input.

The Cursor entries also describe interactive launch compatibility. Complete
collection never collapses two requested tiers onto that generic mapping: it
opts into ACP's parameterized model picker, maps a tiered CLI ID back to its base
model, selects that advertised model plus its reasoning-effort and optional
thinking/fast variant options, and verifies all returned values before
prompting. Conflicting tiers and `auto` fail before ACP starts; models or tiers
unavailable to the authenticated ACP session fail before the first prompt.

Antigravity CLI (`agy`) bakes reasoning effort into the model ID rather than
emitting a separate `--effort` flag (which it rejects alongside a suffixed
model). Effort-expanded families encode per-model tiers — `gemini-4-neon` and
`gemini-4-hydrogen` accept `low`/`medium`/`high`/`xhigh`; `gemini-4-argon`,
`gemini-3.8-flash`, `gemini-3.7-flash`, `gemini-3.6-flash`, `gemini-3.5-flash`,
`claude-opus-5-5`, and `claude-sonnet-5-5` accept `low`/`medium`/`high`; and
`gemini-3.1-pro` accepts only `low`/`high`. Any unsupported tier snaps to the
model's nearest valid tier (ties → higher) with a warning, and an
effort-expanded model launched with no effort gets a deterministic default
(`medium`, or the nearest tier). Bare models (including `claude-*-4-6` and the
`gemini-pro-orchestrator-*` IDs) ignore a separately requested effort and keep
their exact provider ID. In particular, `gpt-oss-120b-medium` is a fixed model
ID reported by `agy models`; its `-medium` suffix is part of the name, not a
reasoning tier Crossby may rewrite.

### Permission & Allowlist Configuration

Crossby stores canonical command patterns (e.g. `myapp:*`) and writes them into each tool's native config format.

Antigravity CLI has no per-project *allowlist* — permission prompting is
bypassed by the launch-time `--dangerously-skip-permissions` flag (`--mode`,
which selects `plan`/`accept-edits`, is an execution-mode flag, not a
permission grant; and agy's `--sandbox` is a terminal restriction, also not a
permission grant, which crossby does not emit), so `(ANTIGRAVITY_CLI,
PERMISSIONS)` has no writer (same as Codex having no permission writer). It *does* have a hooks config, though:
`(ANTIGRAVITY_CLI, HOOKS)` writes `.agents/hooks.json` (and `(CODEX, HOOKS)`
writes `.codex/hooks.json`), each with a matching reader so hooks round-trip.

| Feature            | Claude                      | Copilot                        | Cursor                        |
| ------------------ | --------------------------- | ------------------------------ | ----------------------------- |
| Config file        | `.claude/settings.json`     | `.github/hooks/hooks.json`     | `.cursor/cli.json`            |
| Allowlist format   | `Bash(cmd:args)`            | `shell(cmd:args)`              | `Shell(cmd:args)`             |
| Launch flag        | `--allowedTools`            | `--allow-tool`                 | — (config-file only)          |
| Hook config        | `hooks.PreToolUse`          | `hooks.preToolUse`             | `preToolUse` in `hooks.json`  |
| Hook guard matcher | `Edit\|Write\|NotebookEdit` | `Write\|Delete`                | `Write\|Delete`               |

### Session Preservation & Resume

| Feature                 | Claude                  | Copilot             | Antigravity CLI       | Codex              | OpenCode   | Cursor                   |
| ----------------------- | ----------------------- | ------------------- | --------------------- | ------------------ | ---------- | ------------------------ |
| Resume command          | `claude --resume <id>`  | `copilot --resume=<id>` | `agy --conversation <id>` | `codex resume <id>` | `opencode -s <id>` | — |
| Session data path       | `~/.claude/projects/`   | —                   | —                      | —                  | —          | `~/.cursor/projects/`    |
| Session data preserved  | Yes (worktree → main)   | —                   | —                      | —                  | —          | Yes (worktree → main)    |

Session IDs are extracted automatically from transcripts when `--transcript` is used.

### Transcript Parsing (`crossby stats`)

| Feature                  | Claude | Copilot | Codex |
| ------------------------ | ------ | ------- | ----- |
| Total tokens             | Yes    | Yes     | Yes   |
| Input / output breakdown | Yes    | Yes     | Yes   |
| Cached tokens            | Yes    | Yes     | Yes   |
| Per-model breakdown      | —      | Yes     | —     |
| Premium requests         | —      | Yes     | —     |
| Session ID extraction    | Yes    | Yes     | Yes   |

### Handoff Sources & Targets

Handoff readers return user messages and visible assistant responses, including
progress updates. Antigravity CLI also returns tool calls and results, including
recognized background task completions. Filter reasoning, source instructions,
and empty turns before token-budget truncation. Check source event and content
types because Claude tool results can use `user` events. Antigravity CLI uses
the native history's conversation ID and absolute workspace path for automatic
selection. Conversations without a verified workspace require `--session-id`.

| Tool                                  | Source (read)                                        | Target (launch) |
| ------------------------------------- | ---------------------------------------------------- | --------------- |
| Claude                                | ✓ (`~/.claude/projects/<encoded>/<id>.jsonl`)        | ✓               |
| Cursor                                | ✓ (`~/.cursor/projects/<encoded>/**/*.json`, chat-shaped) | ✓        |
| Codex                                 | ✓ (`~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl`)   | ✓               |
| Copilot                               | ✓ (`~/.copilot/session-state/<id>/events.jsonl`)     | ✓               |
| Antigravity CLI                       | ✓ (`~/.gemini/antigravity-cli/brain/<id>/.system_generated/logs/transcript{_full,}.jsonl`) | ✓ |
| OpenCode, Antigravity IDE, VS Code     | —                                                    | ✓               |

### Agent conversations (`crossby ask` / `crossby converse`)

`services/converse.py` holds the engine and `cli/converse.py` the commands.
Every turn calls `run_headless_session()` in `UNATTENDED` mode through the
`TurnRunner` protocol. The default `HeadlessTurnRunner` runs the session in a
worker thread, so Ctrl-C sets the runtime's `cancel_event` and the native
process group is torn down before the interrupt propagates. Tests inject a
fake runner and never start a native CLI.

- **Roles.** The asker's opening (`converse_asker.md`) is the goal plus the
  bare mechanics: replies are sent as is, end each with `NEXT: ASK` or
  `NEXT: DONE` (`parse_next`), and the message limit. Add no advice to either
  side; behavior belongs in the user's goal. The responder never sees the
  goal and gets the asker's messages verbatim, as `ask` sends its question;
  the asker gets each answer verbatim, plus `FINAL_NUDGE` only after the last
  allowed message. A missing marker is sent on as a message, never taken as
  the final answer; a marker with no text fails the consultation.
- **Folders.** The asker runs in `working_dir`, the responder in
  `responder_dir` (`--responder-path`, default the same folder), each with
  that folder's own files and setup. The transcript stays with the asker.
- **Sessions.** `native_supports_resume()` reads the unattended profile's
  `supports_resume`. A resumable side passes `resume_id` from its second turn
  on and sends only the other agent's latest message; a side that gets no
  session handle back falls back to replay. Replay (`replay_prompt`) rebuilds
  a fresh session's context from that side's earlier exchanges, newest kept
  first; the message being answered is sent once, never also in the history.
- **Claude resume.** Claude's unattended profile declares
  `supports_resume=True`. Every new session gets `--session-id <uuid>`: a
  `claude` started inside another Claude Code session otherwise inherits the
  parent's session ID (`CLAUDE_CODE_SESSION_ID` and the hosting environment),
  so two agents would share one session. `--resume` continues a session, a
  reported ID that differs from the requested one is `INVALID_OUTPUT`, and
  a non-UUID resume ID is rejected before spawning. Verified on 2.1.316,
  later than the unattended floor (2.1.263), so `headless_resume_supported()`
  allows resume only from 2.1.316 and `_validate_headless_mode_version()`
  refuses a resume request on an older build. `converse` reads the version
  each side's first turn ran on (`native_resume_supported_on`) and replays
  instead of resuming on an older build.
- **Stop rules.** `NEXT: DONE` ends with `ANSWERED` (exit 0). After the last
  allowed round the asker gets `FINAL_NUDGE`; no answer then is `ROUND_LIMIT`
  (exit 2). A turn that times out because the overall deadline bounded it, or
  whose startup raises after the deadline, is `TIMEOUT` (exit 2); a turn that
  hits its own `--turn-timeout` is `FAILED` (exit 1).
- **Summary (opt-in).** `summarize_conversation()` is one more `UNATTENDED`
  session through the same `TurnRunner`, never `HandoffSummarizer`'s plain
  `subprocess.run()`. `build_summary_prompt()` reuses the handoff
  `render_turn()` and `truncate_transcript()`, then trims to
  `SUMMARY_PROMPT_CHARS` and the summarizer's own transport limit.
- **Prompt size.** Cursor, Copilot and Antigravity CLI receive the prompt as
  an argument, which the runtime limits by encoded bytes (POSIX) or
  command-line units (Windows), not characters;
  `AbstractAITool.headless_prompt_fits()` applies the same measure as
  `_validate_headless_request()`. A turn's current message is never shortened:
  only replayed history halves until the prompt fits, down to the floor and
  then to nothing (a one-line omission note), and only a message that does
  not fit on its own fails the consultation with an explicit error. The opt-in
  summary prompt, a separate artifact, drops and clips old turns instead.
- **Interrupts and persistence.** `run_conversation()` catches Ctrl-C around
  the whole relay, including caller callbacks, and returns the completed
  turns. The CLI rewrites `transcript.md` after every turn, before printing
  it, with `atomic_write_text()`; a failed per-turn save only warns.
- **Recursion guard:** `child_depth()` raises `CROSSBY_CONVERSE_DEPTH` for
  child processes, including the summarizer, and `check_depth()` refuses at
  `MAX_DEPTH`.

### Library API (not exposed via CLI)

Available on each adapter for programmatic use:

| Feature           | Claude                                   | Copilot             | Antigravity CLI | Codex        | OpenCode           | Cursor          |
| ----------------- | ---------------------------------------- | ------------------- | ---------------- | ------------ | ------------------ | --------------- |
| Trusted dirs      | `--add-dir`                              | `--add-dir`         | `--add-dir`      | `--add-dir`  | —                  | —               |
| Structured output | `--output-format json --json-schema …`   | —                   | —                | —            | —                  | —               |
| Headless prompt via stdin | `--print`                        | —                   | —                | `exec`       | —                  | —               |
| Model format      | dashed (`claude-haiku-4-5`)              | dotted (`claude-haiku-4.5`) | as-is     | as-is        | `provider/model`   | as-is           |
| Sandbox toggle    | —                                        | —                   | —                | `workspace-write` / `danger-full-access` | — | `enabled` / `disabled` |

The sandbox toggle is keyword-only on `launch()`, `build_launch_command()`, `build_resume_command()`, and `sandbox_config_args()`. It is a programmatic adapter contract, not a CLI/config option. Every resume override and GUI `launch()` override must accept the keyword even when it is inert, so polymorphic calls remain `TypeError`-free.

### Runtime subagent readiness

`adapter.subagent_spawning_status(working_dir=None, headless=True,
launch_args=(), environment=None, request=None)` returns a frozen
`SubagentSpawnStatus`. The five public types (`SubagentSpawnStatus`,
`SubagentSpawnState`, `SubagentSpawnSupport`, `SubagentSpawnReason`, and
`SubagentSpawnEvidence`) are exported from `crossby.ai_tools`.

| State | Meaning | Consumer predicate |
| --- | --- | --- |
| `available` | Audited runtime and effective launch context permit spawning | `True` |
| `disabled` | The selected launch's effective controls prevent spawning | `False` |
| `unsupported` | Audited family or requested launch mode lacks support | `False` |
| `unknown` | The adapter cannot safely establish effective readiness | `False` |

Use `status.is_available` or `bool(status)`; never replace an unknown answer
with a tool-name allowlist or `capabilities().subagent_spawning == "supported"`.
The declaration defaults to `unaudited`. Even `supported` requires an effective
runtime check. Serialize decisions with `status.model_dump(mode="json")` for
prompt-free provenance: tool id, state, reason code/text, evidence, normalized
cwd, headless mode, version and an opaque input-context fingerprint.

A `HeadlessSessionRequest` supplies managed launch context. Do not mix it with
extra native options, a different cwd or `headless=False`. For ordinary native
CLI launches, `launch_args` is the exact option sequence excluding the binary,
subcommand and prompt. `environment` replaces the entire child environment;
when omitted it snapshots inheritance. Relative PATH entries resolve against
the intended child cwd. Preserve scene/profile environment additions and native
options if checking a manually assembled launch. The fingerprint omits the
prompt and exposes no environment or credential values; it identifies inputs,
not immutable files or binaries. There is no readiness cache. Recheck before
launch when configuration, model metadata, environment or installation changes.

Codex's audited native introspection floor is 0.162.1. One five-second shared
subprocess deadline covers version detection and app-server initialization,
`config/read` with the actual cwd, `configRequirements/read`,
`experimentalFeature/list`, and `model/list`, including bounded pagination.
Owned subprocess helpers bound output and clean up the process tree. Fixed
cleanup grace may extend the subprocess budget slightly. These are read methods;
no thread, model turn, tool invocation or config write/enablement request occurs.
Startup may use existing native credentials, contact its usual service, and
refresh native catalogs/caches. Do not copy a subset of config into a temporary
CODEX_HOME: that would measure a different launch. Unit tests replace native
processes; opt-in smoke tests use complete isolated fixture contexts and never
perform paid model inference. Run the native read audit with
`CROSSBY_SUBAGENT_READINESS_SMOKE=1 ./scripts/test.sh tests/unit/test_ai_tools/test_codex_subagent_readiness_smoke.py`;
its fixture config bytes must remain unchanged.

The resolver follows native precedence: an enabled `multi_agent_v2` selects v2;
otherwise `agents.enabled=false` disables spawning; otherwise selected model
metadata takes precedence over the legacy `multi_agent` flag. A model selected
by name must have an unambiguous native catalog entry; no model-name guess is
allowed. V1 depth zero or v2 concurrency with only the parent slot establishes
disablement. Effective managed feature requirements must agree with feature
metadata. Malformed, missing or incompatible evidence, unavailable binaries,
unknown/older versions, failed reads and timeouts are `unknown`.

`features list` alone is insufficient: it omits `agents.enabled` and model
selection. The original #153 scaffold inferred that the key was ignored because
its feature row stayed enabled; native runtime source and config introspection
show that inference was wrong. With v2 off, effective `agents.enabled=false`
correctly reports `disabled`. With v2 on, native v2 precedence applies. The
[official subagent documentation](https://developers.openai.com/codex/subagents)
and [app-server read contract](https://developers.openai.com/codex/app-server)
describe the relevant controls and methods.

Ordinary managed unattended requests preserve their model, effort, sandbox and
network inputs, including the adapter's native effort mapping (`MAX` is `xhigh`
for Codex). Fresh ordinary CLI checks audit a narrow option set; profiles,
source-changing flags, local providers, cwd/worktree relocation, custom thread
sources, brokered transports, resume and planning return `unknown`. Mixed feature
toggles and config overrides return `unknown` because native precedence differs
by launch mode; never translate toggles inline to fabricate an affirmative result.
Contexts containing `CODEX_API_KEY` return `unknown`: native exec and standalone
app-server select authentication differently, which can change catalog/default
model selection. Credentials are never copied or translated to repair this.
Headless contexts with managed approval, reviewer or sandbox constraints also
remain `unknown`: exec's initial `never` approval selection and possible
AutoReview rebuild differ from standalone config reads and can reject a launch
that the reads accept. The probe does not approximate native permission fallback.
Explicit Code Mode routing controls or `multi_agent_v2.non_code_mode_only=false`
also remain `unknown` when they can hide the spawning surface. A child's denied
sandbox/approval operation does not establish lack of spawning.
Readiness does not verify authentication, every future child operation, or that a
model complied with an instruction to delegate; actual delegation requires
separate observed execution evidence.

Claude declares audited family support, with its ordinary headless version floor
2.1.263. Direct `--disallowedTools` or `--tools` exclusions can establish
`disabled`; per-agent exclusions cannot establish a blanket denial. Otherwise
its effective managed/remote policy and unattended permission behavior remain
`unknown`. Local settings scans are insufficient: managed policy can ignore
non-managed permission rules. Other adapters remain `unaudited`/`unknown` until
their actual runtime contracts are checked. Adding a declaration without a
runtime resolver must never produce `available`.

## Commit Conventions

This project uses [Conventional Commits](https://www.conventionalcommits.org/):

```
<type>(<scope>): <short summary>

<optional body>

<optional footer>
```

Common types: `feat`, `fix`, `refactor`, `test`, `docs`, `chore`.

Examples:
```
feat(ai_tools): add Antigravity CLI adapter
fix(cli): handle missing .crossby.yml gracefully
docs: update compatibility table for Codex effort levels
```

Breaking changes: append `!` after the type (e.g. `feat!:`) and add a `BREAKING CHANGE:` footer.

## Release Process

### Every release

```bash
uv run python scripts/auto_version.py patch --push   # or minor / major
```

This bumps `pyproject.toml` and `src/crossby/__init__.py`, commits, tags
(`vX.Y.Z`), and pushes. From there:

1. `release.yml` creates a **draft GitHub Release** for the new tag with
   auto-generated notes.
2. Review the draft on GitHub and click **Publish Release**.
3. `publish.yml` builds the wheel/sdist with `uv build` and publishes to
   PyPI, authenticated via [PyPI Trusted Publishing](https://docs.pypi.org/trusted-publishers/)
   (OIDC) — no API tokens stored anywhere. If PyPI ever rejects the publish
   with `invalid-publisher`, the trusted publisher for `crossby` needs to be
   (re-)registered on pypi.org under **Publishing** settings, matching
   `ivanviragine/crossby`, workflow `publish.yml`, environment `pypi`.

If you have `./scripts/install-hooks.sh` set up (see below), you rarely need
to run the bump command manually — pushing a conventional-commit-prefixed
commit straight to `main` auto-bumps, tags, and pushes for you via a
`pre-push` hook.

**Merging a PR through GitHub's UI does *not* trigger a release on its own.**
`auto-version.yml` still bumps/commits/tags on merge, but that push is
authenticated as `GITHUB_TOKEN`, and GitHub Actions never lets a
`GITHUB_TOKEN`-authored push trigger other workflows (it's an anti-recursion
guard) — so `release.yml` never fires and the tag is left without a release.
If that happens, either re-push the tag yourself (`git push origin vX.Y.Z
--force` from a checkout with your own credentials) or create the release
manually: `gh release create vX.Y.Z --draft --generate-notes`.

### Git Hooks

```bash
./scripts/install-hooks.sh          # install into .git/hooks/
./scripts/install-hooks.sh --force  # overwrite existing hooks
```

Installs `pre-push` from `scripts/hooks/pre-push`, which detects
conventional-commit prefixes on pushes to `main`/`master` and runs the
version-bump step above automatically (skipped if the tip commit is already
a version bump, to avoid double-bumping). Because the hook pushes the tag
using your own git identity rather than `GITHUB_TOKEN`, it doesn't hit the
cascade limitation above — `release.yml` fires normally.

### Manual fallback

`./scripts/release.sh` builds and publishes the current version directly
from your machine (needs a PyPI API token via `UV_PUBLISH_TOKEN` or
`~/.pypirc` — Trusted Publishing only works from within GitHub Actions).
Use it if the CI pipeline is unavailable. `--dry-run` previews without
publishing.

### Version bump types

```bash
uv run python scripts/auto_version.py patch   # bug fixes     0.1.0 → 0.1.1
uv run python scripts/auto_version.py minor   # new features  0.1.0 → 0.2.0
uv run python scripts/auto_version.py major   # breaking      0.1.0 → 1.0.0
```

Add `--dry-run` to preview without making changes.
