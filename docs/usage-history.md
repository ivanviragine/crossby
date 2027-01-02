# Shared usage history

`crossby stats --all-projects` summarizes completed attempts reported by apps
that use Crossby's usage API. Filter by project or worktree with
`--project PATH`. The `--since` and `--until` options use UTC dates and filter
by start time. The first date is inclusive and the second is exclusive.
`--json` returns the individual records, their accounting scope, and the
number of invalid records skipped by the report.

On Unix the database lives at `${XDG_STATE_HOME:-~/.local/state}/crossby/usage/history.sqlite3`.
On Windows it lives at `%LOCALAPPDATA%\crossby\usage\history.sqlite3` and
inherits the profile directory's access controls.
It stores run metadata and reported counters. The original app owns prompts,
transcripts, and workflow state. Linked Git worktrees share a project key.
Separate clones keep separate keys. Repositories with a separate Git metadata
directory use that shared directory as their project key where there is no
conventional checkout root.

## Recording from an app

Use the public types and functions from `crossby.api`. The originating app
generates a globally unique ID when each provider attempt starts and propagates
it to any wrapper or journal that will report the same attempt. A retry gets a
new ID. Emit a record when the attempted invocation finishes, including failed
or cancelled attempts and their usage when available. Keep preflight refusals
and other operations that launch no provider out of the history.

```python
from crossby.api import (
    RunUsage,
    UsageAttempt,
    UsageHistoryError,
    record_usage_attempt,
    resolve_usage_project,
)

try:
    record_usage_attempt(
        UsageAttempt(
            attempt_id=attempt_id,
            app="my-app",
            workflow="review",
            project=resolve_usage_project(repository_root),
            working_dir=working_dir.resolve(),
            tool="codex",
            started_at=started_at,
            finished_at=finished_at,
            outcome="succeeded",
            usage=RunUsage(scope="invocation", source="native-json", input_tokens=0),
        )
    )
except UsageHistoryError as error:
    logger.warning("Could not record usage history: %s", error)
```

Use timezone-aware timestamps and only report metrics that the provider
returned. Use `scope="session"` for cumulative snapshots. The first write for an
attempt ID is kept, so replay can use the same ID. `query_usage_attempts` returns
a report with matching attempts and a count of any unreadable rows.

## Previewing quota for a candidate

Run the quota preview from the terminal with the native model and the name of a
workflow recorded by your app.

```bash
crossby usage --tool grok --model composer-2.5 --workflow review
crossby usage --tool grok --model composer-2.5 --workflow review --json
```

The preview estimates whole runs available on the included quota. Each count
uses the remaining amount divided by the measured charge of one comparable run.
The overall estimate uses the smallest count across the applicable windows. It
is unavailable when a required window lacks sufficient evidence. A current
exhausted window gives zero included runs. JSON includes `estimated_runs_left`
on the preview and on each matched window.

Apps can use `preview_capacity` from `crossby.api` with one or more `CapacityTarget`
objects. Pass the directory where the native command will run and the concrete
tool, model, and effort. Candidates that share a native launch scope reuse
one account snapshot per preview. The API makes no model calls.

For each candidate, the preview reports the provider source and time, the
quota windows Crossby could bind to the launch, and the most constraining
window. Included quota and reported paid usage have separate fields. A
window's remaining percentage describes headroom. The estimate, when
available, describes the consumption of similar runs in that window's units.
Apply your own eligibility, freshness, and paid-usage policy before selection.

For Claude Code, use an explicit supported Sonnet or Opus model, such as
`claude-sonnet-5.6`. Crossby checks that the Claude.ai login stays the same
around the structured usage read and matches the account in that session.
Both the five-hour and weekly limits must report usage and reset times.
Sonnet and Opus share these limits. Each also observes its own weekly cap
when present. A switch between models cannot bypass an exhausted shared limit.

Claude pool keys apply within one preview. They do not support charge sampling
or historical run estimates. Custom credentials, cloud routes, unknown limits,
and text-only `/usage` readings leave capacity unverified. Enterprise spend
and paid extra usage remain separate from included quota.

Crossby can bind an included model on supported Grok Build weekly plans and
an explicit model in a native Antigravity CLI group to their reported pools.
Composer 2.5 Fast binds for plans that offer it. Grok delta attribution
requires a verified individual account and plan.
For older Antigravity replies with group names and no model list, only
members verified for those named groups are eligible.
An Antigravity pool key applies within the preview and launch directory only,
because the quota command omits a stable account identity. Unverified model-to-pool mappings
from other tools are informational. Custom launches and resumed sessions
need their own binding evidence.

For a sampled run, capture a preview immediately before and after the same
managed launch. Include its working directory in the recorded attempt.
Call `measure_capacity_charges` with the completed attempt
and both previews, then include its returned charges when recording the
attempt. Pass `overlapping=True` if another invocation on that account was
active. Crossby requires a verified, unchanged pool and reset boundary before
using an account delta and excludes known overlapping attempts in history.
Check `can_measure_account_delta` before sampling. A current reading can
show headroom even when the provider omits the reset time needed for sampling.
An exhausted window can hide consumption, so its account delta is omitted.
A Grok plan change starts a new series because the percentage scale can change.
Activity from other clients can still affect deltas.

Set the same `workflow` on the target and recorded attempt to enable estimates.
Set `diff_lines` on both where diff size helps characterize a comparable run.
The estimate uses the largest comparable observed charge from the last 90
days. It requires at least three comparable account deltas, and it labels
delta-based estimates as low confidence. A fresh account can still show
headroom while the cost of a run is unknown.
The preview reports unavailable history and counts unreadable rows so callers
can account for missing evidence.

[Grok Build pricing](https://docs.grok.com/build/agents-window/models-and-pricing) ·
[Composer 2.5 pricing](https://docs.grok.com/build/agents-window/models/cursor-composer-2-5) ·
[Codex model-to-bucket mapping request](https://github.com/openai/codex/issues/36432)

## Compare usage across projects

```bash
crossby stats --all-projects
crossby stats --all-projects --group-by day
crossby stats --all-projects --group-by provider --json
crossby stats --all-projects --insights --plans ~/plans.json
crossby stats --all-projects --project . --reconcile owner.json --group-by tool
crossby stats --all-projects --project . --since 2026-12-01 --json
```

`crossby usage` shows the US monthly list price for recognized account tiers.
For a calculation, give `--plans` the billing dates and the share attributable
to this history. Specify a tier, pass `--detect-plans` for the current period,
or override the price with `fee_usd`. The report labels each source.

Crossby reports metadata recorded by apps using the shared usage API. Linked
Git worktrees share a project, and reported invocation totals stay separate
from cumulative native session readings. Use `crossby stats TRANSCRIPT` or
`crossby stats --session ID --tool TOOL` to inspect one session.

Use `crossby stats --all-projects --group-by day --json` for UTC buckets.
Other dimensions include project, app, workflow, tool, effort, provider, basis
and version. The legacy model field is the label supplied by the caller.
Use requested_model for the configured model, observed_model for the model in
the response and route for the companies indicated by the launch settings.
Old attempts may lack those fields. A configured route does not prove which
company served or billed the request. Each field counts contributing invocations over
all attempts. Elapsed p90 uses nearest rank. Mixed-model calls stay in one group.
USD is the amount the tool reported. The list basis indicates a list-price
equivalent. Unknown, mixed and list bases cannot establish an invoice.
Provider labels come from the native response. A route or tool name alone cannot
tell you who billed a call. Reasoning and cache tokens may overlap other counters.

For native details use `AskRequest(usage_details=True, ...)` and copy
`result.usage.model_dump()` into RunUsage. Read with
`query_usage_attempts(include_details=True)`. The optional SQLite table is
written in the same transaction as each new v1 record. Existing rows remain
unchanged and default history JSON keeps its original shape.

Pass a fresh `api.InteractiveUsage()` as `usage_capture` to a foreground
launch and inspect its `usage` afterwards. Claude uses a new session UUID.
For Codex, have an existing SessionStart hook forward the native session ID,
cwd and source to `api.record_codex_start`. Crossby installs no hooks.
Crossby streams the full Claude and Codex JSONL logs. It counts the last snapshot per
Claude message or the last cumulative Codex total. A read error logs the path without
transcript content. Missing or ambiguous evidence yields no reading. These snapshots are cumulative
and must be recorded with session scope.

## Check an owner subtotal against local history

In the owning checkout, export a private report from a completed review using
`magoo report 1 --json --usage-members` or
`comitia report 1 --json --usage-members`. Save it to a private file outside
the checkout. The report can contain sensitive review material and member IDs.

```sh
crossby stats --all-projects --project . --reconcile /private/path/owner.json --group-by tool
```

The owner subtotal is authoritative. The optional breakdown describes those
same dollars. It appears only for complete frozen membership when the project,
app, attempt IDs, outcomes, reported counts and per-call amounts reconcile.
An explicitly unpriced member must also be unpriced in history. Missing
prices stay unknown. A complete match covers the original review only.
Magoo follow-ups stay in the owner report. Use `--json` to inspect the
status. Incomplete, missing or conflicting evidence leaves the owner subtotal
alone. A withheld report exposes only its status. No report data is imported.

### Explain gaps in reported prices

Run `crossby stats --all-projects --insights` with any history grouping.
This view omits projects inside pytest temporary directories unless you
pass `--include-tests`. It shows known provider prices, unsuccessful attempts
(included), estimated amounts and remaining gaps separately. Zero is a price.
No estimates are saved in the ledger. Session prices are never copied to calls.

#### Source labels

**Provider** means the tool supplied a cost for the invocation, including a
reported zero. It can represent the provider's equivalent cost on a subscription.
**Calculated** means Crossby estimated the value. The next label tells you
whether it used a subscription, token rates or historical peers. Missing
measurements remain unknown. Older records can lack fields collected today.
The JSON field `groups[].cost_sources` splits the existing reported and
estimated USD subtotals by source. Do not add them to those subtotals.

#### Automatic pricing and backfill

`crossby stats --all-projects --insights --group-by tool` recalculates old and
new calls locally on every read. There is no migration. Provider amounts win,
including zero. Then an explicit subscription allocation wins, followed by
a standard API equivalent and finally a matched historical median. Each
attempt contributes once. New prices or corrections change past estimates
without changing any provider record. Use `crossby.api.usage_insights` to
read the same report, optionally filtered by app, project and UTC interval.

API equivalents use today's installed table of standard short-context text
rates, checked 2027-01-02 for [OpenAI](https://developers.openai.com/api/docs/pricing),
[Google](https://ai.google.dev/gemini-api/docs/pricing),
[Claude](https://platform.claude.com/docs/en/about-claude/pricing) and
[Grok Build](https://cursor.com/docs/models). They answer what the observed
text tokens would cost at those rates. They do not measure a subscription
charge or reconstruct historical invoices, service tiers, cache write
premiums, long-context surcharges, tool charges or discounts. Missing cache
reads count as zero. Codex JSON includes cached input, while its terminal
footer reports it separately. Native Grok ledgers include cache hits. Grok
headless result counters without totals use separate cache reads.
Reasoning tokens already included in output
are never added again. We prefer the observed model and otherwise use the
recorded model. Missing, empty, session-only and multi-model evidence
cannot generate an API comparison.

In JSON, `coverage` splits counts and percentages into provider, calculated
and unknown. Confidence counts distinguish reported prices, modeled amounts
(tokens or quota), rough allocations (time, calls or history) and unknowns.
`gaps` explains the remaining unknowns. See `calculated_api` and
`calculated_manual_api` in `cost_sources`. Only a private member export
includes the exact rate model and reference.

#### Remember prices across applications

Put this example in a personal file, adjust dates and shares, and run
`crossby stats --all-projects --insights --plans ~/plans.json --save-pricing`.

```json
{
  "plans": [
    {"tool":"codex","start":"2027-01-01","end":"2027-02-01","plan":"Plus","used_percent":40,"repeat_monthly":true}
  ],
  "rates": {"my-model":{"input":2,"output":10,"cached":0.1}}
}
```

This creates `$XDG_CONFIG_HOME/crossby/pricing.json` (default
`~/.config/crossby/pricing.json`) once. The apps read it offline. Edit
that file to change or remove entries. `--plans` replaces the entire file
for one report. Either key is optional. Custom token prices are USD per
million tokens and can override a known model or price a private one.
Use `fee_usd` to override the subscription price, including zero.

Omit the tier and add `--detect-plans` at setup to remember a supported
current tier. Confirm it again if you switch subscriptions. A recurring
entry repeats the same attributed percentage from its first monthly cycle
forward, anchored to its original start day. January 31 rolls to the last
day of February and then March 31. Only use recurrence if that assumption
is reasonable, including for the current partial month. For changing fees
or shares, use separate non-overlapping periods instead. A rolling quota
is never treated as a monthly percentage.

#### Subscription prices

`crossby usage` displays recognized tiers with US monthly list prices.
In JSON, `plan_price` includes the price source, URL and date checked.
The offline table covers named individual tiers from
[ChatGPT Plus](https://help.openai.com/en/articles/6950777-what-is-chatgpt-plus),
[ChatGPT Pro](https://help.openai.com/en/articles/9793128-about-chatgpt-pro-tiers),
[Grok](https://docs.x.ai/x-subscription/pricing),
[Claude](https://claude.com/pricing),
[Copilot](https://docs.github.com/en/copilot/get-started/plans),
[ChatGPT Go](https://openai.com/index/introducing-chatgpt-go/),
[Google AI](https://blog.google/products-and-platforms/products/google-one/google-ai-subscriptions/),
[Cursor](https://forum.cursor.com/t/usage-limits-detail/135512) and
[OpenCode](https://opencode.ai/console/go).
Use the exact tier, including the multiplier for Google AI Ultra. You can
supply a plan name even when the client cannot read it. For VS Code, use a
Copilot tier only for history funded by that subscription. Split the percentage
across tools sharing a subscription, including Grok and Cursor. Allocating a
full fee to each app would count the same subscription more than once.

OpenCode headless steps and fresh plan exports can report USD directly.
Incomplete step costs stay unknown. Session snapshots remain separate.
A list price can differ from your invoice due to region, discounts or taxes.

For subscription usage, pass `--plans ~/plans.json` with personal figures.
For example, this user attributed 40 percent of a $20 plan to tracked work
during December. Only use the fraction attributable to this tool and history.
Each tool must represent one account for the entire specified period.

```json
[{"tool":"codex","start":"2026-12-01","end":"2027-01-01","fee_usd":20,"used_percent":40}]
```

For a public price, replace `"fee_usd":20` with `"plan":"Plus"`. A specified
`fee_usd` always wins, even if zero. Use this override for a custom contract,
a nonmonthly period or a specific quota window. For an unknown tier, supply
the price directly. List prices use one monthly cycle from the start date to
the same date next month, clamped to the last day when necessary.

For a current billing period you can omit both fields and ask Crossby to
read the account tier. Use your own dates and attributed percentage.

```json
[{"tool":"codex","start":"2026-12-01","end":"2027-01-01","used_percent":40}]
```

```sh
crossby stats --all-projects --insights --plans ~/plans.json --detect-plans
```

Only `--detect-plans` queries installed tools during stats, and only for
entries without a tier or fee. Conflicting tiers and missing prices require
an explicit choice. Detection never infers the share of a monthly fee from
a short quota window. For past months, supply the historical price or
explicitly choose a tier to model at the current table price.

Use the same period for both figures. A weekly or five-hour meter cannot
stand in for monthly usage. UTC start days are inclusive and end days exclusive.
Overlapping periods for one tool are rejected. The $8 budget in this example
is divided over all tracked tool calls starting in the period before filters,
weighted by positive invocation totals when complete. A missing total can
use input plus output tokens. Cache and reasoning counts are never added
a second time. When a weight is missing, the whole period uses elapsed
seconds when complete, otherwise equally. Calls with prices participate in
the denominator but retain only their reported prices. Missing history or
multiple accounts can distort allocations. This measures plan value, never
an extra charge.

To use measured percentage points instead, specify both `pool_key` and
`window_id` for a single matching quota window. Each observed point is
worth one percent of that window's fee. Other meters are ignored. Missing
measurements receive no quota allocation.

Remaining gaps may use the median of at least five priced calls sharing the
app, workflow, tool, model, effort, outcome, provider, route and observed
model set in full local history with a single known basis. Calls can vary in
size. These are rough estimates. Check `methods` and `estimate_bases` in JSON.
Use `--json --estimate-members` only for trusted local integrations such as
WADE. The resulting snapshot can include attempt IDs, plan names and fees.
Keep it private. Each estimated member names the calculation method,
`cost_source` and `price_source`. Public prices also identify the plan source,
reference URL and date checked.
Regenerate it after adding history or changing a plan.
