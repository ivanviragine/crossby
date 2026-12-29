# Codex terminal Plan startup verification

Verified 2026-09-15 on macOS with Codex CLI 0.154.0. Startup and first-turn
submission were rechecked 2026-09-25 with Codex CLI 0.157.0.
Native planning through a final proposed plan was rechecked 2026-10-14 with
Codex CLI 0.162.1, model `gpt-6.1-sol`, and high effort.

## Why the terminal adapter exists

Codex has a native `/plan` command but no public CLI launch flag that selects
Plan before a positional prompt. Live experiments showed:

- A positional argument beginning `/plan` remains ordinary user text.
- Pasting `/plan` and a long task together triggers a large-paste placeholder;
  the slash command is then submitted as text.
- Submitting `/plan` alone, observing the Plan indicator, and then pasting the
  task starts its first turn in native Plan mode.
- An app-server thread with Plan settings and no completed turn could not be
  resumed by the native TUI (`no rollout found`).

The implementation follows the third path. The terminal display observations
are Crossby startup signals, not a public Codex event stream. Replace this
adapter when Codex exposes a verified native startup selector.

## Live implementation check

Used `CodexAdapter.launch(plan_mode=True, on_event=...)`, model `gpt-5.6-sol`,
low effort, workspace-write sandbox, and on-request approvals in a disposable
fixture. The callback submitted the task only on `PLAN_READY`.

- The 17,761-character task arrived byte-for-byte as one native user message.
- Native session `01a0a7f0-01d8-7763-a019-3174ab599113` recorded its first task
  turn with collaboration mode `plan`, effort `low`, and the requested sandbox
  and approval policy.
- Crossby emitted `PLAN_READY`, then `MESSAGE_SUBMITTED`, once each.
- Codex read `greeting.py` with its shell tool and asked a native
  `request_user_input` question. Keyboard input selected an answer in Codex.
- Codex rendered its proposed plan and native implementation decision menu.
  The probe stayed in Plan mode and exited normally with `/exit` (status 0).
- `greeting.py` remained unchanged.

This does not establish a plan-file destination or artifact collection contract;
those belong to the consumer's handoff or Crossby's existing collected API.

## Codex CLI 0.157.0 check

The 0.157.0 command menu places a selected `/plan` suggestion above the actual
`› /plan` composer. The earlier adapter read the first `›` line and timed out
before sending the task. Reading the bottommost composer line allowed Crossby to
observe the Plan indicator, emit `PLAN_READY`, submit a short task, and emit
`MESSAGE_SUBMITTED` after the first native Plan turn began. This live check used
an isolated temporary directory and exited normally. It did not exercise the
full plan artifact handoff or every approval/sandbox combination.

## Codex CLI 0.162.1 check

The installed `/opt/homebrew/bin/codex` reported `codex-cli 0.162.1`.
Direct screen inspection used a disposable fixture and this native command:

```sh
/opt/homebrew/bin/codex --no-alt-screen -m gpt-6.1-sol \
  --sandbox workspace-write -a on-request \
  -c 'model_reasoning_effort="high"' \
  -c 'plan_mode_reasoning_effort="high"'
```

Observed screens, with directory/session details sanitized in
`tests/fixtures/plan_sessions/codex_0_162_1/`:

- Startup shows `>_ OpenAI Codex (v0.162.1)` and a directory, with no `model:`
  header. The empty composer remains `› Ask Codex to do anything`.
- The status footer starts `GPT-6.1-Sol high · /…`. At 140 columns it also
  includes `Context 0% used`, usage/session information, and a warning. At 80
  columns the directory is truncated and Context is omitted; at 100 columns
  Context itself is truncated. Readiness requires the native banner, bottommost
  empty composer, and model/effort/directory footer, rather than Context text.
  Independent native captures with the default layout and an explicit minimal
  `tui.status_line=["model-with-reasoning","current-dir"]` also omit Context;
  both layouts are included in the regression fixtures. A directory field can
  also be bare `/` or `~`: actual root and canonical disposable-HOME captures
  confirm both forms. These startup-only checks use isolated HOME/CODEX_HOME
  and an inert loopback provider, with no authentication or model turn.
  Noncanonical `/tmp` HOME initially rendered its full `/private/tmp` path;
  canonicalizing HOME was necessary to observe bare `~`. Root/home fixtures
  and path-boundary tests retain rejection of relative and `~someone` fields
  while preserving long paths and paths containing spaces.
  Startup-only captures also show `o3 high`, `o4-mini high`,
  `codex-mini-latest high`, and lowercase `gpt-4.1 high` in the same native
  model-with-reasoning field. With no explicit effort, native `o3` and `gpt-4.1`
  show `default` in that field. Readiness recognizes the model token generically,
  without a brand allowlist, while retaining the native banner, bottommost empty
  composer, known effort, and directory structure. Captures used the same isolated
  inert-provider setup; no alternate-model inference, authentication, or model
  availability was verified. All real planning and review turns remained
  `gpt-6.1-sol`/high.
- Typing `/plan` shows a selected `› /plan  switch to Plan mode` suggestion
  above the actual `› /plan` composer. Enter activates the footer's `Plan mode`
  label, followed by the warning. The empty composer text is unchanged.
- Short task text wraps in the composer. A real 1,855-character bracketed paste
  displays `[Pasted Content 1855 chars]`. The working screen retains the Plan
  footer and includes `Working (… • esc to interrupt)`.
- Native `request_user_input` replaces the composer/footer with a question and
  numbered choices. The final `Proposed Plan` opens the native `Implement this
  plan?` menu. Neither screen is treated as a ready composer by regression tests.

The candidate-code check used the public `CodexAdapter.launch()` with
`plan_mode=True`, `model="gpt-6.1-sol"`, `effort=EffortLevel.HIGH`,
`sandbox=True`, and an `on_event` callback. Candidate `src/` was supplied through
`PYTHONPATH`; the installed Crossby/Wade packages were not changed. The adapter
built the terminal wrapper around:

```sh
codex --model gpt-6.1-sol --no-alt-screen \
  -c 'model_reasoning_effort="high"' \
  -c 'plan_mode_reasoning_effort="high"'
```

This disposable non-worktree launch used default approvals (no yolo, auto, or
accept-edits overrides) and normal existing authentication without copying or
printing credentials or editing user config. The native rollout recorded
`workspace-write` with network disabled, and an effective granular approval
policy: sandbox approval, rules, and skill approval false; permission requests
and MCP elicitations true. No trust or command-approval prompt appeared, so this
run does not verify interactive approval handling.

At 80 columns and 40 rows, Crossby emitted `PLAN_READY` once, sent one task, then
emitted `MESSAGE_SUBMITTED` once. Codex read only the fixture's `greeting.py` and
asked which greeting to use. Enter selected `Hi (Recommended)` through the native
question UI. Codex rendered a final proposed plan to replace `print("Hello")`
with `print("Hi")` and verify its output. The probe explicitly selected `No,
stay in Plan mode`, then exited with `/exit` (status 0); the fixture remained
unchanged.

The run's own rollout confirmed native collaboration mode `plan`, model
`gpt-6.1-sol`, and effort `high`, with exactly one task. CLI 0.162.1 records the
user task as a `response_item` message, rather than the older `event_msg`
`user_message`, and trims its final newline: 1,855 characters sent, 1,854 recorded.
The initial evidence postprocessor assumed the older event type and failed after
the successful native exit; checking the current message representation confirmed
the task exactly after that native newline normalization.

A subsequent supervisor probe of Wade in a fresh detached worktree exposed a
second startup boundary: Codex displays `Folder access`, `Trust this folder?`,
`1. Trust and continue`, `2. Quit`, and `enter continue · esc quit`. The old
legacy-only trust matcher rejected the caller's Enter key. The adapter now
recognizes the complete observed modal and relays actual caller keystrokes while
waiting for readiness. It never generates trust approval; partial or unknown
dialogs remain blocked under the same startup deadline. Unit tests cover the
Trust and Quit selections, incomplete/unknown screens, and the legacy prompt.
Nested PTY coverage verifies no task/event before an explicit caller Enter, then
normal Plan startup. The sanitized native trust capture is `trust.txt` beside
the current-screen fixtures.

The supervisor then completed a separate actual Wade consumer probe with
candidate Crossby and Wade source on `PYTHONPATH`: `run_interactive_planning_session()`
in a freshly bootstrapped detached Git worktree, `gpt-6.1-sol`/high, sandbox
workspace-write, network disabled, and on-request approvals. The caller
explicitly pressed Enter at the observed trust modal. Native Plan activated,
one full Wade task arrived, and the planner reached `wade plan-session check`
(`IN_WORKTREE`). The caller answered the native question with `Finalize`.
The native planner produced the final greeting repair plan, imported it through
`wade plan-session done --from-stdin`, and obtained an independent review using:

```sh
wade review plan .wade/plans/PLAN.md --ai codex --model gpt-6.1-sol \
  --effort high --mode headless --sandbox
```

The first review launch failed under the host sandbox; retrying with approved
host execution kept the reviewer itself sandboxed and returned no material
findings. No self-review acknowledgement substituted for the external review.
`wade plan-session done` then validated the reviewed plan; implementation was
declined, `/exit` returned 0, and the actual parent collector received one
completed, reviewed plan. Independent recollection confirmed the handoff, one
initial task, native Plan/model/high context, and unchanged `greeting.py`.
The supervisor retained `215-wade-evidence.json`, native session
`01a13a03-226d-7872-8764-82175565cd42`, and completed Wade handoff
`3f17a75a-1970-42a9-b10d-a314bd0059ae` under `/tmp/crossby-owned`.
This consumer probe exercised native launch/import/review/done/collection; it
created no provider issues or PRs and did not update installed packages.

The bootstrap repair plan and independent headless reviews are separate from
the two real native planning proofs. The current model was not run on CLI
0.154.0, which rejects it; legacy screen support is retained through
deterministic tests and the earlier live evidence. Other custom status layouts
that omit the observed model/effort/directory structure remain fail-closed.
Readiness uses the positively identified model/effort prefix; it does not scan
free footer text for loading words. An additional real native capture with
`tui.status_line=["model-with-reasoning","current-dir","git-branch"]` on branch
`feat/loading` confirms that such branch names are valid ready state. Regression
cases also cover directory, project, and thread-title text containing `loading`;
they cannot override the model readiness signal. Screens without the observed
loaded-model prefix still fail closed.

## Missing Plan footer regression (issue #217)

The successful 0.162.1 runs above do not cover every status layout. A subsequent
user retry with Crossby 0.43.1 and Wade 1.2.12 exposed two distinct failures:
at 180 columns, the adapter timed out awaiting activation; at 140 columns with
`tui.status_line=["model-with-reasoning","current-dir"]`, the task ran and Wade
readiness passed while the adapter remained in `START`. Caller keyboard input
was then rejected and no planning gate completed.

The supplied `wide-terminal.log` was reconstructed with `pyte.Screen(180, 45)`.
Its native info cell reads `• Model changed to gpt-6.1-sol high for Plan mode.`
immediately before the Codex startup banner. The empty composer and native
model/effort/directory footer are present, but the footer has no Plan label.
The supplied `compact-status-screen.txt` shows tool activity, Wade readiness,
`• Working (27s • esc to interrupt)`, and an empty composer with the minimal
footer and no Plan label. Sanitized captures are
`plan-notice-no-footer.txt` and `working-no-plan-footer.txt` in the existing
0.162.1 fixture directory. Paths/session identifiers are replaced; native UI
wording and relevant layout are retained.

Before the production change, replaying the wide raw terminal frames left the
original state machine in `PLAN`. Separately, a confirmed task paste followed
by the real compact working capture left it in `START`. This reproduction
separates activation proof from submission acknowledgement; it does not claim
that an offline replay completed native planning.
The supervisor also recovered the original Wade task from its preserved prompt
file and replayed the complete compact raw transcript. The old state machine
remained in `START` with only `PLAN_READY`; the candidate reached `ACTIVE` with
exactly `PLAN_READY` and `MESSAGE_SUBMITTED`, for complete frames and 1-, 4,096-,
and 65,536-byte delivery. This uses the original prompt rather than substituting
a short task that cannot match its real paste placeholder.

Activation now accepts the observed Plan footer or that exact native notice
after Crossby's `/plan` Enter. The notice must be fresh, immediately precede
the banner, match the footer's model/effort, and accompany an empty composer.
Previously visible notices, quoted/body notices, mismatched model/effort,
Default-mode notices, and modal screens cannot activate the task. This is a
bounded screen protocol, not an authenticated native event API; unobserved
notice layouts or model display-name mappings remain fail-closed.

After activation, paste confirmation still requires the native footer and
matching composer, but no longer requires the transient Plan label. Submission
acknowledgement requires the native working timer/interrupt row immediately
above the bottommost cleared composer and a recognized model/effort/directory
footer, or that same working row directly above the footer when no composer is
rendered. Task echoes and prose mentioning `esc to interrupt` are insufficient.
Legacy screen support retains its separate Plan-footer path, including an empty
composer with an adjacent native working row. A `Folder access` heading in task
text is ordinary content; the complete native trust modal remains blocked by its
dialog/composer/footer structure. No input guard,
trust decision, exactly-once submission rule, or startup deadline is removed.

Both supplied raw logs contain synchronized output markers (`CSI ?2026 h/l`).
The adapter now observes each completed synchronized redraw through the
terminal parser, including markers split across reads and multiple redraws in
one read. A complete transient activation frame therefore survives a later
frame that omits the label. Incomplete synchronized redraws never trigger
startup actions. Older unframed output retains the existing screen-read path.
`plan-notice-redraw.json` retains the supplied wide log's actual synchronized
frames and cursor operations; path/session replacements have fixed display
width so native column offsets are preserved. Tests replay those frames under
byte-split and coalesced delivery.

The nested PTY stand-in covers notice-only activation, coalesced and byte-split
redraws, footer loss during paste and only after submission, timeout and keyboard
rejection before acknowledgement, one task/event pair, resize, and terminal
restoration. Its compact footer comes from the captured minimal layout to fit
the fake's fixed window; it does not reproduce native reflow at every width.
These deterministic checks and the bootstrap implementation are not proof of
completed native Wade planning under the user's reproducing configuration.
That consumer acceptance requires a separate live run through native planning,
independent review, finalization, and collection.

The supervisor completed that separate Wade consumer gate with the candidate,
Codex 0.162.1, `gpt-6.1-sol`/high, a long disposable worktree path, and a
140-column minimal native status layout. Native session
`01a13a6f-a270-7153-89ec-b2423467827a` entered Plan, received one initial task,
emitted each startup event once, asked a native question, and produced one plan.
An independent sandboxed Sol6.1/high review completed, Wade's done gate passed,
implementation was explicitly declined, and `/exit` returned 0. The parent
collected one reviewed, completed plan; independent recollection confirmed the
handoff `ba851cc9-3328-45bb-b0fb-dd3edc631086` and unchanged `greeting.py`.
Evidence is retained in `/tmp/crossby-owned/ack-fix/native-evidence.json`.

The live run's acknowledgement still displayed the Plan footer: it proves the
complete consumer lifecycle under that layout, while the original user's exact
raw-transcript replay separately proves the missing-footer fix. An earlier
probe's outer diagnostic renderer crashed on Unicode after Wade done and before
normal exit/collection; that interrupted run is not acceptance evidence. The
passing rerun changed only that outer diagnostic renderer. Neither probe
created provider issues or PRs or changed global configuration.

PR #218 feedback exposed a separate paste-confirmation ambiguity: the native
empty-composer label can match a short task's first-line prefix. Before the
correction, a controlled nested PTY recorded an Enter byte and a transition to
`START` on a stale empty composer for the task `Ask`, before displaying its paste.
The task was sent once, but its receipt had not been confirmed. Exact-label
tasks and multiline tasks starting with the label reproduced the same false
transition in focused state tests.

The empty label is now insufficient evidence for the short-paste path. Short
prefixes such as `Ask` proceed once their distinct pasted line appears; longer
ordinary task lines also proceed normally. If the visible first line is exactly
`Ask Codex to do anything`, this text-only parser cannot distinguish it from the
untouched composer, even with continuation text. It remains in `PASTE` and fails
within the unchanged deadline without Enter or `MESSAGE_SUBMITTED`, unless a
native pasted-content placeholder independently proves receipt. The adapter
does not rewrite or retry the task and adds no message-validation restriction.
Nested PTY tests synchronize on passive parser observation of the stale frame,
then release the actual paste display and verify one-shot submission or bounded
failure, event counts, exact task content, and terminal restoration.

The same feedback identified an unsanitized `toplevel=` home path in
`working-no-plan-footer.txt`; it is now `/tmp/native-plan-fixture`. Its indentation
and screen row count are retained. The raw redraw JSON was not changed, so its
carriage returns and cursor offsets remain intact. The existing native acceptance
run is retained with its stated limits; the original user's exact transcript is
replayed again on the corrected paste guard.

A further GitHub review found a compatibility regression in running screens
without a composer. The original `origin/main` wide-status unit test used
`Working (0s • esc to interrupt)` directly above the model/effort/path footer.
The branch had added a composer to that fixture, hiding the unsupported old
shape. The unchanged original unit suite reproduced two failures (with/without
warning) and 96 passes before this correction. After adding a structural
no-composer acknowledgement branch, all 98 unchanged base tests pass.

The original wide-status test now covers both layouts. Known no-composer
working/footer screens acknowledge once with or without the transient Plan
label; task echoes, indented timer text, intervening body/modal text, and prose
about interrupt do not satisfy that native branch. The separate legacy
Plan-footer fallback is retained. Nested PTYs cover hidden composers with
native Plan and minimal footers, and preserve the original legacy stand-in's
working-row/test-banner/footer order. `NATIVE INTERACTION` is a stand-in
transport notification, not native evidence; current native-layout stand-ins
keep it above the working row and exercise both composer variants. No new live
capture or paid native planning run is claimed for this compatibility branch.

Compatibility review for this correction must compare OLD supported positive
fixtures against `origin/main`, not only the updated branch tests. The supervisor's
unchanged base test and capture copy is `/tmp/crossby-owned/ack-fix/base-tests`;
`base-tests-before.log` and `base-tests-after.log` retain the 96-pass/2-fail to
98-pass proof. Do not modify those copied tests to fit the implementation.
An AST audit found the wide-status test was the only existing unit-test body
changed in this branch; original integration positive assertions and default
prompt remain intact. The previous native gate proof is retained with its limits,
and the original user's exact transcript is replayed on this final correction.

## Deterministic checks

`./scripts/test.sh tests/unit/test_ai_tools/test_codex_terminal.py
 tests/integration/test_codex_terminal.py` exercises the state machine and real
nested PTYs with a fake native CLI. Coverage includes deferred input, duplicate
submission rejection, long/unicode messages, native keyboard handoff, window
resize, terminal query replies, trust prompts, timeout, early exit, cancellation,
exit-code propagation, and terminal restoration. Approval/sandbox combinations
are checked independently without requesting unrestricted live execution.

The PTY harness waits for the actual `MESSAGE_SUBMITTED` callback before
resizing or sending interactive keys. A fake `NATIVE INTERACTION` banner is
only output bytes, which Crossby relays before parsing: Python 3.11 CI exposed
a race where an immediate resize wrapped the fixture's 119-character footer,
then input arrived while startup was still in `START`. A controlled parse
barrier reproduced both failures with the saved error `Input interrupted
automatic Plan startup; task not retried`; event-synchronized controls entered
`ACTIVE`, relayed the key, and exited normally. The fake resize handler does
not redraw/reflow its status like the native CLI. Production's pre-acknowledgement
input guard remains intact, and existing startup/test timeouts are unchanged.
A pending-status fixture explicitly withholds the complete working status until
the parent verifies that only `PLAN_READY` has occurred; resize follows the
submission callback. Test failures include the saved startup error and event
list rather than only an exit-code mismatch.

## Codex 0.180.0 update menu

On macOS, a temporary home and Codex version cache advertised a simulated
update to 9.9.9. The installed Homebrew Codex binary ran under Crossby's
terminal Plan adapter at 110×36, 48×13 and 100×9. In each size, pressing
`2` for **Skip** reached the sign-in screen. The narrow terminal wrapped
the release URL and the short terminal replaced the last option with a
down arrow. The probe ended before login and installed no update.

The nested PTY test covers the rest of the sequence with a stand-in CLI.
It waits for the operator's choice before showing the ready composer,
then verifies Plan activation, one initial task and normal keyboard input.

## Codex 0.180.0 startup and first turn

The model row can now read `GPT-6.2 Sol xhigh · ~/work/project`, with a
separate row for agent navigation, shortcuts, Plan mode and warnings. The
shortcut row shrinks as the terminal narrows. Only a recognized row lets
Crossby look one line higher for the model. The Plan indicator still belongs
on the bottom line, since directory names may contain the same words.

The first model row can show `default` before the chosen effort loads.
Sending `/plan` then produced a Plan indicator but queued the task in
Default mode. On this layout Crossby waits for explicit effort or, when
the effort remains `default`, the welcome tip or introductory commands.
With both the welcome text hidden and the effort unset, the screen can
remain ambiguous until the startup deadline.

On macOS, disposable homes, Git checkouts and a loopback provider with no
credentials exercised WADE's interactive planner with Codex 0.180.0 at 45,
55, 84 and 142 columns. The cases used `gpt-6.2-sol` or `gpt-6.1-terra`
with `xhigh`. Each recorded one `PLAN_READY`, one `MESSAGE_SUBMITTED` and
one copy of the fixture prompt. The native first-turn event recorded
`collaboration_mode_kind=plan` in all four sessions. These checks stopped
before inference. The nested PTY tests also exercise keyboard handoff
and exit with the older layouts and the two-row footer.

## Scope

Interactive startup requires Codex 0.154.0 or newer on POSIX and must run on the
main thread with terminal stdin/stdout. Newer versions are not pinned:
unrecognized screens fail closed within the startup deadline without
submitting the task. The real provider run was on
macOS; Linux PTY behavior is covered by the deterministic CI suite. Windows is
unsupported for this adapter. App-server collection remains independent and
retains its 0.153.4 floor.
