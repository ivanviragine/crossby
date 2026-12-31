"""Antigravity CLI (agy) adapter — terminal agent, distinct from the Antigravity IDE."""

from __future__ import annotations

import json
import math
import subprocess
import time
import warnings
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar

from crossby.ai_tools.base import AbstractAITool
from crossby.ai_tools.plan_mode import (
    PlanInteractionHandler,
    parse_plan_question_options,
    validate_plan_option_selection,
)
from crossby.handoff.models import ConversationTranscript, SessionRef
from crossby.handoff.readers import antigravity_cli as antigravity_cli_reader
from crossby.models.ai import (
    AIToolCapabilities,
    AIToolID,
    AIToolType,
    EffortLevel,
    HeadlessCapability,
    HeadlessEventKind,
    HeadlessFailureReason,
    HeadlessInteractionMode,
    HeadlessModeCapability,
    HeadlessNativeOutput,
    HeadlessNativeTransport,
    HeadlessPromptTransport,
    HeadlessSessionRequest,
    HeadlessSessionResult,
    HeadlessTerminalStatus,
    HookOutputDialect,
    HookStopDialect,
    OwnedWorkspaceLayout,
    PlanArtifactLocation,
    PlanArtifactSource,
    PlanCommandPolicySupport,
    PlanInteraction,
    PlanInteractionKind,
    PlanInteractionOutcome,
    PlanInteractionResponse,
    PlanInteractionSupport,
    PlanLaunchApprovalMode,
    PlanModeActivation,
    PlanModeCapability,
    PlanRequestBehavior,
    PlanSessionBinding,
    PlanSessionRequest,
    PlanSessionResult,
    PlanSessionTransport,
    RestrictionChannel,
    RestrictionState,
    TokenUsage,
)

if TYPE_CHECKING:
    from crossby.ai_tools.headless import HeadlessRuntimeContext

# agy bakes reasoning effort into the model ID and rejects a separate --effort on
# an already-suffixed model, while a bare Gemini base model *requires* an effort.
# Only these base families require/encode effort (verified via `agy models` + live
# probing); every other catalog model launches bare and ignores effort. Per-model
# tiers differ: gemini-helium, gemini-4-neon and gemini-4-hydrogen accept low/medium/high/xhigh,
# gemini-4-carbon, gemini-4-argon and the flash families accept low/medium/high,
# and gemini-3.1-pro accepts only low/high. From the Claude 5.5 generation on, agy
# lists Claude models effort-expanded too (claude-opus-5-5-low/-medium/-high); the
# older claude-*-4-6 and orchestrator IDs stay bare. Bases that left the catalog (gemini-4-argon,
# gemini-3.5-flash) keep their tiers so a stored config still launches with a
# valid encoded effort for as long as agy accepts the model.
_ANTIGRAVITY_CLI_EFFORT_TIERS: dict[str, tuple[EffortLevel, ...]] = {
    "gemini-helium": (EffortLevel.LOW, EffortLevel.MEDIUM, EffortLevel.HIGH, EffortLevel.XHIGH),
    "gemini-4-neon": (EffortLevel.LOW, EffortLevel.MEDIUM, EffortLevel.HIGH, EffortLevel.XHIGH),
    "gemini-4-hydrogen": (EffortLevel.LOW, EffortLevel.MEDIUM, EffortLevel.HIGH, EffortLevel.XHIGH),
    "gemini-4-carbon": (EffortLevel.LOW, EffortLevel.MEDIUM, EffortLevel.HIGH),
    "gemini-4-argon": (EffortLevel.LOW, EffortLevel.MEDIUM, EffortLevel.HIGH),
    "gemini-3.8-flash": (EffortLevel.LOW, EffortLevel.MEDIUM, EffortLevel.HIGH),
    "gemini-3.7-flash": (EffortLevel.LOW, EffortLevel.MEDIUM, EffortLevel.HIGH),
    "gemini-3.6-flash": (EffortLevel.LOW, EffortLevel.MEDIUM, EffortLevel.HIGH),
    "gemini-3.5-flash": (EffortLevel.LOW, EffortLevel.MEDIUM, EffortLevel.HIGH),
    "gemini-3.1-pro": (EffortLevel.LOW, EffortLevel.HIGH),
    "claude-opus-5-5": (EffortLevel.LOW, EffortLevel.MEDIUM, EffortLevel.HIGH),
    "claude-sonnet-5-5": (EffortLevel.LOW, EffortLevel.MEDIUM, EffortLevel.HIGH),
}

# These suffixes are part of the exact provider model ID, not a reasoning
# effort that Crossby may rewrite. Keep this separate from the effort
# table so a caller-supplied effort remains irrelevant for these fixed IDs.
_ANTIGRAVITY_CLI_FIXED_SUFFIX_MODELS = frozenset({"gpt-oss-120b-medium"})

# Effort suffixes that may appear on a stored model ID. ``agy models`` lists
# low/medium/high (and xhigh for Gemini 4 Neon/Hydrogen), while a hand-written
# config could also carry an unsupported ``-xhigh``/``-max`` suffix; recognizing
# them lets resolve_effort_model snap to a valid tier instead of passing through.
_EFFORT_SUFFIXES: dict[str, EffortLevel] = {
    "-low": EffortLevel.LOW,
    "-medium": EffortLevel.MEDIUM,
    "-high": EffortLevel.HIGH,
    "-xhigh": EffortLevel.XHIGH,
    "-max": EffortLevel.MAX,
}
_AGY_STREAM_EVENT_KINDS = frozenset({"init", "step_update", "result"})
# Session-only settings (never saved) for a read-only turn: an empty allow list.
_READ_ONLY_SETTINGS = '{"permissions":{"allow":[]}}'
# The same, with search and read commands allowed. agy has no search or list
# tool of its own in a headless session, so without these it can only read
# files whose paths it already knows. An allow rule matches the start of a
# command line: ``grep x > out`` and ``ls && touch out`` both ran and wrote
# under this list (1.5.7), so the session is no longer write-proof.
_SEARCH_COMMANDS = (
    "rg",
    "grep",
    "ls",
    "find",
    "cat",
    "head",
    "tail",
    "wc",
    "git grep",
    "git ls-files",
    "git log",
    "git show",
    "git diff",
    "git status",
    "git blame",
)
_SEARCH_COMMANDS_SETTINGS = json.dumps(
    {"permissions": {"allow": [f"command({name})" for name in _SEARCH_COMMANDS]}},
    separators=(",", ":"),
)


def _stream_input(prompt: str) -> str:
    """The prompt as agy's one-turn ``--input-format stream-json`` message.

    ASCII-escaped, so the line is valid JSON whatever the prompt holds,
    including a lone surrogate from a filename decoded with ``os.fsdecode``.
    """
    message = {"event": "user", "message": {"role": "user", "content": prompt}}
    return json.dumps(message) + "\n"


def _split_effort_suffix(model: str) -> tuple[str, EffortLevel | None]:
    """Split a trailing effort suffix (``-low``/``-medium``/``-high``/``-xhigh``/
    ``-max``) off a model ID.

    Returns ``(base, effort)`` when the ID ends in a known effort suffix, else
    ``(model, None)``.
    """
    for suffix, level in _EFFORT_SUFFIXES.items():
        if model.endswith(suffix):
            return model[: -len(suffix)], level
    return model, None


def _nearest_tier(effort: EffortLevel, tiers: tuple[EffortLevel, ...]) -> EffortLevel:
    """Closest supported tier to ``effort`` by ``EffortLevel`` ordinal distance.

    Ties resolve toward the *higher* tier.
    """
    order = list(EffortLevel)
    target = order.index(effort)
    return min(tiers, key=lambda t: (abs(order.index(t) - target), -order.index(t)))


def _default_effort(tiers: tuple[EffortLevel, ...]) -> EffortLevel:
    """Deterministic effort when none is supplied: ``medium`` when the model
    supports it, otherwise the tier nearest to medium (so gemini-3.1-pro → high)."""
    if EffortLevel.MEDIUM in tiers:
        return EffortLevel.MEDIUM
    return _nearest_tier(EffortLevel.MEDIUM, tiers)


class AntigravityCLIAdapter(AbstractAITool):
    """Adapter for Antigravity CLI (``agy``), the terminal surface of Google
    Antigravity 2.0. Not to be confused with ``AntigravityAdapter``, which
    launches the Antigravity IDE."""

    TOOL_ID: ClassVar[AIToolID] = AIToolID.ANTIGRAVITY_CLI
    # A persona folder's instructions and skills; verified live in a plain
    # folder (docs/unattended-headless-verification.md#persona-folders).
    OWNED_WORKSPACE_LAYOUT: ClassVar[OwnedWorkspaceLayout | None] = OwnedWorkspaceLayout(
        instructions="AGENTS.md",
        skills=".agents/skills",
        verified_version="1.5.5",
        mcp="file",
        mcp_config=".agents/mcp_config.json",
        mcp_verified_version="1.5.7",
    )
    # Verified live on the read-only floor; see
    # docs/unattended-headless-verification.md#what-read-only-blocks.
    HEADLESS_READ_ONLY_RESTRICTIONS: ClassVar[
        Mapping[RestrictionChannel, tuple[RestrictionState, str]]
    ] = {
        RestrictionChannel.FILE_EDITS: (
            RestrictionState.ENFORCED,
            '--mode plan with --settings {"permissions": {"allow": []}}',
        ),
        RestrictionChannel.SHELL_COMMANDS: (
            RestrictionState.ENFORCED,
            'commands are auto-denied under {"permissions": {"allow": []}}',
        ),
        RestrictionChannel.SHELL_WRITES: (
            RestrictionState.ENFORCED,
            'commands are auto-denied under {"permissions": {"allow": []}}',
        ),
        RestrictionChannel.HOOKS: (
            RestrictionState.NOT_ENFORCED,
            "the read-only profile leaves hooks enabled",
        ),
        RestrictionChannel.WEB: (
            RestrictionState.NOT_ENFORCED,
            "the search_web tool stays available",
        ),
        RestrictionChannel.READS_OUTSIDE_WORKSPACE: (
            RestrictionState.NOT_ENFORCED,
            "the file tools read any path",
        ),
    }

    # agy declares no search or list tool in a headless session, so it can only open
    # paths it already knows (docs/unattended-headless-verification.md#search-commands).
    HEADLESS_READ_ONLY_CAN_SEARCH: ClassVar[bool] = False

    # With search commands allowed, a command line that starts with one runs
    # whatever else it holds; see _SEARCH_COMMANDS.
    HEADLESS_SEARCH_COMMANDS_RESTRICTIONS: ClassVar[
        Mapping[RestrictionChannel, tuple[RestrictionState, str]]
    ] = {
        RestrictionChannel.SHELL_COMMANDS: (
            RestrictionState.NOT_ENFORCED,
            "search and read commands are allowed by name",
        ),
        RestrictionChannel.SHELL_WRITES: (
            RestrictionState.NOT_ENFORCED,
            "an allowed command's redirect, pipe or chained command can write",
        ),
    }

    def _session_mcp_file_entry(self, entry: Mapping[str, Any]) -> dict[str, Any]:
        from crossby.models.config import MCPServerConfig
        from crossby.sync.mcp import _to_antigravity_cli_entry

        return _to_antigravity_cli_entry(MCPServerConfig(**entry))

    def capabilities(self) -> AIToolCapabilities:
        return AIToolCapabilities(
            tool_id=AIToolID.ANTIGRAVITY_CLI,
            display_name="Antigravity CLI",
            binary="agy",
            tool_type=AIToolType.TERMINAL,
            # `agy update` — "Update CLI" per the tool's own help.
            update_command=("agy", "update"),
            supports_model_flag=True,
            # -p/--print/--prompt run a single prompt non-interactively and exit.
            headless_flag="--print",
            supports_headless=True,
            supports_effort=True,
            # agy models advertise up to xhigh (Gemini 4 Neon/Hydrogen); no model offers max yet.
            supported_efforts=(
                EffortLevel.LOW,
                EffortLevel.MEDIUM,
                EffortLevel.HIGH,
                EffortLevel.XHIGH,
            ),
            supports_yolo=True,
            supports_resume=True,
            supports_trusted_dirs=True,
            headless=HeadlessCapability(
                transport=HeadlessNativeTransport.HEADLESS_CLI,
                # One ``--input-format stream-json`` message on stdin, which
                # requires (and every output is served from) stream-json output.
                prompt_transport=HeadlessPromptTransport.STDIN,
                native_outputs=(
                    HeadlessNativeOutput.TEXT,
                    HeadlessNativeOutput.JSON,
                    HeadlessNativeOutput.JSONL,
                ),
                interaction_modes=(
                    HeadlessInteractionMode.UNATTENDED,
                    HeadlessInteractionMode.BROKERED,
                ),
                brokered=HeadlessModeCapability(
                    transport=HeadlessNativeTransport.HEADLESS_CLI,
                    prompt_transport=HeadlessPromptTransport.STDIN,
                    native_outputs=(HeadlessNativeOutput.JSON, HeadlessNativeOutput.JSONL),
                    supports_response_schema=True,
                    supports_resume=True,
                    successful_native_statuses=("success", "completed"),
                    terminal_event_required=True,
                    terminal_event_authoritative=True,
                    sandbox_behavior=PlanRequestBehavior.TOOL_MANAGED,
                    approval_behavior=PlanRequestBehavior.TOOL_MANAGED,
                    supported_interaction_kinds=(PlanInteractionKind.QUESTION,),
                    version_requirement=(
                        "Antigravity CLI with stream-json input and verified continuation output."
                    ),
                    verified_version="1.5.4",
                    limitation=(
                        "Questions can be brokered through conversation continuation; "
                        "permissions and native abort are unsupported."
                    ),
                ),
                supports_response_schema=True,
                # ``--conversation <id>`` continues the exact conversation.
                supports_resume=True,
                # Session-only settings with an empty allow list, in plan mode.
                supports_read_only=True,
                sandbox_behavior=PlanRequestBehavior.TOOL_MANAGED,
                approval_behavior=PlanRequestBehavior.TOOL_MANAGED,
                command_policy_support=PlanCommandPolicySupport.UNSUPPORTED,
                version_requirement=(
                    "Antigravity CLI exposing --print with --input-format stream-json, "
                    "--output-format stream-json, --json-schema, --print-timeout, "
                    "--conversation, and session-only --settings."
                ),
                # stream-json input, --conversation resume, and the read-only
                # profile were all verified live on this build (resume and
                # read-only first on 1.5.1).
                verified_version="1.5.4",
                remediation=(
                    "Upgrade Antigravity CLI to 1.5.4 or newer so --print reads its prompt as "
                    "stream-json input and resumes conversations by ID."
                ),
            ),
            plan_mode=PlanModeCapability(
                supported_launch_approval_modes=(PlanLaunchApprovalMode.YOLO,),
                activation=PlanModeActivation.CLI_ARGUMENT,
                activation_detail="Passes --mode plan before the first user turn.",
                version_requirement="Antigravity CLI exposing --mode plan.",
                verified_version="1.2.0",
                initial_prompt_after_activation=True,
                artifact_location=PlanArtifactLocation.SESSION,
                artifact_location_detail=(
                    "Crossby accepts only schema-validated structured_output bound to the "
                    "conversation ID emitted by this invocation."
                ),
                remediation=(
                    "Use run_plan_session() for structured collection, or choose Claude when a "
                    "specific filesystem output directory is required."
                ),
                transport=PlanSessionTransport.HEADLESS_CLI,
                artifact_source=PlanArtifactSource.STRUCTURED_OUTPUT,
                binding=PlanSessionBinding.CONVERSATION_ID,
                interaction=PlanInteractionSupport.RESUMABLE_CALLBACK,
                sandbox_behavior=PlanRequestBehavior.TOOL_MANAGED,
                approval_behavior=PlanRequestBehavior.TOOL_MANAGED,
                command_policy_support=PlanCommandPolicySupport.UNSUPPORTED,
                command_policy_detail=(
                    "The verified headless continuation transport exposes planning questions but "
                    "no authoritative command-permission callback or session allowlist."
                ),
            ),
            supports_accept_edits=True,
            # agy exposes a Claude-style hook system (PreToolUse/PostToolUse/
            # Pre/PostInvocation/Stop). It reads decisions as a top-level
            # {"decision": …} object (the DECISION dialect) and fails *closed*
            # on a PreToolUse hook that errors — a non-zero exit denies the tool
            # call (observed in agy integrations, e.g. cmux issue #4768 where a
            # failing PreToolUse hook blocks every tool call) — so
            # hook_fail_open_default stays False.
            supports_stop_hook=True,
            hook_output_dialect=HookOutputDialect.DECISION,
            # Inverted polarity vs every other tool: agy blocks a Stop by
            # telling the agent to *continue*. Its PreToolUse vocabulary is
            # allow/deny/ask/force_ask — "continue" is a Stop-only word there,
            # and "block" is not a word agy knows at all (it errors with
            # `unknown pre-tool hook decision "block"`).
            hook_stop_dialect=HookStopDialect.CONTINUE_DECISION,
            hook_fail_open_default=False,
            # sandboxes_writes stays False deliberately: agy exposes no verified
            # write-confinement mechanism (its ``--sandbox`` flag is a *terminal*
            # restriction, not a write jail, and crossby no longer emits it), so we
            # do NOT tell wade an out-of-worktree write is already confined — wade
            # keeps its own containment guard rather than trusting a native sandbox.
            # agy's own bundled plugin registers no PreToolUse hook, so that guard
            # is best-effort there; Stop is the reliable enforcement surface.
            sandboxes_writes=False,
        )

    def initial_message_args(self, prompt: str) -> list[str]:
        """``--prompt-interactive`` runs an initial prompt interactively and
        continues the session — the interactive-launch equivalent of an
        initial message."""
        return ["--prompt-interactive", prompt]

    def plan_mode_args(self) -> list[str]:
        """agy's ``--mode`` flag accepts ``accept-edits`` or ``plan``."""
        return ["--mode", "plan"]

    def _validate_headless_requirements(self, request: HeadlessSessionRequest) -> None:
        """Reject headless requests agy cannot preserve."""
        from crossby.ai_tools.headless import HeadlessRequestError, HeadlessUnsupportedError

        if request.effort is not None and not request.model:
            raise HeadlessRequestError(
                "Antigravity CLI requires an explicit model when effort is requested.",
                tool_id=self.TOOL_ID,
                capability=self.capabilities().headless,
            )

        if request.model is not None:
            base, suffix_effort = _split_effort_suffix(request.model)
            tiers = _ANTIGRAVITY_CLI_EFFORT_TIERS.get(base)
            if request.effort is not None and (tiers is None or request.effort not in tiers):
                raise HeadlessRequestError(
                    "Antigravity CLI cannot preserve the requested reasoning effort for "
                    f"model {request.model!r}. Choose a model with a matching native "
                    "effort tier, or omit effort.",
                    tool_id=self.TOOL_ID,
                    capability=self.capabilities().headless,
                )
            if (
                request.effort is not None
                and suffix_effort is not None
                and suffix_effort is not request.effort
            ):
                raise HeadlessRequestError(
                    "Antigravity CLI request specifies conflicting reasoning effort: "
                    f"model {request.model!r} encodes {suffix_effort.value!r}, but "
                    f"effort={request.effort.value!r}. Use a matching model suffix or omit "
                    "one setting.",
                    tool_id=self.TOOL_ID,
                    capability=self.capabilities().headless,
                )
            if (
                request.effort is None
                and suffix_effort is not None
                and request.model not in _ANTIGRAVITY_CLI_FIXED_SUFFIX_MODELS
                and (tiers is None or suffix_effort not in tiers)
            ):
                raise HeadlessRequestError(
                    "Antigravity CLI cannot preserve the model-encoded reasoning effort for "
                    f"model {request.model!r} without rewriting it. Choose a supported native "
                    "model tier or specify a matching explicit effort.",
                    tool_id=self.TOOL_ID,
                    capability=self.capabilities().headless,
                )

        if (
            request.response_schema is not None
            and request.native_output is HeadlessNativeOutput.TEXT
        ):
            raise HeadlessUnsupportedError(
                "Antigravity CLI exposes schema-constrained structured_output only through its "
                "JSON or streaming-JSON result envelope.",
                tool_id=self.TOOL_ID,
                capability=self.capabilities().headless,
            )

    def _headless_argv_for_validation(
        self, request: HeadlessSessionRequest, **_kwargs: object
    ) -> list[str]:
        """Return agy's complete command with the largest possible timeout value."""
        return self._headless_command(
            request,
            print_timeout_seconds=max(1, math.ceil(request.timeout_seconds)),
            conversation_id=request.resume_id,
        )

    def _headless_command(
        self,
        request: HeadlessSessionRequest,
        *,
        print_timeout_seconds: int,
        conversation_id: str | None = None,
    ) -> list[str]:
        """Build the exact unattended ``agy --print`` invocation.

        There is no prompt argument: the prompt is one stream-json message on
        stdin (see :func:`_stream_input`), so its size is not bounded by the
        command line. ``--print=`` takes an empty value so it cannot swallow the
        next flag. Stream-json input requires stream-json output, which also
        serves TEXT and JSON: every result is read from its final envelope,
        because plain text carries no conversation ID, native status or waiting
        state to check.
        """
        command = [
            "agy",
            *(["--conversation", conversation_id] if conversation_id is not None else []),
            "--print=",
            "--input-format",
            "stream-json",
            "--output-format",
            "stream-json",
            # agy's own whole-run bound. Crossby's outer deadline still owns
            # cleanup; this simply lets agy end its turn first when it can.
            "--print-timeout",
            f"{print_timeout_seconds}s",
        ]
        if request.response_schema is not None:
            command.extend(
                ("--json-schema", json.dumps(request.response_schema, separators=(",", ":")))
            )
        model = self.resolve_effort_model(request.model, request.effort)
        if model:
            command.extend(("--model", model))
        for path in request.trusted_dirs:
            command.extend(self.plan_dir_args(str(path)))
        if request.read_only:
            # Verified on 1.5.1 and 1.5.4: session-only --settings replace the ambient
            # permissions.allow list, so every command and file write needs a
            # permission that headless agy auto-denies. Ambient rules such as
            # command(uv) otherwise let a "read-only" turn write through a
            # command. Plan mode keeps the agent from attempting edits, because
            # agy ends a turn with no answer when it denies an action.
            settings = _SEARCH_COMMANDS_SETTINGS if request.search_commands else _READ_ONLY_SETTINGS
            if request.mcp_servers:
                # Verified on 1.5.7: agy loads the folder's .agents/mcp_config.json,
                # and a call is denied (ending the turn) unless "mcp(<server>/*)" is
                # allowed; "mcp(<server>)" and "mcp(<server>/)" do not match.
                allow = json.loads(settings)["permissions"]["allow"]
                allow += [f"mcp({name}/*)" for name in request.mcp_servers]
                settings = json.dumps({"permissions": {"allow": allow}}, separators=(",", ":"))
            command.extend(("--mode", "plan", "--settings", settings))
        return command

    def _run_headless_session(
        self,
        request: HeadlessSessionRequest,
        version: str,
        context: HeadlessRuntimeContext,
    ) -> HeadlessSessionResult:
        """Run one unattended ``agy --print`` turn and normalize its result."""
        if request.interaction_mode is HeadlessInteractionMode.BROKERED:
            return self._run_brokered_session(request, context)
        from crossby.ai_tools.headless_cli import (
            MISSING,
            capture_failure_warnings,
            complete_session,
            frame_streamer,
            non_blank_text,
            parse_json_lines,
            recognized_frame_kind,
            run_managed_command,
            usage_from,
            with_tool_steps,
        )

        output = run_managed_command(
            context,
            argv=self._headless_command(
                request,
                # --print-timeout bounds the whole run, so it must carry the
                # overall deadline. context.remaining_seconds() is clamped to the
                # idle budget, which would abort a healthy streaming turn.
                print_timeout_seconds=_whole_run_timeout_seconds(
                    context.deadline, time.monotonic()
                ),
                conversation_id=request.resume_id,
            ),
            cwd=request.working_dir,
            extra_env={"NO_COLOR": "1"},
            stdin_text=_stream_input(request.prompt),
            on_stdout_lines=frame_streamer(
                context,
                kind_of=lambda frame: recognized_frame_kind(
                    frame, field="event", recognized=_AGY_STREAM_EVENT_KINDS
                ),
                provenance_of=lambda frame: {"conversation_id": _agy_conversation_id(frame)},
            ),
        )
        warnings = capture_failure_warnings(output)
        if output.overflowed or output.undecodable:
            return context.complete(
                HeadlessTerminalStatus.INVALID_OUTPUT,
                exit_code=output.returncode,
                warnings=warnings,
            )
        conversation_id: str | None = None
        envelope: dict[str, Any] | None = None
        frames = parse_json_lines(output.stdout)
        if frames is None:
            return context.complete(
                HeadlessTerminalStatus.INVALID_OUTPUT,
                exit_code=output.returncode,
                warnings=(*warnings, "Antigravity CLI emitted malformed streaming JSON."),
            )
        # Progress and provenance were already emitted live by the streamer,
        # which never copies agy's streamed response text deltas.
        saw_result = False
        # Every tool step that finished, by its index: a step is reported more than once.
        tool_steps: set[Any] = set()
        for frame in frames:
            step = frame.get("step_update")
            if (
                isinstance(step, dict)
                and step.get("step_type") == "tool"
                and step.get("state") in {"DONE", "ERROR"}
            ):
                tool_steps.add(step.get("step_index"))
            observed_conversation_id = _agy_conversation_id(frame)
            context.validate_provenance(conversation_id=observed_conversation_id)
            conversation_id = conversation_id or observed_conversation_id
            if saw_result:
                warning = (
                    "Antigravity CLI emitted multiple final result envelopes."
                    if non_blank_text(frame.get("event")) == "result"
                    else "Antigravity CLI emitted a frame after its final result envelope."
                )
                return context.complete(
                    HeadlessTerminalStatus.INVALID_OUTPUT,
                    exit_code=output.returncode,
                    conversation_id=conversation_id,
                    warnings=(*warnings, warning),
                )
            if non_blank_text(frame.get("event")) == "result" and isinstance(
                frame.get("result"), dict
            ):
                envelope = frame["result"]
                saw_result = True
        if envelope is None:
            return context.complete(
                HeadlessTerminalStatus.INVALID_OUTPUT,
                exit_code=output.returncode,
                conversation_id=conversation_id,
                warnings=(*warnings, "Antigravity CLI did not emit its final result envelope."),
            )

        # An error envelope ("authentication failed or timed out", "invalid
        # model selection …") names no conversation, so keep its wording first.
        context.note_failure_evidence(non_blank_text(envelope.get("error")))
        conversation_id = _agy_conversation_id(envelope) or conversation_id
        if conversation_id is None:
            return context.complete(
                HeadlessTerminalStatus.INVALID_OUTPUT,
                exit_code=output.returncode,
                warnings=(*warnings, "Antigravity CLI output omitted conversation_id."),
            )
        if request.resume_id is not None and conversation_id != request.resume_id:
            return context.complete(
                HeadlessTerminalStatus.INVALID_OUTPUT,
                exit_code=output.returncode,
                conversation_id=conversation_id,
                warnings=(
                    *warnings,
                    "Antigravity CLI reported a different conversation than the one crossby "
                    "resumed.",
                ),
            )
        context.set_provenance(conversation_id=conversation_id)
        denied = envelope.get("denied_actions")
        if isinstance(denied, list) and denied:
            # Native entries name untrusted actions; keep only the count.
            context.add_denial(
                f"Antigravity CLI denied {len(denied)} action(s) that needed a permission "
                "headless mode cannot grant"
            )
        if _agy_waiting(envelope):
            # Nobody can answer: route the native question through the runtime's
            # unattended policy, which fails the session rather than waiting.
            try:
                interaction = _agy_interaction(envelope, conversation_id)
            except ValueError:
                return context.complete(
                    HeadlessTerminalStatus.INVALID_OUTPUT,
                    exit_code=output.returncode,
                    conversation_id=conversation_id,
                    warnings=(*warnings, "Antigravity CLI emitted malformed interaction data."),
                )
            context.interact(interaction)

        schema_echo = envelope.get("json_schema", envelope.get("schema"))
        if isinstance(schema_echo, str):
            try:
                schema_echo = json.loads(schema_echo)
            except ValueError:
                schema_echo = None
        if request.response_schema is not None and schema_echo != request.response_schema:
            return context.complete(
                HeadlessTerminalStatus.INVALID_OUTPUT,
                exit_code=output.returncode,
                conversation_id=conversation_id,
                warnings=(*warnings, "Antigravity CLI did not echo the requested schema exactly."),
            )
        native_status = _agy_status(envelope)
        if not _agy_success(envelope):
            warnings = (
                *warnings,
                f"Antigravity CLI ended with native status {native_status or 'unknown'!r}.",
            )
        # Stripped as the plain-text wire was; agy ends ``response`` with a newline.
        response_text = (non_blank_text(envelope.get("response")) or "").strip() or None
        # When agy denies an action it ends the turn with an empty response
        # (verified on 1.5.1 and 1.5.4): that is a refusal, not an answer.
        silenced = (
            isinstance(denied, list)
            and bool(denied)
            and response_text is None
            and envelope.get("structured_output") is None
        )
        if silenced:
            context.note_failure_evidence(reason=HeadlessFailureReason.ACTION_DENIED)
        return complete_session(
            context,
            request,
            status=(
                HeadlessTerminalStatus.SUCCEEDED
                if _agy_success(envelope) and output.returncode == 0 and not silenced
                else HeadlessTerminalStatus.FAILED
            ),
            exit_code=output.returncode,
            response_text=response_text,
            native_object=envelope,
            structured_output=envelope.get("structured_output", MISSING),
            native_status=native_status,
            conversation_id=conversation_id,
            usage=with_tool_steps(
                usage_from(
                    envelope.get("usage"),
                    total="total_tokens",
                    input_tokens="input_tokens",
                    output_tokens="output_tokens",
                    cached="cache_read_tokens",
                    session_id=conversation_id,
                ),
                len(tool_steps),
            ),
            warnings=warnings,
        )

    def _run_brokered_session(
        self,
        request: HeadlessSessionRequest,
        context: HeadlessRuntimeContext,
    ) -> HeadlessSessionResult:
        """Continue exact native questions under one runtime and nine invocations."""
        from crossby.ai_tools.headless_cli import (
            MISSING,
            BoundedProgress,
            ResumableManagedCLIController,
            capture_failure_warnings,
            complete_session,
            frame_streamer,
            parse_json_lines,
            recognized_frame_kind,
            run_managed_command,
            usage_from,
        )

        owner = ResumableManagedCLIController(context)
        conversation_id = request.resume_id
        answer: str | None = None
        warnings_seen: list[str] = []
        progress = BoundedProgress(context)
        for _invocation in range(9):
            output = run_managed_command(
                context,
                argv=self._headless_command(
                    request,
                    print_timeout_seconds=_whole_run_timeout_seconds(
                        context.deadline, time.monotonic()
                    ),
                    conversation_id=conversation_id,
                ),
                cwd=request.working_dir,
                extra_env={"NO_COLOR": "1"},
                # A callback answer continues the conversation in place of the
                # original prompt, on the same unbounded stdin channel.
                stdin_text=_stream_input(answer if answer is not None else request.prompt),
                on_stdout_lines=frame_streamer(
                    context,
                    kind_of=lambda frame: recognized_frame_kind(
                        frame, field="event", recognized=_AGY_STREAM_EVENT_KINDS
                    ),
                    provenance_of=lambda frame: {"conversation_id": _agy_conversation_id(frame)},
                    progress=progress,
                ),
                controller=owner,
            )
            warnings_seen.extend(capture_failure_warnings(output))
            if output.overflowed or output.undecodable:
                return context.complete(
                    HeadlessTerminalStatus.INVALID_OUTPUT,
                    exit_code=output.returncode,
                    conversation_id=conversation_id,
                    warnings=tuple(warnings_seen),
                )
            envelope: dict[str, Any] | None = None
            frames = parse_json_lines(output.stdout)
            if frames is not None:
                results = [
                    frame.get("result")
                    for frame in frames
                    if frame.get("event") == "result" and isinstance(frame.get("result"), dict)
                ]
                if len(results) == 1 and frames[-1].get("event") == "result":
                    envelope = results[0]
            if envelope is None:
                return context.complete(
                    HeadlessTerminalStatus.INVALID_OUTPUT,
                    exit_code=output.returncode,
                    conversation_id=conversation_id,
                    warnings=(*warnings_seen, "Antigravity emitted no exact result envelope."),
                )
            emitted_id = _agy_conversation_id(envelope)
            if emitted_id is None or (
                conversation_id is not None and emitted_id != conversation_id
            ):
                return context.complete(
                    HeadlessTerminalStatus.INVALID_OUTPUT,
                    exit_code=output.returncode,
                    conversation_id=conversation_id,
                    warnings=(*warnings_seen, "Antigravity changed conversation binding."),
                )
            conversation_id = emitted_id
            context.set_provenance(conversation_id=conversation_id)
            if output.returncode != 0:
                context.emit(
                    HeadlessEventKind.TERMINAL,
                    terminal_status=HeadlessTerminalStatus.FAILED,
                )
                return context.complete(
                    HeadlessTerminalStatus.FAILED,
                    exit_code=output.returncode,
                    conversation_id=conversation_id,
                    native_status=_agy_status(envelope),
                    warnings=tuple(warnings_seen),
                )
            if _agy_waiting(envelope):
                try:
                    interaction = _agy_interaction(envelope, conversation_id)
                except ValueError:
                    return context.complete(
                        HeadlessTerminalStatus.INVALID_OUTPUT,
                        conversation_id=conversation_id,
                        warnings=(*warnings_seen, "Antigravity emitted malformed question data."),
                    )
                response = context.native_interaction_response(interaction)
                try:
                    answer = _agy_native_answer(interaction, response)
                except ValueError:
                    context.emit(
                        HeadlessEventKind.TERMINAL,
                        terminal_status=HeadlessTerminalStatus.FAILED,
                    )
                    return context.complete(
                        HeadlessTerminalStatus.FAILED,
                        conversation_id=conversation_id,
                        warnings=(*warnings_seen, "Antigravity question was not answered."),
                    )
                continue
            schema_echo = envelope.get("json_schema", envelope.get("schema"))
            if isinstance(schema_echo, str):
                try:
                    schema_echo = json.loads(schema_echo)
                except ValueError:
                    schema_echo = None
            if request.response_schema is not None and schema_echo != request.response_schema:
                return context.complete(
                    HeadlessTerminalStatus.INVALID_OUTPUT,
                    conversation_id=conversation_id,
                    warnings=(*warnings_seen, "Antigravity did not echo the requested schema."),
                )
            status = (
                HeadlessTerminalStatus.SUCCEEDED
                if _agy_success(envelope)
                else HeadlessTerminalStatus.FAILED
            )
            context.emit(HeadlessEventKind.TERMINAL, terminal_status=status)
            return complete_session(
                context,
                request,
                status=status,
                exit_code=output.returncode,
                response_text=envelope.get("response"),
                native_object=envelope,
                structured_output=envelope.get("structured_output", MISSING),
                native_status=_agy_status(envelope),
                conversation_id=conversation_id,
                usage=usage_from(
                    envelope.get("usage"),
                    total="total_tokens",
                    input_tokens="input_tokens",
                    output_tokens="output_tokens",
                    cached="cache_read_tokens",
                    session_id=conversation_id,
                ),
                warnings=tuple(warnings_seen),
            )
        context.emit(
            HeadlessEventKind.TERMINAL,
            terminal_status=HeadlessTerminalStatus.FAILED,
        )
        return context.complete(
            HeadlessTerminalStatus.FAILED,
            conversation_id=conversation_id,
            warnings=("Antigravity exhausted its nine native continuation invocations.",),
        )

    def _validate_collected_plan_requirements(self, request: PlanSessionRequest) -> None:
        """Validate model/effort pairing before preflight creates any workspace."""
        from crossby.ai_tools.plan_mode import PlanSessionUnsupportedError

        capability = self.capabilities().plan_mode
        if request.model is None or not request.model.strip() or request.effort is None:
            raise PlanSessionUnsupportedError(
                "Antigravity CLI requires an explicit model and effort for collected plan "
                "sessions.",
                tool_id=self.TOOL_ID,
                capability=capability,
            )
        if not _agy_model_encodes_effort(request.model, request.effort):
            raise PlanSessionUnsupportedError(
                f"Antigravity CLI cannot preserve effort={request.effort.value!r} with "
                f"{request.model!r}. Supply a compatible model/tier.",
                tool_id=self.TOOL_ID,
                capability=capability,
            )

    def _run_plan_session(
        self,
        request: PlanSessionRequest,
        version: str,
        interaction_handler: PlanInteractionHandler | None,
    ) -> PlanSessionResult:
        """Collect output and final cumulative usage from one exact conversation."""
        from crossby.ai_tools.headless_cli import usage_from
        from crossby.ai_tools.plan_mode import (
            PlanArtifactMalformedError,
            PlanBindingMismatchError,
            PlanInteractionRequiredError,
            PlanTransportError,
        )
        from crossby.ai_tools.plan_process import run_captured

        capability = self.capabilities().plan_mode
        assert request.model is not None and request.effort is not None

        schema: dict[str, Any] = {
            "type": "object",
            "properties": {"plan": {"type": "string", "minLength": 1}},
            "required": ["plan"],
            "additionalProperties": False,
        }
        command = [
            "agy",
            "--print",
            request.prompt,
            "--mode",
            "plan",
            "--output-format",
            "json",
            "--json-schema",
            json.dumps(schema, separators=(",", ":")),
        ]
        effective_model = self.resolve_effort_model(request.model, request.effort)
        if effective_model:
            command.extend(("--model", effective_model))
        for path in request.trusted_dirs:
            command.extend(("--add-dir", str(path)))

        conversation_id: str | None = None
        response: dict[str, Any] | None = None
        deadline = time.monotonic() + request.timeout_seconds
        for _continuation in range(9):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise PlanTransportError(
                    "Antigravity CLI plan session exceeded its timeout.",
                    tool_id=self.TOOL_ID,
                    capability=capability,
                    session_id=conversation_id,
                )
            try:
                run = run_captured(
                    command,
                    cwd=request.working_dir,
                    timeout=remaining,
                )
            except subprocess.TimeoutExpired as exc:
                raise PlanTransportError(
                    f"Antigravity CLI plan process timed out after {exc.timeout} seconds.",
                    tool_id=self.TOOL_ID,
                    capability=capability,
                    session_id=conversation_id,
                ) from None
            except (OSError, subprocess.SubprocessError) as exc:
                raise PlanTransportError(
                    f"Antigravity CLI plan process failed: {exc}",
                    tool_id=self.TOOL_ID,
                    capability=capability,
                    session_id=conversation_id,
                ) from exc
            if run.returncode != 0:
                raise PlanTransportError(
                    f"Antigravity CLI exited with status {run.returncode}.",
                    tool_id=self.TOOL_ID,
                    capability=capability,
                    exit_code=run.returncode,
                    session_id=conversation_id,
                    stderr=run.stderr,
                )
            try:
                loaded = json.loads(run.stdout)
            except json.JSONDecodeError as exc:
                raise PlanArtifactMalformedError(
                    f"Antigravity CLI output was not valid JSON: {exc.msg}",
                    tool_id=self.TOOL_ID,
                    capability=capability,
                    exit_code=run.returncode,
                    session_id=conversation_id,
                ) from exc
            if not isinstance(loaded, dict):
                raise PlanArtifactMalformedError(
                    "Antigravity CLI JSON output root was not an object.",
                    tool_id=self.TOOL_ID,
                    capability=capability,
                    exit_code=run.returncode,
                    session_id=conversation_id,
                )
            response = loaded
            emitted_id = _agy_conversation_id(response)
            if not emitted_id:
                raise PlanArtifactMalformedError(
                    "Antigravity CLI output omitted conversation_id.",
                    tool_id=self.TOOL_ID,
                    capability=capability,
                    exit_code=run.returncode,
                    session_id=conversation_id,
                )
            if conversation_id is not None and emitted_id != conversation_id:
                raise PlanBindingMismatchError(
                    "Antigravity CLI continuation changed the captured conversation ID.",
                    tool_id=self.TOOL_ID,
                    capability=capability,
                    exit_code=run.returncode,
                    session_id=conversation_id,
                )
            conversation_id = emitted_id
            if not _agy_waiting(response):
                break
            try:
                interaction = _agy_interaction(response, conversation_id)
            except ValueError as exc:
                raise PlanArtifactMalformedError(
                    "Antigravity CLI emitted malformed interaction data.",
                    tool_id=self.TOOL_ID,
                    capability=capability,
                    exit_code=run.returncode,
                    session_id=conversation_id,
                ) from exc
            if interaction_handler is None:
                raise PlanInteractionRequiredError(
                    "Antigravity CLI requires an answer to continue the planning conversation.",
                    interaction=interaction,
                    tool_id=self.TOOL_ID,
                    capability=capability,
                )
            answer_response = interaction_handler(interaction)
            if answer_response.outcome in {
                PlanInteractionOutcome.DENIED,
                PlanInteractionOutcome.CANCELLED,
                PlanInteractionOutcome.SKIPPED,
            }:
                raise PlanInteractionRequiredError(
                    "Antigravity CLI planning question was left unanswered.",
                    interaction=interaction,
                    tool_id=self.TOOL_ID,
                    capability=capability,
                )
            try:
                answer = _agy_native_answer(interaction, answer_response)
            except ValueError as exc:
                raise PlanInteractionRequiredError(
                    f"Antigravity CLI planning question {exc}.",
                    interaction=interaction,
                    tool_id=self.TOOL_ID,
                    capability=capability,
                ) from exc
            command = [
                "agy",
                "--conversation",
                conversation_id,
                "--print",
                answer,
                "--mode",
                "plan",
                "--output-format",
                "json",
                "--json-schema",
                json.dumps(schema, separators=(",", ":")),
            ]
            if effective_model:
                command.extend(("--model", effective_model))
            for path in request.trusted_dirs:
                command.extend(("--add-dir", str(path)))
        else:
            raise PlanTransportError(
                "Antigravity CLI exceeded the bounded question-continuation limit.",
                tool_id=self.TOOL_ID,
                capability=capability,
                session_id=conversation_id,
            )

        assert response is not None and conversation_id is not None
        if not _agy_success(response):
            raise PlanTransportError(
                f"Antigravity CLI ended with terminal status {response.get('status')!r}.",
                tool_id=self.TOOL_ID,
                capability=capability,
                exit_code=0,
                session_id=conversation_id,
            )
        schema_echo = response.get("schema") or response.get("json_schema")
        if isinstance(schema_echo, str):
            try:
                schema_echo = json.loads(schema_echo)
            except json.JSONDecodeError:
                schema_echo = None
        if schema_echo != schema:
            raise PlanArtifactMalformedError(
                "Antigravity CLI did not echo the requested plan schema exactly.",
                tool_id=self.TOOL_ID,
                capability=capability,
                exit_code=0,
                session_id=conversation_id,
            )
        structured = response.get("structured_output")
        plan = structured.get("plan") if isinstance(structured, dict) else None
        if (
            not isinstance(structured, dict)
            or set(structured) != {"plan"}
            or not isinstance(plan, str)
            or not plan.strip()
        ):
            raise PlanArtifactMalformedError(
                "Antigravity CLI structured_output did not match the requested plan schema.",
                tool_id=self.TOOL_ID,
                capability=capability,
                exit_code=0,
                session_id=conversation_id,
            )
        raw_artifact_id = response.get("artifact_id")
        artifact_id = str(raw_artifact_id).strip() or None if raw_artifact_id is not None else None
        return PlanSessionResult(
            tool=self.TOOL_ID,
            version=version,
            plan=plan,
            session_id=conversation_id,
            native_mode="--mode plan",
            artifact_source=PlanArtifactSource.STRUCTURED_OUTPUT,
            binding=PlanSessionBinding.CONVERSATION_ID,
            exit_code=0,
            artifact_id=artifact_id,
            # Native print envelopes include the conversation's earlier turns,
            # including --conversation continuations. Keep the final snapshot;
            # summing question envelopes would count earlier usage again.
            usage=usage_from(
                response.get("usage"),
                total="total_tokens",
                input_tokens="input_tokens",
                output_tokens="output_tokens",
                cached="cache_read_tokens",
                session_id=conversation_id,
            ),
        )

    def accept_edits_args(self) -> list[str]:
        """agy's ``--mode accept-edits`` auto-applies edits on the execution-mode
        axis; shell stays gated by the separate permissions axis."""
        return ["--mode", "accept-edits"]

    def plan_dir_args(self, plan_dir: str) -> list[str]:
        """agy uses --add-dir (repeatable) to grant workspace access."""
        return ["--add-dir", plan_dir]

    def yolo_args(self) -> list[str]:
        """Auto-approve all tool permission requests without prompting.

        Only ``--dangerously-skip-permissions`` — agy's ``--sandbox`` is a
        *terminal-restriction* flag ("run in a sandbox with terminal restrictions
        enabled"), NOT a write sandbox, and pairing it with skip-permissions blocks
        every shell command. wade does not rely on agy for write confinement
        (``sandboxes_writes=False``); it keeps its own worktree-containment guard.
        """
        return ["--dangerously-skip-permissions"]

    def build_resume_command(
        self,
        session_id: str,
        *,
        working_dir: Path | None = None,
        network_access: bool | None = None,
        sandbox: bool = True,
    ) -> list[str] | None:
        """Resume a specific Antigravity CLI conversation by ID.

        Accepts and ignores the sandbox context (agy has no writable-root
        mechanism to configure at resume — crossby emits no sandbox flag); the
        keyword-only params keep polymorphic dispatch TypeError-free.
        """
        return ["agy", "--conversation", session_id]

    def resolve_effort_model(self, model: str | None, effort: EffortLevel | None) -> str | None:
        """Bake reasoning effort into the model ID — the single form ``agy`` accepts.

        ``agy`` rejects a separate ``--effort`` on a suffixed model and *requires*
        an effort on a bare Gemini or Claude 5.5 model, so effort is encoded in the ID (the
        Cursor ``-thinking`` pattern) and no ``--effort`` flag is ever emitted.

        Covers, in one pass:

        - **Fixed/bare models** (``claude-*-4-6*``, ``gpt-oss-120b*``): returned
          unchanged — effort does not apply. ``gpt-oss-120b-medium`` is an
          exact provider ID whose suffix is part of its name, not an effort.
        - **Precedence**: interactive launches keep an effort already baked
          into the ID. Headless requests reject any model-encoded effort they
          cannot preserve exactly, so managed requests never silently select a
          different model.
        - **No effort anywhere**: a deterministic default is baked in so the
          command is valid (``gemini-3.8-flash`` → ``…-medium``, ``gemini-3.1-pro``
          → ``…-high``) rather than the rejected bare base model.
        - **Per-model gap / unsupported tier** (``gemini-3.1-pro-medium``,
          ``gemini-4-argon`` + ``xhigh``, ``gemini-4-neon`` + ``max``): snapped
          to the nearest valid tier for that model (ties → higher), with a warning.
        """
        if not model:
            # No --model to bake effort into (e.g. effort supplied with no model).
            return model

        if model in _ANTIGRAVITY_CLI_FIXED_SUFFIX_MODELS:
            return model

        base, suffix_effort = _split_effort_suffix(model)
        tiers = _ANTIGRAVITY_CLI_EFFORT_TIERS.get(base)
        if tiers is None:
            # Unknown non-Gemini suffixes are treated as invalid stored effort
            # values and repaired to their bare base. Exact fixed-suffix model
            # IDs returned above never enter this compatibility path.
            if suffix_effort is not None:
                dropped = f"-{suffix_effort.value}"
                warnings.warn(
                    f"Antigravity CLI model {base!r} does not accept a reasoning "
                    f"effort; dropping the {dropped!r} suffix and launching bare.",
                    UserWarning,
                    stacklevel=2,
                )
                return base
            # Bare model (claude-*-4-6, gpt-oss-120b, orchestrators): agy launches it bare.
            return model

        # A suffix on the model ID wins over a separately supplied effort.
        eff = suffix_effort if suffix_effort is not None else effort
        if eff is None:
            eff = _default_effort(tiers)

        if eff not in tiers:
            snapped = _nearest_tier(eff, tiers)
            available = ", ".join(t.value for t in tiers)
            warnings.warn(
                f"Antigravity CLI model {base!r} has no {eff.value!r} effort tier "
                f"(available: {available}); snapping to {snapped.value!r}.",
                UserWarning,
                stacklevel=2,
            )
            eff = snapped

        return f"{base}-{eff.value}"

    def locate_sessions(self, project_path: Path) -> list[SessionRef]:
        return antigravity_cli_reader.locate_sessions(project_path)

    def locate_session(self, project_path: Path, session_id: str) -> SessionRef | None:
        return antigravity_cli_reader.locate_session(project_path, session_id)

    def read_session(self, ref: SessionRef) -> ConversationTranscript:
        return antigravity_cli_reader.read_session(ref)

    def parse_transcript(self, transcript_path: Path) -> TokenUsage:
        """Terminal captures have no supported token usage format."""
        return TokenUsage()


def _whole_run_timeout_seconds(deadline: float, now: float) -> int:
    """Return an agy whole-run timeout that cannot predate Crossby's deadline."""
    return max(1, math.ceil(deadline - now))


def _agy_model_encodes_effort(model: str | None, effort: EffortLevel) -> bool:
    """Whether *model* can preserve an explicit collected-session effort."""
    if model is None or model in _ANTIGRAVITY_CLI_FIXED_SUFFIX_MODELS:
        return False
    base, suffix_effort = _split_effort_suffix(model)
    tiers = _ANTIGRAVITY_CLI_EFFORT_TIERS.get(base)
    return (
        tiers is not None and effort in tiers and (suffix_effort is None or suffix_effort is effort)
    )


def antigravity_quota_model(model: str) -> str:
    """Return the base for a supported effort-qualified ID and keep fixed IDs intact."""
    base, effort = _split_effort_suffix(model)
    return base if effort in _ANTIGRAVITY_CLI_EFFORT_TIERS.get(base, ()) else model


def _agy_conversation_id(payload: dict[str, Any]) -> str | None:
    value = payload.get("conversation_id") or payload.get("conversationId")
    return value if isinstance(value, str) and value.strip() else None


def _agy_waiting(payload: dict[str, Any]) -> bool:
    return _agy_status(payload) in {"waiting", "waiting_for_input", "input_required"} or bool(
        payload.get("waiting_for_input")
    )


def _agy_success(payload: dict[str, Any]) -> bool:
    return _agy_status(payload) in {"success", "completed"} and not bool(payload.get("is_error"))


def _agy_status(payload: dict[str, Any]) -> str | None:
    value = payload.get("status")
    return value.strip().lower() if isinstance(value, str) else None


def _agy_interaction(payload: dict[str, Any], conversation_id: str) -> PlanInteraction:
    raw_question = payload.get("question")
    question = raw_question if isinstance(raw_question, dict) else payload
    prompt = _agy_required_question_field(question, "prompt", "question", "message")
    question_id = _agy_required_question_field(question, "id", "question_id")
    options = parse_plan_question_options(question.get("options"))
    return PlanInteraction(
        kind=PlanInteractionKind.QUESTION,
        question_id=str(question_id),
        prompt=str(prompt or "Antigravity CLI requires input to continue planning."),
        options=options,
        allow_other=not options,
        session_id=conversation_id,
        request_id=question_id,
    )


def _agy_native_answer(interaction: PlanInteraction, response: PlanInteractionResponse) -> str:
    """Map exact option IDs to the label required by agy's continuation CLI."""
    if response.outcome is not PlanInteractionOutcome.ANSWERED:
        raise ValueError("the native question was left unanswered")
    if response.answer and not interaction.allow_other:
        raise ValueError("the native question disallows free-form input")
    selected_ids = validate_plan_option_selection(interaction, response)
    labels = {option.option_id: option.label for option in interaction.options}
    answer = response.answer or ", ".join(labels[option_id] for option_id in selected_ids)
    if not answer:
        raise ValueError("the native question was left unanswered")
    return answer


def _agy_required_question_field(question: dict[str, Any], *names: str) -> str:
    """Return the first emitted non-blank string alias for a required question field."""
    for name in names:
        value = question.get(name)
        if isinstance(value, str) and value.strip():
            return value
    raise ValueError(f"missing non-blank question field: {'/'.join(names)}")
