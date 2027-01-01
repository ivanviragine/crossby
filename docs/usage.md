# Account limits

See how much of each coding tool's quota you have used, in the terminal, the
macOS menu bar or on your phone. For usage recorded across projects, see
[usage history](usage-history.md).

```bash
crossby usage
crossby usage --tool claude --tool grok --json
```

Read the signed-in account's quota windows for Claude Code, Codex, GitHub Copilot,
Antigravity CLI, and Grok Build. Cursor has its own row and shows the plan
reported by the standalone Cursor CLI. The terminal groups windows by tool and shows the
time until each reset. Usage above 80%, 90%, and 95% gets one, two, and three
warning icons, respectively. JSON output includes the source and observation time
for each reading. Each detected tool reports its own availability, so one failed query
still leaves the other readings visible. Tools whose CLI is not installed are
omitted unless explicitly requested with `--tool`; if no supported CLI is
installed, the command exits non-zero and prints `No supported AI CLIs found.`
(or `[]` with `--json`). The command exits successfully if at least
one tool reports quota or a plan, including a plan-only Cursor reading. When a provider reports the used and total amounts,
Crossby shows them alongside the percentage and labels the provider's unit.

To estimate how many comparable runs fit within the included quota, specify a
native model and the workflow name used in your recorded usage history.

```bash
crossby usage --tool grok --model composer-2.5 --workflow review
```

Use `--directory` for the native launch directory and pass `--effort` or
`--diff-lines` when the recorded workload uses them. The preview makes no model
calls. Its estimate needs a verified quota window and comparable measurements.
See the [capacity preview guide](usage-history.md#previewing-quota-for-a-candidate).

Claude Code can report rolling quotas or spend limits, depending on the account.
Crossby asks Claude for structured usage without starting a model turn and falls
back to `/usage` on older clients. For a signed-in Claude.ai subscription, try
`crossby usage --tool claude --model claude-sonnet-5.6` to preview the shared
and model-specific limits. Paid spend and text-only readings cannot establish
included capacity. Codex reports monthly credits or spend limits
when the account provides them.

To see Cursor's used amount and included limit when its dashboard reports them,
save the `GetCurrentPeriodUsage` JSON response body from the signed-in billing
dashboard's Network tab. Pass the response body alone to Crossby.

```bash
crossby usage --tool cursor --tool grok --cursor-usage-file cursor-usage.json
```

The Cursor row is marked as a saved reading and requires a current billing
period. An X Subscription can share a weekly quota across the two clients.
[Billing dashboard](https://grok.com/dashboard/billing) · [Usage and limits](https://docs.grok.com/build/agents-window/help/models-and-usage/usage-limits)

## macOS menu bar and phone view

The strip shows `session/overall%` for each tool. The number turns amber above
80%, orange above 90% and red above 95%. Click it for every window, its reset time and a
link to the provider's own usage page. Readings refresh every five minutes
and shortly after your Mac wakes.

The [menu bar app](../macos/CrossbyUsageBar/README.md)
requires macOS 14+, Swift 6 Command Line Tools (`xcode-select --install`),
and `crossby` on its `PATH`. The default installer uses Git to fetch sources.

```bash
crossby bar install
# or without cloning:
curl -fsSL https://raw.githubusercontent.com/ivanviragine/crossby/main/macos/CrossbyUsageBar/install.sh | bash
```

The app builds locally and displays quota readings from `crossby usage`.
For a read-only view on iOS or Android, deploy the optional [Cloudflare Worker
and D1 relay](../relay/README.md)
and pair the device with the Mac app. The Mac app must be running to refresh
the mobile readings.
