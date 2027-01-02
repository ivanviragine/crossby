# Browser terminal — `crossby ui`

Run an AI tool from a web page instead of a shell:

```sh
crossby ui                 # serve the current directory, open a browser
crossby ui --path ~/work/api --port 7420 --no-open
```

Pick a tool, model, effort, autonomy and initial message in the form, hit
**Launch**, and the tool appears in an embedded terminal. It is a **real terminal**, not a log
view: the tool runs on a server-side pseudo-terminal, so its full-screen
interface, colours, keybindings, `Ctrl-C` and resize behaviour all work exactly
as they do in your shell.

**Multiple sessions, in tabs.** Launch again for another session — each gets its
own tab, its own terminal and its own PTY, and they run side by side. Every
session streams over a single connection, so the tab count is not limited by the
browser's per-origin connection cap.

**Each session picks its own folder.** The **Folder** control browses the
directories the server allows and launches the tool there, so one UI can drive
several projects at once. When sessions span more than one folder, the tabs say
which is which. Your last choice is remembered between visits.

By default that is `--path` and everything beneath it. `--allow-dir` adds more
trees:

```sh
crossby ui --path ~/work --allow-dir ~/oss --allow-dir ~/scratch
```

Only the operator sets those roots. The page browses and launches **within** them
and cannot reach outside — a request for anything else is refused, symlinks
included, because containment is checked against the resolved path.

**Limits before you start.** *Check limits* below the tool reads how much of the
account's allowance is used and when it resets. It contacts the provider only
when you press it.

**Hand off to another tool.** With a session open, pick another installed tool
under *Hand off to*. A new tab runs [`crossby handoff`](handoff.md) for that
folder. The first tool writes a summary, which is one AI request, and the second
opens with it. The tab asks which session to use when there are several.

**Reloading the page does not lose your work.** Sessions live on the server, so
a refresh reattaches to everything still running and repaints each tab from its
scrollback.

**Stop vs close.** *Stop this session* ends the tool but keeps the tab so you can
read the final output; the tab's **×** closes it (stopping it first if it is
still running).

The form is generated from each adapter's declared capabilities, so a tool only
ever offers what it actually supports — no effort selector on Copilot, no YOLO
rung on OpenCode, no plan mode on Codex, and the sandbox and network controls
only where a tool honours them. Leave the sandbox and network selectors at
their defaults to keep Cursor’s sandbox choice and Codex’s network setting.
Select an explicit value to override it for the launch.

**Autonomy** is one choice rather than a row of checkboxes, matching
`crossby launch`: plan mode is exclusive, and the rest form a ladder.

| Rung | What the tool may do |
| --- | --- |
| Ask before acting | Prompts for edits and commands (default). |
| Plan only | Native plan mode — proposes, changes nothing. |
| Auto-accept edits | Edits apply without asking; commands still prompt. |
| Auto | The tool's own classifier decides what needs asking (Claude only). |
| YOLO | No permission prompts at all. |

**Closing a tab asks first** when the session is still running — the **×** sits
next to the label, and ending a live tool by a stray click is not a good trade.
Tabs of the same tool are numbered so two Claude sessions are distinguishable.

**Switching tabs:** `Cmd`/`Ctrl` + `1`–`9` (9 is the last tab). Each tab shows
its number.

`Cmd` is the right modifier for a terminal UI: macOS never delivers it to the
tool, so it cannot collide with the tool's own bindings the way `Ctrl-` and
`Option-` would. This is confirmed working in ordinary Chrome on macOS.

Some browsers do claim `Cmd`/`Ctrl` + a digit for their own tab strip, so a
second binding is registered for those: `Cmd`/`Ctrl` + `Alt` + `1`–`9`, which
nothing reserves. Use whichever your browser leaves free.

Installing the page as an app window (Chrome ▸ **Cast, save and share** ▸
**Install page as app**) drops the browser chrome and removes any doubt, which
is worth doing if you use the UI regularly.

**Scope in this release.** The UI launches sessions and lets you interact with
them. Scene selection, profiles, resume and transcript capture are not wired into
it yet; use the CLI for those.

## Security

The server spawns AI tools with access to your filesystem, so it is locked down
by default:

| Control | Behaviour |
| --- | --- |
| Binding | Loopback only. A non-loopback `--host` is refused outright. |
| Token | The printed URL carries a random access token; every request needs it. **Treat the URL as a secret.** |
| DNS rebinding | Requests whose `Host` header is not loopback are rejected. |
| Cross-origin | Any request carrying a foreign `Origin` is rejected. |
| Static assets | The page shell (HTML/CSS/JS) is served unauthenticated — it holds no secrets and does nothing without a token — but still only same-origin. |
| Working directory | Sessions run only at or below `--path` and any `--allow-dir`, checked against the resolved path so symlinks cannot escape. |
| Concurrency | Capped at 16 live sessions per server. |

There is no multi-user mode, no remote access, and no authentication beyond the
token. Do not expose it through a tunnel or reverse proxy.

**Platform.** Requires POSIX pseudo-terminal support (macOS, Linux, WSL).
Windows would need a ConPTY backend, which crossby does not ship yet — the
command fails with a clear message rather than degrading silently.

## What has been verified

Verified against the real CLIs — **Claude Code** and **Codex**, signed in as
usual — covering startup, trust prompts driven by arrow keys, streamed answers
with syntax highlighting, `Ctrl-C` interrupting a reply, resize with the tool
re-wrapping its output, and clean exit.

Also exercised against real full-screen TUIs (`vim`, `top`, `less`) for
alternate-screen rendering, self-driven repaint, mouse reporting, and resize
confirmed against the running program's own `columns`/`lines`.

**Not yet exercised: first-run sign-in.** Interactive login, OAuth browser
redirects and device-code prompts have not been tested through the browser
terminal. Authenticate the tool once in a normal shell first. If a tool opens a
browser during login, it opens on the machine running the server.

**Reattaching forces a redraw.** Replayed scrollback is a cushion, not a
transcript: a tool with an idle animation (Codex emits ~10.8 KB/s doing nothing)
pushes real output out of the buffer within seconds. On reattach the page nudges
the terminal size, which makes the tool repaint from its own state.

## Join a terminal started by an application

An application can use [the Python API](python-api.md#attach-to-a-running-terminal)
to open one managed terminal. Its private attachment page uses the same
terminal emulator, resize handling and replay as `crossby ui`. The launcher,
directory browser and session manager are unavailable. The command keeps
running in the original CLI if you close the page. Reload to reconnect or
reopen the terminal from the application. Anyone holding the link can type
into the command, so keep it private.
