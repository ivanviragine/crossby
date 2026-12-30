"""OpenCode adapter — terminal AI coding agent with multi-provider model support."""

from __future__ import annotations

import json
import re
import subprocess
import time
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar

from crossby.ai_tools.base import AbstractAITool
from crossby.ai_tools.model_utils import classify_tier_universal, has_date_suffix
from crossby.ai_tools.plan_mode import PlanInteractionHandler
from crossby.models.ai import (
    AIModel,
    AIToolCapabilities,
    AIToolID,
    AIToolType,
    EffortLevel,
    HeadlessCapability,
    HeadlessEventKind,
    HeadlessInteractionMode,
    HeadlessModeCapability,
    HeadlessNativeOutput,
    HeadlessNativeTransport,
    HeadlessPromptTransport,
    HeadlessSessionRequest,
    HeadlessSessionResult,
    HeadlessTerminalStatus,
    OwnedWorkspaceLayout,
    PlanArtifactLocation,
    PlanArtifactSource,
    PlanCommandPolicySupport,
    PlanInteractionKind,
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

_OPENCODE_STREAM_EVENT_KINDS = frozenset({"step_start", "text", "step_finish"})

# A read-only session runs as this agent, defined for the child process only
# through OpenCode's inline-config variable, never written to any config file.
# Verified on 1.19.5: with edit and bash denied OpenCode does not offer its
# write, edit, patch or bash tools at all, while the folder's AGENTS.md and
# skills still load. The built-in ``plan`` agent is not enough: it allows bash
# (``* allow``) and edits under ``.opencode/plans/`` inside the project. Task is
# denied because a subagent has its own permissions; question is denied because
# nobody can answer one.
_CONFIG_CONTENT_ENV = "OPENCODE_CONFIG_CONTENT"
_READ_ONLY_AGENT = "crossby-read-only"
_READ_ONLY_AGENT_CONFIG: dict[str, Any] = {
    "mode": "primary",
    "description": "crossby read-only session: reads and searches, never edits or runs commands.",
    "permission": {"edit": "deny", "bash": "deny", "task": "deny", "question": "deny"},
}


def _split_plugin_chatter(stdout: str) -> tuple[str, int]:
    """Separate ``--format json`` event lines from plain text that plugins print.

    OpenCode plugins share the process's stdout: a plugin's auto-update checker
    printed ``[auto-update-checker] Package not found, …`` before the first event
    on 1.19.5, which failed every run as malformed output. Only lines that are
    not JSON objects at all are set aside (and counted); a line that starts like
    an event but does not parse is still malformed output.
    """
    events: list[str] = []
    chatter = 0
    for line in stdout.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("{"):
            events.append(stripped)
        else:
            chatter += 1
    return "\n".join(events), chatter


def _read_only_config_content(adapter: AbstractAITool, request: HeadlessSessionRequest) -> str:
    """Return inline config that adds the read-only agent to any existing value."""
    import os

    from crossby.ai_tools.headless import HeadlessRequestError

    existing = os.environ.get(_CONFIG_CONTENT_ENV, "").strip()
    config: dict[str, Any] = {}
    if existing:
        try:
            parsed = json.loads(existing)
        except ValueError:
            parsed = None
        if not isinstance(parsed, dict):
            raise HeadlessRequestError(
                f"{_CONFIG_CONTENT_ENV} is set but is not a JSON object, so crossby cannot "
                "add its read-only OpenCode agent to it.",
                tool_id=adapter.TOOL_ID,
                capability=adapter.capabilities().headless,
            )
        config = parsed
    read_only_agent = _READ_ONLY_AGENT_CONFIG
    if request.trusted_dirs:
        external_dirs = {"*": "deny"}
        for directory in request.trusted_dirs:
            if not directory.is_dir() or any(char in str(directory) for char in "*?"):
                raise HeadlessRequestError(
                    f"OpenCode requires existing, literal directories for read grants: {directory}",
                    tool_id=adapter.TOOL_ID,
                    capability=adapter.capabilities().headless,
                )
            external_dirs[str(directory)] = "allow"
            external_dirs[str(directory / "*")] = "allow"
        read_only_agent = {
            **_READ_ONLY_AGENT_CONFIG,
            "permission": {
                **_READ_ONLY_AGENT_CONFIG["permission"],
                "external_directory": external_dirs,
            },
        }
    agents = config.get("agent")
    config["agent"] = {
        **(agents if isinstance(agents, dict) else {}),
        _READ_ONLY_AGENT: read_only_agent,
    }
    return json.dumps(config, separators=(",", ":"))


_AUTO_REJECTED = re.compile(r"permission requested: ([a-z_]{1,40}) .*?auto-rejecting")


class OpenCodeAdapter(AbstractAITool):
    """Adapter for OpenCode CLI.

    OpenCode is a terminal-based AI coding agent that supports 75+ LLM
    providers via the AI SDK. Models are specified as ``provider_id/model_id``
    (e.g., ``anthropic/claude-sonnet-4``).

    Headless mode: ``opencode run "text"`` runs a single
    prompt non-interactively without launching the TUI.
    """

    TOOL_ID: ClassVar[AIToolID] = AIToolID.OPENCODE
    # Unattended ``--session <id>`` and the read-only agent were verified live
    # on 1.19.5, after the unattended floor (1.18.31).
    HEADLESS_RESUME_VERIFIED_VERSION: ClassVar[str | None] = "1.19.5"
    HEADLESS_READ_ONLY_VERIFIED_VERSION: ClassVar[str | None] = "1.19.5"
    HEADLESS_READ_DIRS_VERIFIED_VERSION: ClassVar[str | None] = "1.19.6"
    # A persona folder's instructions and skills; verified live in a plain
    # folder (docs/unattended-headless-verification.md#persona-folders).
    OWNED_WORKSPACE_LAYOUT: ClassVar[OwnedWorkspaceLayout | None] = OwnedWorkspaceLayout(
        instructions="AGENTS.md", skills=".agents/skills", verified_version="1.19.5"
    )
    # Verified live on the read-only floor; see
    # docs/unattended-headless-verification.md#what-read-only-blocks.
    HEADLESS_READ_ONLY_RESTRICTIONS: ClassVar[
        Mapping[RestrictionChannel, tuple[RestrictionState, str]]
    ] = {
        RestrictionChannel.FILE_EDITS: (
            RestrictionState.ENFORCED,
            "session agent crossby-read-only denies edit",
        ),
        RestrictionChannel.SHELL_COMMANDS: (
            RestrictionState.ENFORCED,
            "session agent crossby-read-only denies bash",
        ),
        RestrictionChannel.SHELL_WRITES: (
            RestrictionState.ENFORCED,
            "session agent crossby-read-only denies bash",
        ),
        RestrictionChannel.HOOKS: (RestrictionState.NOT_ENFORCED, "plugin event hooks still run"),
        RestrictionChannel.PLUGINS: (RestrictionState.NOT_ENFORCED, "plugins still load"),
        RestrictionChannel.WEB: (
            RestrictionState.NOT_ENFORCED,
            "the webfetch tool stays available",
        ),
    }

    def capabilities(self) -> AIToolCapabilities:
        return AIToolCapabilities(
            tool_id=AIToolID.OPENCODE,
            display_name="OpenCode",
            binary="opencode",
            tool_type=AIToolType.TERMINAL,
            # `opencode upgrade` (not `update`) — the tool's own self-updater
            # handles its install method (npm/brew/pnpm/bun) internally, so
            # crossby needs no Homebrew assumption.
            update_command=("opencode", "upgrade"),
            supports_model_flag=True,
            headless_flag="run",
            supports_headless=True,
            supports_effort=True,
            supported_efforts=(EffortLevel.LOW, EffortLevel.MEDIUM, EffortLevel.HIGH),
            supports_resume=True,
            supports_yolo=True,
            headless=HeadlessCapability(
                transport=HeadlessNativeTransport.HEADLESS_CLI,
                prompt_transport=HeadlessPromptTransport.STDIN,
                # Every managed run uses the --format json event wire; TEXT
                # returns the joined assistant text parts from those events.
                native_outputs=(HeadlessNativeOutput.TEXT, HeadlessNativeOutput.JSONL),
                interaction_modes=(
                    HeadlessInteractionMode.UNATTENDED,
                    HeadlessInteractionMode.BROKERED,
                ),
                brokered=HeadlessModeCapability(
                    transport=HeadlessNativeTransport.HTTP_SERVER,
                    prompt_transport=HeadlessPromptTransport.API,
                    native_outputs=(HeadlessNativeOutput.TEXT,),
                    supports_resume=True,
                    supports_native_abort=True,
                    terminal_event_required=True,
                    terminal_event_authoritative=True,
                    successful_native_statuses=("stop",),
                    sandbox_behavior=PlanRequestBehavior.TOOL_MANAGED,
                    approval_behavior=PlanRequestBehavior.TOOL_MANAGED,
                    command_policy_support=PlanCommandPolicySupport.NATIVE,
                    supported_interaction_kinds=(
                        PlanInteractionKind.QUESTION,
                        PlanInteractionKind.PERMISSION,
                    ),
                    version_requirement="OpenCode with verified authenticated loopback APIs.",
                    verified_version="1.19.0",
                    limitation=(
                        "Only text and exact session resumption are verified; structured "
                        "response schemas and command-policy changes on resume are unavailable."
                    ),
                ),
                supports_response_schema=False,
                # ``opencode run --session <id>`` continues the exact session.
                supports_resume=True,
                # A session-only agent whose edit, bash and task tools are denied.
                supports_read_only=True,
                successful_native_statuses=("stop",),
                sandbox_behavior=PlanRequestBehavior.TOOL_MANAGED,
                approval_behavior=PlanRequestBehavior.TOOL_MANAGED,
                command_policy_support=PlanCommandPolicySupport.UNSUPPORTED,
                version_requirement="OpenCode exposing opencode run --format json raw events.",
                verified_version="1.18.31",
                remediation=(
                    "Upgrade OpenCode to 1.18.31 or newer. OpenCode exposes no final-response "
                    "JSON Schema flag, so schema-constrained sessions must use Claude Code, "
                    "Codex CLI, or Antigravity CLI."
                ),
            ),
            plan_mode=PlanModeCapability(
                supported_launch_approval_modes=(PlanLaunchApprovalMode.YOLO,),
                activation=PlanModeActivation.CLI_ARGUMENT,
                activation_detail="Selects OpenCode's built-in plan agent with --agent plan.",
                version_requirement="OpenCode exposing the built-in plan agent and --agent.",
                verified_version="1.18.29",
                initial_prompt_after_activation=True,
                artifact_location=PlanArtifactLocation.SESSION,
                artifact_location_detail=(
                    "Crossby captures the session ID emitted by this invocation and exports only "
                    "that exact OpenCode session."
                ),
                export_command=("opencode", "export", "<session-id>"),
                remediation=(
                    "Use run_plan_session() to normalize the exact session export, or use Claude "
                    "when a requested filesystem output directory is required."
                ),
                collector_activation=PlanModeActivation.OPENCODE_SERVER,
                transport=PlanSessionTransport.OPENCODE_SERVER,
                artifact_source=PlanArtifactSource.SESSION_EXPORT,
                binding=PlanSessionBinding.SESSION_ID,
                interaction=PlanInteractionSupport.CALLBACK,
                sandbox_behavior=PlanRequestBehavior.TOOL_MANAGED,
                approval_behavior=PlanRequestBehavior.TOOL_MANAGED,
                command_policy_support=PlanCommandPolicySupport.NATIVE,
                command_policy_detail=(
                    "Pins a session permission catch-all to ask, then appends scoped native shell "
                    "allow rules without changing project or global configuration."
                ),
            ),
            # No session-scoped scene lever. OpenCode loads the OPENCODE_CONFIG
            # file *between* its global and project config layers, so a project
            # opencode.json can re-enable an MCP server the scene deselected —
            # the isolation a scene promises can't be guaranteed. Mirroring the
            # Cursor decision (#106), OpenCode drops the launch-time MCP lever
            # and falls back to persistent `scene use` activation instead.
        )

    def get_models(self) -> list[AIModel]:
        """Return known OpenCode models from the static registry."""
        from crossby.data import get_models_for_tool

        return [
            AIModel(
                id=mid,
                tier=classify_tier_universal(mid.split("/")[-1] if "/" in mid else mid),
                is_alias=not has_date_suffix(mid.split("/")[-1] if "/" in mid else mid),
            )
            for mid in get_models_for_tool(str(self.TOOL_ID))
        ]

    def build_resume_command(
        self,
        session_id: str,
        *,
        working_dir: Path | None = None,
        network_access: bool | None = None,
        sandbox: bool = True,
    ) -> list[str] | None:
        """Resume an OpenCode session: ``opencode -s <session_id>``.

        Accepts and ignores the sandbox context (OpenCode does not hard-confine
        writes); the keyword-only params keep polymorphic dispatch TypeError-free.
        """
        return ["opencode", "-s", session_id]

    def initial_message_args(self, prompt: str) -> list[str]:
        """OpenCode uses --prompt for the initial message."""
        return ["--prompt", prompt]

    def plan_mode_args(self) -> list[str]:
        """Select OpenCode's built-in, read-only ``plan`` agent."""
        return ["--agent", "plan"]

    def yolo_args(self) -> list[str]:
        """OpenCode's --auto skips approvals, retaining explicit native denials.

        This is not Crossby's classifier-mediated --auto tier.
        """
        return ["--auto"]

    def _validate_headless_requirements(self, request: HeadlessSessionRequest) -> None:
        if request.interaction_mode is not HeadlessInteractionMode.BROKERED:
            if request.read_only:
                # Fail before spawning when the read-only agent cannot be added.
                _read_only_config_content(self, request)
            return
        from crossby.ai_tools.headless import HeadlessRequestError, HeadlessUnsupportedError

        if request.resume_id is not None and request.command_policy is not None:
            raise HeadlessUnsupportedError(
                "OpenCode cannot replace native command rules on a resumed session.",
                tool_id=self.TOOL_ID,
                capability=self.capabilities().headless,
            )

        if request.effort is not None and request.model is None:
            raise HeadlessRequestError(
                "OpenCode brokered effort requires an explicit provider/model ID.",
                tool_id=self.TOOL_ID,
                capability=self.capabilities().headless,
            )
        if request.model is not None:
            provider, separator, model = request.model.partition("/")
            if not separator or not provider.strip() or not model.strip():
                raise HeadlessRequestError(
                    "OpenCode brokered sessions require a provider/model ID.",
                    tool_id=self.TOOL_ID,
                    capability=self.capabilities().headless,
                )

    def _headless_argv_for_validation(
        self, request: HeadlessSessionRequest, **_kwargs: object
    ) -> list[str]:
        """Return OpenCode's complete command, including model and effort arguments."""
        if request.interaction_mode is HeadlessInteractionMode.BROKERED:
            return ["opencode", "serve", "--hostname", "127.0.0.1", "--port", "0"]
        return self._headless_command(request)

    def _headless_command(self, request: HeadlessSessionRequest) -> list[str]:
        """Build the exact unattended ``opencode run`` invocation.

        ``--auto`` is deliberately never emitted: OpenCode's own noninteractive
        permission behavior stays in force, so a permission it cannot resolve is
        refused natively instead of being auto-approved.
        """
        command = ["opencode", "run", "--format", "json", "--log-level", "ERROR"]
        if request.read_only:
            # The agent is defined for this process only, through
            # OPENCODE_CONFIG_CONTENT (see _read_only_environment).
            command.extend(("--agent", _READ_ONLY_AGENT))
        if request.resume_id is not None:
            command.extend(("--session", request.resume_id))
        if request.model:
            command.extend(("--model", request.model))
        if request.effort is not None:
            command.extend(self.effort_args(request.effort))
        return command

    def _headless_environment(self, request: HeadlessSessionRequest) -> dict[str, str]:
        """The child environment additions for one unattended run."""
        extra = {"NO_COLOR": "1"}
        if request.read_only:
            extra[_CONFIG_CONTENT_ENV] = _read_only_config_content(self, request)
        return extra

    def _run_headless_session(
        self,
        request: HeadlessSessionRequest,
        version: str,
        context: HeadlessRuntimeContext,
    ) -> HeadlessSessionResult:
        if request.interaction_mode is HeadlessInteractionMode.BROKERED:
            from crossby.ai_tools.headless_cli import usage_from
            from crossby.ai_tools.opencode_server import run_native_session

            brokered_session_id, _message_id, brokered_text, tokens, native_status = (
                run_native_session(request, context, self.capabilities().plan_mode)
            )
            status = (
                HeadlessTerminalStatus.SUCCEEDED
                if native_status == "stop"
                else HeadlessTerminalStatus.FAILED
            )
            context.emit(
                HeadlessEventKind.TERMINAL,
                terminal_status=status,
            )
            return context.complete(
                status,
                final_text=brokered_text,
                native_status=native_status,
                session_id=brokered_session_id,
                usage=usage_from(
                    tokens,
                    input_tokens="input",
                    output_tokens="output",
                    cached="cache_read",
                    session_id=brokered_session_id,
                ),
            )
        """Run one unattended ``opencode run`` turn and normalize its raw events."""
        from crossby.ai_tools.headless_cli import (
            MISSING,
            capture_failure_warnings,
            complete_session,
            frame_streamer,
            non_blank_text,
            parse_json_lines,
            recognized_frame_kind,
            run_managed_command,
        )

        output = run_managed_command(
            context,
            argv=self._headless_command(request),
            cwd=request.working_dir,
            extra_env=self._headless_environment(request),
            stdin_text=request.prompt,
            on_stdout_lines=frame_streamer(
                context,
                kind_of=lambda frame: recognized_frame_kind(
                    frame, field="type", recognized=_OPENCODE_STREAM_EVENT_KINDS
                ),
                provenance_of=lambda frame: {"session_id": non_blank_text(frame.get("sessionID"))},
            ),
        )
        warnings = capture_failure_warnings(output)
        # `opencode run` auto-rejects any permission that would ask (verified on
        # 1.19.5: "permission requested: external_directory (…);
        # auto-rejecting") and then exits without its terminal stop event.
        # Name each rejected permission; its path or command stays private.
        for permission in dict.fromkeys(_AUTO_REJECTED.findall(output.stderr)):
            context.add_denial(f"OpenCode auto-rejected a {permission} permission request")
        if output.overflowed or output.undecodable:
            return context.complete(
                HeadlessTerminalStatus.INVALID_OUTPUT,
                exit_code=output.returncode,
                warnings=warnings,
            )
        event_lines, chatter = _split_plugin_chatter(output.stdout)
        frames = parse_json_lines(event_lines)
        if frames is None:
            return context.complete(
                HeadlessTerminalStatus.INVALID_OUTPUT,
                exit_code=output.returncode,
                warnings=(*warnings, "OpenCode emitted malformed raw JSON events."),
            )
        if chatter:
            warnings = (
                *warnings,
                f"OpenCode printed {chatter} non-JSON line(s) to stdout, typically from a "
                "plugin; they were ignored.",
            )

        # Progress and provenance were already emitted live by the streamer.
        session_id: str | None = None
        text_parts: list[dict[str, Any]] = []
        finish_reason: str | None = None
        usage: TokenUsage | None = None
        cost_steps: set[str] = set()
        saw_terminal_stop = False
        for frame in frames:
            observed_session_id = non_blank_text(frame.get("sessionID"))
            context.validate_provenance(session_id=observed_session_id)
            session_id = session_id or observed_session_id
            kind = non_blank_text(frame.get("type"))
            if saw_terminal_stop:
                return context.complete(
                    HeadlessTerminalStatus.INVALID_OUTPUT,
                    exit_code=output.returncode,
                    session_id=session_id,
                    warnings=(
                        *warnings,
                        "OpenCode emitted a frame after its terminal stop event.",
                    ),
                )
            part = frame.get("part")
            if kind == "text" and isinstance(part, dict):
                text_parts.append(part)
            elif kind == "step_finish" and isinstance(part, dict):
                step_reason = non_blank_text(part.get("reason"))
                finish_reason = step_reason or finish_reason
                step_usage = _opencode_usage(part, session_id)
                # Ambiguous step ownership or replay cannot produce a reliable USD total.
                part_id = non_blank_text(part.get("id"))
                if (part_id and part_id in cost_steps) or part.get(
                    "sessionID", session_id
                ) != session_id:
                    step_usage.reported_cost_usd = None
                if part_id:
                    cost_steps.add(part_id)
                usage = (
                    step_usage
                    if usage is None
                    else _combine_opencode_usage(usage, step_usage, session_id)
                )
                saw_terminal_stop = step_reason == "stop"

        if not saw_terminal_stop:
            return context.complete(
                HeadlessTerminalStatus.INVALID_OUTPUT,
                exit_code=output.returncode,
                session_id=session_id,
                warnings=(*warnings, "OpenCode ended without a terminal stop event."),
            )
        if request.resume_id is not None and session_id != request.resume_id:
            return context.complete(
                HeadlessTerminalStatus.INVALID_OUTPUT,
                exit_code=output.returncode,
                session_id=session_id,
                warnings=(
                    *warnings,
                    "OpenCode reported a different session than the one crossby resumed.",
                ),
            )
        texts = [text for part in text_parts if (text := non_blank_text(part.get("text")))]
        if len(text_parts) > 1 and request.native_output is HeadlessNativeOutput.JSONL:
            warnings = (
                *warnings,
                "Only the final native text part is returned; request text output for the "
                "complete response.",
            )
        return complete_session(
            context,
            request,
            status=(
                HeadlessTerminalStatus.SUCCEEDED
                if output.returncode == 0
                else HeadlessTerminalStatus.FAILED
            ),
            exit_code=output.returncode,
            response_text="\n".join(texts) or None,
            native_object=text_parts[-1] if text_parts else MISSING,
            native_status=finish_reason,
            session_id=session_id,
            usage=usage,
            warnings=warnings,
        )

    def _validate_collected_plan_requirements(self, request: PlanSessionRequest) -> None:
        """Validate a caller-supplied public model identifier without server I/O."""
        if request.model is None:
            return
        provider, separator, model = request.model.partition("/")
        if not separator or not provider.strip() or not model.strip():
            from crossby.ai_tools.plan_mode import PlanSessionUnsupportedError

            raise PlanSessionUnsupportedError(
                "OpenCode requires a provider/model identifier for collected plan sessions.",
                tool_id=self.TOOL_ID,
                capability=self.capabilities().plan_mode,
            )

    def _run_plan_session(
        self,
        request: PlanSessionRequest,
        version: str,
        interaction_handler: PlanInteractionHandler | None,
    ) -> PlanSessionResult:
        """Run the native plan agent with live questions and export its exact session."""
        from crossby.ai_tools.opencode_server import run_native_plan
        from crossby.ai_tools.plan_mode import (
            PlanArtifactAmbiguousError,
            PlanArtifactMalformedError,
            PlanArtifactMissingError,
            PlanBindingMismatchError,
            PlanTransportError,
        )
        from crossby.ai_tools.plan_process import run_captured

        capability = self.capabilities().plan_mode
        working_dir = request.working_dir.resolve()
        deadline = time.monotonic() + request.timeout_seconds
        session_id, terminal_message_id = run_native_plan(
            request, interaction_handler, capability, deadline=deadline
        )

        def remaining_timeout(*, session_id: str) -> float:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise PlanTransportError(
                    "OpenCode plan session exceeded its timeout.",
                    tool_id=self.TOOL_ID,
                    capability=capability,
                    session_id=session_id,
                )
            return remaining

        try:
            exported = run_captured(
                ["opencode", "export", session_id],
                cwd=working_dir,
                timeout=remaining_timeout(session_id=session_id),
            )
        except subprocess.TimeoutExpired as exc:
            raise PlanTransportError(
                f"OpenCode export timed out after {exc.timeout} seconds.",
                tool_id=self.TOOL_ID,
                capability=capability,
                session_id=session_id,
            ) from None
        except (OSError, subprocess.SubprocessError) as exc:
            raise PlanTransportError(
                f"OpenCode export failed for session {session_id}: {exc}",
                tool_id=self.TOOL_ID,
                capability=capability,
                session_id=session_id,
            ) from exc
        if exported.returncode != 0:
            raise PlanTransportError(
                f"OpenCode export exited with status {exported.returncode}.",
                tool_id=self.TOOL_ID,
                capability=capability,
                exit_code=exported.returncode,
                session_id=session_id,
                stderr=exported.stderr,
            )
        try:
            payload = json.loads(exported.stdout)
        except json.JSONDecodeError as exc:
            raise PlanArtifactMalformedError(
                f"OpenCode export was not valid JSON: {exc.msg}",
                tool_id=self.TOOL_ID,
                capability=capability,
                exit_code=exported.returncode,
                session_id=session_id,
            ) from exc
        if not isinstance(payload, dict):
            raise PlanArtifactMalformedError(
                "OpenCode export root was not an object.",
                tool_id=self.TOOL_ID,
                capability=capability,
                exit_code=exported.returncode,
                session_id=session_id,
            )
        exported_ids = set(_export_session_ids(payload))
        export_info = payload.get("info")
        if not exported_ids or exported_ids != {session_id}:
            raise PlanBindingMismatchError(
                "OpenCode export session IDs did not match the launched session.",
                tool_id=self.TOOL_ID,
                capability=capability,
                exit_code=exported.returncode,
                session_id=session_id,
            )
        exported_directory = export_info.get("directory") if isinstance(export_info, dict) else None
        if not isinstance(exported_directory, str) or not exported_directory.strip():
            raise PlanArtifactMalformedError(
                "OpenCode export omitted its working directory.",
                tool_id=self.TOOL_ID,
                capability=capability,
                exit_code=exported.returncode,
                session_id=session_id,
            )
        exported_directories = [exported_directory]
        for message in payload.get("messages") or []:
            message_info = message.get("info") if isinstance(message, dict) else None
            path_info = message_info.get("path") if isinstance(message_info, dict) else None
            if not isinstance(path_info, dict):
                continue
            message_cwd = path_info.get("cwd")
            if isinstance(message_cwd, str) and message_cwd.strip():
                exported_directories.append(message_cwd)
        for directory in exported_directories:
            exported_path = Path(directory)
            if not exported_path.is_absolute():
                raise PlanArtifactMalformedError(
                    "OpenCode export contained a relative working directory.",
                    tool_id=self.TOOL_ID,
                    capability=capability,
                    exit_code=exported.returncode,
                    session_id=session_id,
                )
            if exported_path.resolve() != working_dir:
                raise PlanBindingMismatchError(
                    "OpenCode export working directory did not match the requested workspace.",
                    tool_id=self.TOOL_ID,
                    capability=capability,
                    exit_code=exported.returncode,
                    session_id=session_id,
                )
        messages = payload.get("messages")
        matching = (
            [
                message
                for message in messages
                if isinstance(message, dict)
                and isinstance(message.get("info"), dict)
                and message["info"].get("id") == terminal_message_id
            ]
            if isinstance(messages, list)
            else []
        )
        if not matching:
            raise PlanBindingMismatchError(
                "OpenCode export did not contain the completed planning message.",
                tool_id=self.TOOL_ID,
                capability=capability,
                session_id=session_id,
                artifact_id=terminal_message_id,
            )
        if len(matching) != 1:
            raise PlanArtifactAmbiguousError(
                "OpenCode export contained multiple records for the completed planning message.",
                tool_id=self.TOOL_ID,
                capability=capability,
                session_id=session_id,
                artifact_id=terminal_message_id,
            )
        # Progress and question/tool-call messages belong to the session, but
        # only the exact terminal message observed through the API is a plan.
        plans = _opencode_plans({"info": export_info, "messages": matching})
        if not plans:
            raise PlanArtifactMissingError(
                "OpenCode's exact session export contained no assistant plan.",
                tool_id=self.TOOL_ID,
                capability=capability,
                exit_code=exported.returncode,
                session_id=session_id,
            )
        plan, artifact_id = plans[0]
        if not plan.strip():
            raise PlanArtifactMalformedError(
                "OpenCode's exact session export contained a blank plan.",
                tool_id=self.TOOL_ID,
                capability=capability,
                exit_code=exported.returncode,
                session_id=session_id,
                artifact_id=artifact_id,
            )
        # A fresh session contains one snapshot for each model step. Use the
        # message IDs to avoid counting a repeated export record twice.
        usage_by_message: dict[str, TokenUsage] = {}
        for message in messages or []:
            info = message.get("info") if isinstance(message, dict) else None
            if not isinstance(info, dict) or (
                info.get("role") != "assistant" or info.get("sessionID") != session_id
            ):
                continue
            message_id = info.get("id")
            if not isinstance(message_id, str) or not message_id:
                continue
            usage_by_message[message_id] = _opencode_usage(info, session_id)
        session_usage = None
        for usage in usage_by_message.values():
            session_usage = (
                usage
                if session_usage is None
                else _combine_opencode_usage(session_usage, usage, session_id)
            )
        if session_usage is not None and not any(
            getattr(session_usage, k) is not None
            for k in (
                "input_tokens",
                "output_tokens",
                "cached_tokens",
                "total_tokens",
                "reported_cost_usd",
            )
        ):
            session_usage = None
        return PlanSessionResult(
            tool=self.TOOL_ID,
            version=version,
            plan=plan,
            session_id=session_id,
            native_mode="OpenCode native API agent=plan",
            artifact_source=PlanArtifactSource.SESSION_EXPORT,
            binding=PlanSessionBinding.SESSION_ID,
            exit_code=0,
            artifact_id=artifact_id,
            usage=session_usage,
        )

    def parse_transcript(self, transcript_path: Path) -> TokenUsage:
        from crossby.ai_tools.session_usage import parse_provider_transcript

        return parse_provider_transcript(transcript_path, self.TOOL_ID)

    def standardize_model_id(self, raw_model_id: str) -> str:
        """Convert OpenCode's dashed format back to the internal dotted format."""
        if "claude-" in raw_model_id:
            import re

            # Convert anthropic/claude-haiku-4-5 -> anthropic/claude-haiku-4.5
            return re.sub(r"(\d)-(\d)", r"\1.\2", raw_model_id)
        return raw_model_id

    def effort_args(self, effort: EffortLevel) -> list[str]:
        """OpenCode uses ``--variant <level>`` (xhigh/max map to high for launches)."""
        mapped = "high" if effort in (EffortLevel.XHIGH, EffortLevel.MAX) else effort.value
        return ["--variant", mapped]


def _opencode_usage(info: Mapping[str, Any], session_id: str | None) -> TokenUsage:
    """Read independent cost and token fields from a step or assistant message."""
    from crossby.ai_tools.headless_cli import optional_int
    from crossby.ai_tools.session_usage import reported_usd

    raw = info.get("tokens")
    tokens = raw if isinstance(raw, Mapping) else {}
    cache = tokens.get("cache")
    return TokenUsage(
        total_tokens=optional_int(tokens.get("total")),
        input_tokens=optional_int(tokens.get("input")),
        output_tokens=optional_int(tokens.get("output")),
        cached_tokens=optional_int(cache.get("read")) if isinstance(cache, Mapping) else None,
        reported_cost_usd=reported_usd(info.get("cost")),
        session_id=session_id,
    )


def _combine_opencode_usage(
    previous: TokenUsage, step: TokenUsage, session_id: str | None
) -> TokenUsage:
    """Require a reading for every step before reporting a metric."""
    from crossby.ai_tools.session_usage import reported_usd

    left, right = previous.reported_cost_usd, step.reported_cost_usd
    return TokenUsage(
        reported_cost_usd=reported_usd(left + right)
        if left is not None and right is not None
        else None,
        total_tokens=_sum_token_counts(previous.total_tokens, step.total_tokens),
        input_tokens=_sum_token_counts(previous.input_tokens, step.input_tokens),
        output_tokens=_sum_token_counts(previous.output_tokens, step.output_tokens),
        cached_tokens=_sum_token_counts(previous.cached_tokens, step.cached_tokens),
        session_id=session_id or previous.session_id or step.session_id,
    )


def _sum_token_counts(first: int | None, second: int | None) -> int | None:
    """An invocation total requires a reading for every step."""
    return first + second if first is not None and second is not None else None


def _export_session_ids(payload: dict[str, Any]) -> list[str]:
    """Collect IDs from exact documented OpenCode export envelope fields."""
    found: list[str] = []
    info = payload.get("info")
    if isinstance(info, dict) and isinstance(info.get("id"), str):
        found.append(info["id"])
    messages = payload.get("messages")
    if not isinstance(messages, list):
        return found
    for message in messages:
        if not isinstance(message, dict):
            continue
        message_info = message.get("info")
        if isinstance(message_info, dict) and isinstance(message_info.get("sessionID"), str):
            found.append(message_info["sessionID"])
        parts = message.get("parts")
        if isinstance(parts, list):
            for part in parts:
                if isinstance(part, dict) and isinstance(part.get("sessionID"), str):
                    found.append(part["sessionID"])
    return found


def _opencode_plans(payload: dict[str, Any]) -> list[tuple[str, str | None]]:
    """Return all nonblank assistant responses explicitly bound to plan mode."""
    info = payload.get("info")
    messages = payload.get("messages")
    if not isinstance(info, dict) or not isinstance(messages, list):
        return []
    plans: list[tuple[str, str | None]] = []
    for message in reversed(messages):
        if not isinstance(message, dict):
            continue
        message_info = message.get("info")
        if (
            not isinstance(message_info, dict)
            or message_info.get("role") != "assistant"
            or (message_info.get("mode") != "plan" and message_info.get("agent") != "plan")
        ):
            continue
        parts = message.get("parts")
        if not isinstance(parts, list):
            continue
        plan_parts = [
            str(part.get("text"))
            for part in parts
            if isinstance(part, dict)
            and part.get("type") == "text"
            and isinstance(part.get("text"), str)
            and str(part.get("text")).strip()
        ]
        artifact_id = message_info.get("id")
        candidate_id = (str(artifact_id).strip() or None) if artifact_id is not None else None
        if plan_parts:
            plans.append(("\n".join(plan_parts), candidate_id))
    return plans
