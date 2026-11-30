# Agent conversations

> **Deprecated.** `crossby converse` will be removed in a later release. Install Comitia with `uv tool install comitia` and run `comitia converse` with the same flags. The deprecation notice appears on stderr even with `--quiet`. [Comitia](https://github.com/ivanviragine/comitia)

`crossby converse ASKER RESPONDER --goal "…"` lets one agent consult another. The **asker** holds the goal: it decides what to ask, judges each answer, asks follow-up questions, and ends with its final answer. The goal is never sent to the **responder**; it only answers. `crossby ask` is the single-question version.

```bash
# The asker (Claude) checks a diagnosis by questioning the responder (Codex)
crossby converse claude codex --goal "Check whether this diagnosis is sound: …"

# Script it: JSON on stdout, no live messages on stderr
crossby converse claude cursor --goal-file goal.md --max-rounds 3 --json --quiet

# Continue one that stopped on a limit, with up to 3 more answers
crossby converse --continue .crossby/conversations/20261110T201500123456 --max-rounds 3

# One question to another agent; '-' reads it from stdin
crossby ask codex "Is there a race in src/cache.py invalidate()?"
git diff | crossby ask claude -

# Instructions in the documented envelope, and a channel that must be blocked
crossby ask claude "Would you buy this?" --instructions-file persona.md --require-blocked hooks
```

How a consultation runs:

| Step | Who | Receives |
| --- | --- | --- |
| 1 | asker (new session) | the goal, plus the two markers and the message limit |
| 2 | responder (new session) | the asker's question, as written |
| 3 | asker (resumed) | the responder's answer, as written |
| 4 | responder (resumed) | the asker's next message, as written |
| … | | repeats until the asker ends with its final answer |

- Every asker reply ends with `NEXT: ASK` (send it to the responder) or `NEXT: DONE` (its final answer). A reply with no marker is sent on as a message, never taken as the answer.
- Nothing else is added to either side. The responder gets the asker's messages exactly as written (`ask` sends its question as written too), and the asker gets each answer as written. How the asker should behave, for example "challenge every point", belongs in the goal.
- `--responder-path DIR` runs the responder in its own folder, with that folder's files, instructions, skills, MCP servers and any active scene. It may have no access to the asker's files; if the asker needs to know that, say so in the goal (for example, "the responder can't see your files, so quote what it needs"). The transcript stays in the asker's project (`--path`).
- "Never sent" is routing, not secrecy: a responder sharing the asker's folder can still read the goal from the asker's `transcript.md` or any other shared file. Use `--responder-path` to keep them apart.
- `--max-rounds` (default 5) caps the asker's questions. After the last answer the asker is told to give its final answer now. If it still doesn't, the consultation stops without one (exit 2). `--timeout` (default 1800s) bounds the whole consultation, including startup.
- **Each side keeps its own session.** Every message after the first resumes that side's exact native session and carries only the newest message, so neither agent re-reads the conversation and each remembers what it already checked. Nothing is ever replayed. Resume was verified live per tool, and a build older than the one below is refused before any agent starts, with the build to upgrade to. A turn that reports no session to resume stops the consultation. `--json` gives each side's session ID.

  | Tool | Resumes with | Verified on |
  | --- | --- | --- |
  | Claude Code | `--session-id` for a new session, `--resume <id>` after | 2.1.316 |
  | Codex CLI | `codex exec resume <thread>` | 0.166.0 |
  | Cursor | `--resume <chat>` | 2026.11.05 |
  | GitHub Copilot | `--session-id <uuid>`, chosen by crossby, for a new session and to resume it | 1.0.105 |
  | OpenCode | `--session <id>` | 1.19.5 |
  | Antigravity CLI | `--conversation <id>` | 1.5.4 |

  crossby chooses the ID where the tool allows it (Claude Code, Copilot), so two agents never share a session, even when crossby itself runs inside one of those tools. A resumed turn must report the same session it was given, or it fails.
- **The responder is read-only.** Every responder turn, `crossby ask` and the `--summary` session run with the tool's own read-only profile, applied natively on every turn, resumed or not. A tool or build without a verified profile is refused before any agent starts; crossby never falls back to telling the agent not to write.

  | Tool | Read-only profile | Verified on |
  | --- | --- | --- |
  | Claude Code | a closed tool set, `--tools Read,Grep,Glob,Skill`, with hooks disabled | 2.1.317 |
  | Codex CLI | the OS `read-only` sandbox, with `approval_policy="never"` pinned and hooks disabled; it also runs outside a git repository (`--skip-git-repo-check`) | 0.166.0 |
  | Cursor | a closed tool set of read, search and list tools (`--allowed-tools`) | 2026.11.05 |
  | GitHub Copilot | `--deny-tool write --deny-tool shell` | 1.0.105 |
  | OpenCode | a session-only agent with edit, bash, subagents and questions denied | 1.19.5 |
  | Antigravity CLI | session-only settings with an empty allow list, in plan mode | 1.5.4 |

  Each profile was checked by forcing the agent to write through its file tool and its shell, and by confirming that the folder's own instructions and skills still load. The profiles also hold against ambient settings that widen them: a Codex `approvals_reviewer` that auto-approves escalations, Antigravity allow rules for commands such as `uv`, and Claude allow rules in `settings.local.json`. Read-only covers files changed through the tool's own file, edit and shell tools. It does not cover MCP servers or account connectors, web access (Codex keeps its web search), or hooks on Cursor, Copilot, OpenCode and Antigravity CLI; see [what each profile blocks](python-api.md#what-each-read-only-profile-blocks) for every channel. A read-only Claude Code or Cursor responder has no shell, so it reads with its file and search tools. The asker is the user's own agent and keeps its folder's normal unattended policy.
- **A responder in a folder with its own hooks runs them, and says so.** Only Claude Code and Codex CLI disable hooks in their read-only profile, and a hook can change any file, so a responder, `ask` or summary on Cursor, Copilot, OpenCode or Antigravity CLI that starts in a folder with its own hooks (`.cursor/hooks.json`, `.github/hooks/*.json`, `.agents/hooks.json`, OpenCode plugins) reports them in its `warnings`: `ask` prints them on stderr (stdout stays the answer, and `--json` carries them in the payload), and `converse` and `panel` print them once, next to the tools line, and journal them in `participant.ready`. To refuse instead, require the `hooks` channel blocked (`--require-blocked hooks` on `ask`); to stop the warning, use a persona folder, ask another tool, or pass `--allow-project-hooks`. User-level hooks are not inspected ([evidence](unattended-headless-verification.md#project-hooks)).
- **Nothing is cut or budgeted.** Each question and answer reaches the other side whole, and every tool reads its prompt from stdin, never from the command line, so no OS argument limit applies. The only limit is each model's own context, which its tool manages.
- The asker's final answer is its own judgment, not independent verification: check what it says it verified. Permissions a tool denied during a turn are shown under that turn in the transcript and listed in `--json`.

**Every consultation is an event journal.** crossby appends each event to `events.jsonl` in the conversation's folder as it happens, and the transcript, `--json` and `--continue` are built from it, so a UI can follow a consultation live by reading that file. Every line is one JSON object with `schema_version`, `run_id`, `seq` (1, 2, 3, …, never skipping), `ts`, `type` and `data`:

| `type` | `data` |
| --- | --- |
| `conversation.started` | `goal`, `participants` (each side's `role`, `tool`, `model`, `effort`, `folder`, `read_only`), `max_rounds`, `timeout_seconds`, `turn_timeout_seconds`, `started_at` |
| `participant.ready` | the side's facts plus the detected `version`, each channel's `restrictions` state, and any `warnings` (such as hooks in the folder) |
| `turn.started` | `turn`, `role`, `tool`, `resumed`, `session_id` |
| `turn.progress` | `turn`, `kind` (`tool_started`, `tool_completed`, `assistant_message`, or `progress` at most once a second), `elapsed_seconds`; never content |
| `turn.finished` | `turn`, `role`, `tool`, `status`, `duration_seconds`, `session_id`, `usage`, `denials`, `failure_reason`, `error` (failed turns too, and in a panel a member's turn that could not start: `failed` past the time limit, `cancelled` when stopped) |
| `message.committed` | `turn`, `role`, `tool`, `text` as relayed, `next` (`ASK`, `DONE`, `MISSING` or none), `duration_seconds`, `denials`, `usage` |
| `input.requested` / `input.resolved` | panels only: a human seat's `request_id`, `participant`, `kind` (`lead` or `member`), `turn` and `message`; then its `status`, with `error` saying why when there is no reply |
| `conversation.continued` | `previous_stop_reason`, `max_rounds` (the new total), `added_rounds`, timeouts |
| `conversation.finished` | `stop_reason`, `error`, `answered_at_limit`, `rounds`, `sessions`, `finished_at`; in a panel also `held_back` (the lead's last message was committed at the limit and not sent) |

A last line without its newline is an append the process did not finish and is ignored when reading. **`crossby converse --continue DIR`** picks up a consultation that stopped without an answer (round or time limit, a failed turn, Ctrl-C): it reads the tools, goal and folders from `DIR/events.jsonl`, both sides resume their own sessions, the side whose turn it was gets the message it was owed, and `--max-rounds` more answers are allowed; events are appended to the same journal and the transcript is rewritten. A message interrupted mid-turn is sent again to a resumed session, so that session may hold it twice. An answered consultation cannot be continued. A consultation that stops without an answer ends with the exact `crossby converse --continue DIR` command to run, on one line, and `--json` reports `continuable`. One process writes a journal at a time: it is locked from the moment a run opens it until the run ends (a crash releases it), so continuing a consultation that is still running is refused, while reading the file never waits. A fresh run never writes into a folder that already holds a journal, and a run refused before it starts leaves none behind.

crossby writes `.crossby/conversations/<timestamp>/transcript.md` (or `--output-dir`) after every message: each side's tool, model, effort and folder, both session IDs, the goal in a code fence, and every message as written under a numbered turn heading. It writes it atomically (a temp file replaced into place), so a crash, Ctrl-C or failed write never loses finished turns. Pass `--summary` to also write `summary.md`: a neutral summary covering the outcome, key findings, points of disagreement, open questions and next steps. It runs as one more managed read-only session, by default on the asker's tool with the asker's model and effort (`--summarizer-tool`, `--summarizer-model` and `--summarizer-effort` pick others), reads the whole transcript, uncut, and reuses the [handoff](handoff.md#session-handoff) transcript formatting.

Output is split for scripting: live messages and progress go to stderr; stdout gets only the asker's final answer (followed by the summary with `--summary`), or a JSON object with `--json`. In a terminal, `converse` opens with who consults whom, the limits and the transcript path, shows the elapsed time while each message is being written (as does `ask`), and prints the final answer once, since both streams share the screen. Exit codes: `0` answered, `2` stopped by the round or time limit, `1` a session failed, `130` interrupted. Neither command ever prompts.

`ask` and `converse` set `CROSSBY_CONVERSE_DEPTH` for every agent they start, the summarizer included, and both refuse to run when it is already set, so a consulted agent can't start another consultation. The variable is added to each agent's own process environment only; crossby's environment never changes, so parallel calls can't see or undo each other's. The library entry points (`crossby.api.ask`, `run_conversation`) enforce the same check. This works only if the agent's shell passes the variable through, which is typical but not guaranteed.

`crossby converse` sets each side's model and reasoning effort with `--asker-model`, `--responder-model`, `--asker-effort` and `--responder-effort`; an effort a tool or model cannot honour is refused before anything starts, and `--continue` keeps both sides' settings from the journal. A panel recipe takes `model` and `effort` on the lead and on each member.

`crossby ask` options: `--model`, `--effort`, `--timeout`, `--path`, `--instructions-file FILE` (sent in the [instructions envelope](python-api.md#python-api)), `--require-blocked CHANNEL` (repeatable: refuse to start unless that channel is verified blocked on the installed build), and `--allow-unverified-build` (run on a CLI older than the build crossby verified, with a warning; see below). `--json` adds which build ran, the usage it reported and every channel's restriction state to the `tool`, `status`, `answer`, `error` and `duration_seconds` keys.

Both commands accept the managed-headless tools: **Claude, Codex, Cursor, Copilot, OpenCode, Antigravity CLI**.
