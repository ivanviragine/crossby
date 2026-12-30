"""Claude Code adapter."""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import time
import uuid
from collections.abc import Mapping
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar

import structlog

from crossby.ai_tools.account_usage import claude_rate_limit_usage
from crossby.ai_tools.base import AbstractAITool
from crossby.ai_tools.plan_mode import (
    PlanInteractionHandler,
    PlanInteractionRequiredError,
    terminal_interaction_handler,
)
from crossby.handoff.models import ConversationTranscript, SessionRef
from crossby.handoff.readers import claude as claude_reader
from crossby.models.ai import (
    AIToolCapabilities,
    AIToolID,
    AIToolType,
    EffortLevel,
    HeadlessCapability,
    HeadlessInteractionMode,
    HeadlessNativeOutput,
    HeadlessNativeTransport,
    HeadlessPromptTransport,
    HeadlessSessionRequest,
    HeadlessSessionResult,
    HeadlessTerminalStatus,
    HookOutputDialect,
    HookStopDialect,
    ModelBreakdown,
    OwnedWorkspaceLayout,
    PlanArtifactLocation,
    PlanArtifactSource,
    PlanCommandPolicySupport,
    PlanInteraction,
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
    SubagentSpawnStatus,
    SubagentSpawnSupport,
    TokenUsage,
)

if TYPE_CHECKING:
    from crossby.ai_tools.headless import HeadlessRuntimeContext
    from crossby.ai_tools.subagent_context import SubagentLaunchContext
    from crossby.scenes.launch import SceneLaunchArgs, SceneLaunchContext

logger = structlog.get_logger()

_CLAUDE_STREAM_EVENT_KINDS = frozenset({"system", "assistant", "result"})


def _encode_claude_path(path: Path) -> str:
    """Encode a filesystem path the way Claude Code does for project directories.

    Claude Code replaces ``/`` with ``-`` **and** ``.`` with ``-``.
    """
    return str(path).replace("/", "-").replace(".", "-")


def _plan_session_usage(working_dir: Path, session_id: str) -> TokenUsage | None:
    """Read accounting only from the exact fresh session launched by this collector."""
    from crossby.ai_tools.headless_cli import usage_from
    from crossby.ai_tools.plan_process import read_text_bounded

    config_dir = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    try:
        # The native directory encoding varies by CLI build and path length.
        # The fresh UUID and the records' cwd bind accounting to this launch.
        paths = list((config_dir / "projects").glob(f"*/{session_id}.jsonl"))
        if len(paths) != 1:
            return None
        path = paths[0]
        text = read_text_bounded(path, limit=16 * 1024 * 1024)
        snapshots: dict[str, TokenUsage] = {}
        for line in text.splitlines():
            if not line.strip():
                continue
            event = json.loads(line)
            if not isinstance(event, dict) or event.get("type") != "assistant":
                continue
            if event.get("sessionId") != session_id or event.get("isSidechain") is True:
                continue
            if event.get("cwd") != str(working_dir):
                continue
            message = event.get("message")
            if not isinstance(message, dict):
                continue
            usage = usage_from(
                message.get("usage"),
                total="total_tokens",
                input_tokens="input_tokens",
                output_tokens="output_tokens",
                cached="cache_read_input_tokens",
                session_id=session_id,
            )
            message_id = message.get("id")
            if usage is not None and isinstance(message_id, str) and message_id:
                snapshots[message_id] = usage
    except (OSError, UnicodeError, ValueError):
        # Accounting is optional, including when persistence is disabled.
        return None
    if not snapshots:
        return None
    counts = {}
    for field in ("total_tokens", "input_tokens", "output_tokens", "cached_tokens"):
        values = [getattr(usage, field) for usage in snapshots.values()]
        reported = [value for value in values if value is not None]
        counts[field] = sum(reported) if reported else None
    return TokenUsage(**counts, session_id=session_id)


def _open_posix_directory(path: Path) -> int:
    """Open an absolute directory without following any path component."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    current_fd = os.open(path.anchor, flags)
    try:
        for component in path.parts[1:]:
            next_fd = os.open(component, flags, dir_fd=current_fd)
            os.close(current_fd)
            current_fd = next_fd
    except OSError:
        os.close(current_fd)
        raise
    return current_fd


def _open_or_create_posix_directories(parent_fd: int, components: tuple[str, ...]) -> int:
    """Create and open descendants relative to one anchored directory descriptor."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    current_fd = os.dup(parent_fd)
    try:
        for component in components:
            if component in {"", ".", ".."}:
                raise OSError(f"unsafe plan-root path component: {component!r}")
            with suppress(FileExistsError):
                os.mkdir(component, dir_fd=current_fd)
            next_fd = os.open(component, flags, dir_fd=current_fd)
            os.close(current_fd)
            current_fd = next_fd
    except OSError:
        os.close(current_fd)
        raise
    return current_fd


_PLACEHOLDER_SESSION_ID = "00000000-0000-4000-8000-000000000000"
# Stands in for the private MCP settings file when only the command is sized.
_PLACEHOLDER_MCP_CONFIG = Path("/tmp/crossby-claude-mcp-00000000/mcp.json")
# A read-only session gets only these built-in tools: reading, searching and
# the project's skills. ``--tools`` is a closed set, so the write and shell
# tools are absent rather than denied, whatever the ambient allow rules say.
# ``--restricted`` was rejected: on 2.1.317 it also stops the folder's
# CLAUDE.md from loading, and a responder must keep its folder's instructions.
_READ_ONLY_TOOLS = "Read,Grep,Glob,Skill"
# Hooks run commands outside the tool set, so a read-only session disables them.
_READ_ONLY_SETTINGS = '{"disableAllHooks":true}'
# An isolated one also makes the file tools refuse paths outside the working
# directories (the session's folder and --add-dir), whatever allow rules say.
_ISOLATED_SETTINGS = (
    '{"disableAllHooks":true,"permissions":{"blockReadsOutsideWorkingDirectories":true}}'
)


def _new_session_id() -> str:
    return str(uuid.uuid4())


def _is_uuid(value: str) -> bool:
    try:
        return str(uuid.UUID(value)) == value.lower()
    except ValueError:
        return False


class ClaudeAdapter(AbstractAITool):
    """Adapter for Claude Code CLI."""

    TOOL_ID: ClassVar[AIToolID] = AIToolID.CLAUDE
    # Unattended ``--print --resume`` and ``--session-id`` were verified on
    # 2.1.316, and the read-only profile on 2.1.317; the unattended floor
    # (2.1.263) predates both.
    HEADLESS_RESUME_VERIFIED_VERSION: ClassVar[str | None] = "2.1.316"
    HEADLESS_READ_ONLY_VERIFIED_VERSION: ClassVar[str | None] = "2.1.317"
    # A persona folder's instructions and skills; verified live in a plain
    # folder (docs/unattended-headless-verification.md#persona-folders).
    OWNED_WORKSPACE_LAYOUT: ClassVar[OwnedWorkspaceLayout | None] = OwnedWorkspaceLayout(
        instructions="CLAUDE.md",
        skills=".claude/skills",
        verified_version="2.1.317",
        mcp="command_line",
        mcp_verified_version="2.1.322",
    )
    # Verified live on the read-only floor; see
    # docs/unattended-headless-verification.md#what-read-only-blocks.
    HEADLESS_READ_ONLY_RESTRICTIONS: ClassVar[
        Mapping[RestrictionChannel, tuple[RestrictionState, str]]
    ] = {
        RestrictionChannel.FILE_EDITS: (
            RestrictionState.ENFORCED,
            "closed --tools set (Read, Grep, Glob, Skill) has no write or edit tool",
        ),
        RestrictionChannel.SHELL_COMMANDS: (
            RestrictionState.ENFORCED,
            "closed --tools set has no Bash tool",
        ),
        RestrictionChannel.SHELL_WRITES: (
            RestrictionState.ENFORCED,
            "closed --tools set has no Bash tool",
        ),
        RestrictionChannel.HOOKS: (
            RestrictionState.ENFORCED,
            '--settings {"disableAllHooks": true}',
        ),
        RestrictionChannel.WEB: (
            RestrictionState.ENFORCED,
            "closed --tools set has no WebFetch or WebSearch tool",
        ),
    }
    # Verified live on 2.1.328 (docs/unattended-headless-verification.md#isolation):
    # Read, Grep and Glob refused a path outside the folder even with an allow rule
    # for it, and --strict-mcp-config left none of the user's own servers loaded.
    HEADLESS_ISOLATED_VERIFIED_VERSION: ClassVar[str | None] = "2.1.328"
    HEADLESS_ISOLATED_RESTRICTIONS: ClassVar[
        Mapping[RestrictionChannel, tuple[RestrictionState, str]]
    ] = {
        RestrictionChannel.READS_OUTSIDE_WORKSPACE: (
            RestrictionState.ENFORCED,
            "permissions.blockReadsOutsideWorkingDirectories, and --strict-mcp-config "
            "loads no MCP server of the user's",
        ),
        RestrictionChannel.MCP_TOOLS: (
            RestrictionState.ENFORCED,
            "--strict-mcp-config loads no MCP server but the session's own",
        ),
    }

    def capabilities(self) -> AIToolCapabilities:
        from crossby.ai_tools.claude_sdk import brokered_profile

        brokered = brokered_profile()
        return AIToolCapabilities(
            tool_id=AIToolID.CLAUDE,
            display_name="Claude Code",
            binary="claude",
            tool_type=AIToolType.TERMINAL,
            # `claude update|upgrade` — self-updates the installed CLI. Can update
            # the wrong install under package-manager setups; the service's
            # version-unchanged warning surfaces that mismatch.
            update_command=("claude", "update"),
            supports_model_flag=True,
            headless_flag="--print",
            supports_headless=True,
            subagent_spawning=SubagentSpawnSupport.SUPPORTED,
            supports_effort=True,
            supports_yolo=True,
            supports_resume=True,
            supports_trusted_dirs=True,
            headless=HeadlessCapability(
                transport=HeadlessNativeTransport.HEADLESS_CLI,
                prompt_transport=HeadlessPromptTransport.STDIN,
                native_outputs=(
                    HeadlessNativeOutput.TEXT,
                    HeadlessNativeOutput.JSON,
                    HeadlessNativeOutput.JSONL,
                ),
                interaction_modes=(
                    (HeadlessInteractionMode.UNATTENDED, HeadlessInteractionMode.BROKERED)
                    if brokered is not None
                    else (HeadlessInteractionMode.UNATTENDED,)
                ),
                brokered=brokered,
                supports_response_schema=True,
                # ``--print --resume <id>`` continues the exact session; every new
                # unattended session gets an explicit ``--session-id`` (verified on
                # 2.1.316), so the returned ID is always one crossby chose.
                supports_resume=True,
                # A closed built-in tool set without write or shell tools.
                supports_read_only=True,
                # Claude owns approvals itself; ``--print`` has no writable-root
                # selector, so a sandbox=False request cannot be preserved.
                sandbox_behavior=PlanRequestBehavior.TOOL_MANAGED,
                approval_behavior=PlanRequestBehavior.PRESERVED,
                command_policy_support=PlanCommandPolicySupport.NATIVE,
                version_requirement=(
                    "Claude Code exposing --print with --permission-prompts none, "
                    "--output-format text|json|stream-json, and --json-schema."
                ),
                verified_version="2.1.263",
                remediation=(
                    "Upgrade Claude Code to 2.1.263 or newer; older builds have no "
                    "--permission-prompts selector, so an unattended run could stall on a "
                    "permission request nobody can answer."
                ),
            ),
            plan_mode=PlanModeCapability(
                supported_launch_approval_modes=(
                    PlanLaunchApprovalMode.YOLO,
                    PlanLaunchApprovalMode.AUTO,
                ),
                activation=PlanModeActivation.CLI_ARGUMENT,
                activation_detail="Passes --permission-mode plan before the first user turn.",
                version_requirement="Claude Code exposing --permission-mode plan.",
                verified_version="2.1.263",
                initial_prompt_after_activation=True,
                artifact_location=PlanArtifactLocation.REQUESTED_PATH,
                artifact_location_detail=(
                    "Claude defaults to ~/.claude/plans and supports a per-launch plansDirectory "
                    "setting for a requested path inside the project."
                ),
                artifact_path_template="~/.claude/plans/<generated-name>.md",
                transport=PlanSessionTransport.INTERACTIVE_CLI,
                artifact_source=PlanArtifactSource.REQUESTED_PATH,
                binding=PlanSessionBinding.ISOLATED_RUN_PATH,
                interaction=PlanInteractionSupport.TERMINAL,
                sandbox_behavior=PlanRequestBehavior.TOOL_MANAGED,
                approval_behavior=PlanRequestBehavior.TOOL_MANAGED,
                command_policy_support=PlanCommandPolicySupport.NATIVE,
                command_policy_detail=(
                    "Uses per-invocation --allowedTools while excluding user, project, and "
                    "local settings sources so ambient allowlists cannot widen the request."
                ),
            ),
            supports_accept_edits=True,
            supports_auto=True,
            supports_stop_hook=True,
            supports_session_start_hook=True,
            supports_user_prompt_submit_hook=True,
            # Both dialects stated explicitly rather than left to the model
            # default, so the capability matrix reads the same in every adapter.
            hook_output_dialect=HookOutputDialect.HOOK_SPECIFIC_OUTPUT,
            hook_stop_dialect=HookStopDialect.BLOCK_DECISION,
            supports_usage_reporting=True,
            # Session-scoped scenes: Claude takes a whole scene on the command
            # line — an MCP config file (strict), a settings file for skill
            # overrides, and per-agent --disallowedTools entries.
            supports_scene_launch=True,
            scene_settings_flag="--settings",
            scene_mcp_config_flag="--mcp-config",
            scene_mcp_strict_flag="--strict-mcp-config",
            scene_tool_denylist_flag="--disallowedTools",
        )

    def _subagent_spawning_status(self, context: SubagentLaunchContext) -> SubagentSpawnStatus:
        from crossby.ai_tools.claude_readiness import claude_readiness

        return claude_readiness(self, context)

    def build_resume_command(
        self,
        session_id: str,
        *,
        working_dir: Path | None = None,
        network_access: bool | None = None,
        sandbox: bool = True,
    ) -> list[str] | None:
        """Resume a Claude session: ``claude --resume <session_id>``.

        Accepts and ignores the sandbox context (Claude does not hard-confine
        writes); the keyword-only params keep polymorphic dispatch TypeError-free.
        """
        return ["claude", "--resume", session_id]

    def locate_sessions(self, project_path: Path) -> list[SessionRef]:
        return claude_reader.locate_sessions(project_path)

    def read_session(self, ref: SessionRef) -> ConversationTranscript:
        return claude_reader.read_session(ref)

    def session_instruction_args(self, instructions: str) -> list[str]:
        return ["--append-system-prompt", instructions]

    def initial_message_args(self, prompt: str) -> list[str]:
        """Claude accepts the initial message as a positional argument."""
        return [prompt]

    def parse_transcript(self, transcript_path: Path) -> TokenUsage:
        from crossby.ai_tools.session_usage import parse_provider_transcript

        usage = parse_provider_transcript(transcript_path, self.TOOL_ID)
        # Standardize model IDs from Claude's dashed format to canonical dotted format
        for breakdown in usage.model_breakdown:
            breakdown.model = self.standardize_model_id(breakdown.model)
        return usage

    def is_model_compatible(self, model: str) -> bool:
        """Claude CLI accepts only claude-* model IDs."""
        return model.lower().startswith("claude-")

    def plan_mode_args(self) -> list[str]:
        """Claude supports --permission-mode plan."""
        return ["--permission-mode", "plan"]

    def plan_approval_args(self, mode: PlanLaunchApprovalMode) -> list[str]:
        if mode is PlanLaunchApprovalMode.YOLO:
            # --dangerously-skip-permissions replaces Plan with bypassPermissions.
            # In an interactive terminal, making bypass available preserves Plan
            # while natively bypassing its tool permission checks.
            return ["--allow-dangerously-skip-permissions"]
        if mode is PlanLaunchApprovalMode.AUTO:
            return ["--settings", '{"useAutoModeDuringPlan":true}']
        return super().plan_approval_args(mode)

    def plan_output_args(self, plan_output_dir: Path, *, working_dir: Path) -> list[str]:
        """Select Claude's documented project-relative ``plansDirectory``."""
        relative = plan_output_dir.resolve().relative_to(working_dir.resolve())
        value = "." if relative == Path(".") else f"./{relative}"
        settings = json.dumps({"plansDirectory": value}, separators=(",", ":"))
        return ["--settings", settings]

    def _validate_headless_request(
        self, request: HeadlessSessionRequest, **kwargs: Any
    ) -> HeadlessSessionRequest:
        from crossby.ai_tools.claude_sdk import SDK_REMEDIATION, load_sdk
        from crossby.ai_tools.headless import HeadlessUnsupportedError

        if request.interaction_mode is HeadlessInteractionMode.BROKERED:
            try:
                load_sdk()
            except Exception:
                raise HeadlessUnsupportedError(
                    "Claude brokered sessions require a compatible optional SDK. "
                    f"{SDK_REMEDIATION}",
                    tool_id=self.TOOL_ID,
                    capability=self.capabilities().headless,
                ) from None
        return super()._validate_headless_request(request, **kwargs)

    def _validate_headless_requirements(self, request: HeadlessSessionRequest) -> None:
        """Reject schema requests Claude cannot answer with structured output."""
        from crossby.ai_tools.headless import HeadlessRequestError, HeadlessUnsupportedError

        if request.read_only and request.command_policy is not None:
            raise HeadlessRequestError(
                "A read-only Claude Code session has no shell, so it cannot take a command policy.",
                tool_id=self.TOOL_ID,
                capability=self.capabilities().headless,
            )
        if (
            request.resume_id is not None
            and request.interaction_mode is HeadlessInteractionMode.UNATTENDED
            and not _is_uuid(request.resume_id)
        ):
            raise HeadlessRequestError(
                "Claude Code session IDs are UUIDs; the requested resume ID is not one.",
                tool_id=self.TOOL_ID,
                capability=self.capabilities().headless,
            )

        if (
            request.response_schema is not None
            and request.native_output is HeadlessNativeOutput.TEXT
            and request.interaction_mode is HeadlessInteractionMode.UNATTENDED
        ):
            raise HeadlessUnsupportedError(
                "Claude Code exposes schema-constrained structured_output only through its JSON "
                "or streaming-JSON result envelope.",
                tool_id=self.TOOL_ID,
                capability=self.capabilities().headless,
            )

    def _headless_argv_for_validation(
        self, request: HeadlessSessionRequest, **_kwargs: object
    ) -> list[str]:
        """Return Claude's complete command, including any serialized schema."""
        if request.interaction_mode is HeadlessInteractionMode.BROKERED:
            from crossby.ai_tools.claude_sdk import sdk_command

            return sdk_command(request)
        # The real run adds ``--session-id <uuid>``; size the argv the same way.
        if request.mcp_servers:
            return self._headless_command(
                request, session_id=_PLACEHOLDER_SESSION_ID, mcp_config=_PLACEHOLDER_MCP_CONFIG
            )
        return self._headless_command(request, session_id=_PLACEHOLDER_SESSION_ID)

    @staticmethod
    def _session_mcp_config(request: HeadlessSessionRequest) -> str:
        """The session's MCP servers as the JSON file ``--mcp-config`` reads."""
        from crossby.models.config import MCPServerConfig
        from crossby.sync.mcp import _to_json_entry

        servers = {
            name: _to_json_entry(MCPServerConfig(**entry))
            for name, entry in request.mcp_servers.items()
        }
        return json.dumps({"mcpServers": servers}, separators=(",", ":"))

    def _headless_command(
        self,
        request: HeadlessSessionRequest,
        *,
        session_id: str | None = None,
        mcp_config: Path | None = None,
    ) -> list[str]:
        """Build the exact unattended ``claude --print`` invocation.

        ``request.resume_id`` continues that session with ``--resume``.
        Otherwise ``session_id`` pins the new session's ID with ``--session-id``:
        a ``claude`` started inside another Claude Code session would otherwise
        inherit the parent's session ID, so two agents could share one session.
        """
        native_formats = {
            # TEXT is read from the JSON result envelope: plain text carries no
            # session ID, is_error or permission_denials to check.
            HeadlessNativeOutput.TEXT: "json",
            HeadlessNativeOutput.JSON: "json",
            HeadlessNativeOutput.JSONL: "stream-json",
        }
        command = [
            "claude",
            "--print",
            "--output-format",
            native_formats[request.native_output],
            # Nobody is available to answer, so anything that would prompt is
            # denied natively instead of waiting on a terminal that is not there.
            "--permission-prompts",
            "none",
        ]
        if request.native_output is HeadlessNativeOutput.JSONL:
            # Verified on 2.1.263: --print rejects stream-json without --verbose.
            command.append("--verbose")
        if request.response_schema is not None:
            command.extend(
                ("--json-schema", json.dumps(request.response_schema, separators=(",", ":")))
            )
        if request.resume_id is not None:
            command.extend(("--resume", request.resume_id))
        elif session_id is not None:
            command.extend(("--session-id", session_id))
        if request.model:
            command.extend(("--model", self.normalize_model_format(request.model)))
        if request.effort is not None:
            command.extend(self.effort_args(request.effort))
        for path in request.trusted_dirs:
            command.extend(("--add-dir", str(path)))
        if request.read_only:
            # Verified on 2.1.317: a closed --tools set leaves no write or shell
            # tool to call (forced write attempts had nothing to call), while the
            # folder's CLAUDE.md and skills still load. Unlike --setting-sources
            # or --restricted, it keeps the folder's own setup.
            settings = _ISOLATED_SETTINGS if request.isolated else _READ_ONLY_SETTINGS
            command.extend(("--tools", _READ_ONLY_TOOLS, "--settings", settings))
            if request.isolated:
                # The user's own MCP servers (claude.ai's Drive or Gmail, say) would
                # otherwise load, and a server reads whatever it can reach.
                command.append("--strict-mcp-config")
        if request.mcp_servers:
            # Verified on 2.1.322: without the allow rule a call to the server's
            # tool is denied under --permission-prompts none; with it the call runs.
            # No --strict-mcp-config: the user's own servers still load, and a
            # project server of the same name is replaced by this one. The
            # definitions go in a private file, never on the command line,
            # where any local account could read a credential in them.
            if mcp_config is None:
                raise ValueError("a session with MCP servers needs their configuration file")
            command.extend(("--mcp-config", str(mcp_config)))
            command.extend(("--allowedTools", *(f"mcp__{name}" for name in request.mcp_servers)))
        if request.command_policy is not None:
            command.extend(
                self.allowed_commands_args(list(request.command_policy.allowed_commands))
            )
            # Exclude ambient settings sources so no user, project, or local
            # allowlist can widen the session-scoped command policy.
            command.extend(("--setting-sources", ""))
        return command

    def _run_headless_session(
        self,
        request: HeadlessSessionRequest,
        version: str,
        context: HeadlessRuntimeContext,
    ) -> HeadlessSessionResult:
        """Run one unattended ``claude --print`` turn and normalize its result."""
        if request.interaction_mode is HeadlessInteractionMode.BROKERED:
            from crossby.ai_tools.claude_sdk import run_sdk_session

            normalized = request.model_copy(
                update={
                    "model": self.normalize_model_format(request.model) if request.model else None
                }
            )
            return run_sdk_session(normalized, context)

        from crossby.ai_tools.headless_cli import (
            MISSING,
            capture_failure_warnings,
            complete_session,
            frame_streamer,
            non_blank_text,
            parse_json_lines,
            parse_json_object,
            recognized_frame_kind,
            run_managed_command,
        )

        streaming = request.native_output is HeadlessNativeOutput.JSONL
        expected_session = request.resume_id or _new_session_id()
        mcp_root: str | None = None
        try:
            if request.mcp_servers:
                import tempfile

                # mkdtemp makes the folder owner-only, and so is the file in it.
                mcp_root = tempfile.mkdtemp(prefix="crossby-claude-mcp-")
                mcp_config = Path(mcp_root) / "mcp.json"
                descriptor = os.open(mcp_config, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                    handle.write(self._session_mcp_config(request))
                argv = self._headless_command(
                    request, session_id=expected_session, mcp_config=mcp_config
                )
            else:
                argv = self._headless_command(request, session_id=expected_session)
            output = run_managed_command(
                context,
                argv=argv,
                cwd=request.working_dir,
                extra_env={"NO_COLOR": "1"},
                stdin_text=request.prompt,
                on_stdout_lines=(
                    frame_streamer(
                        context,
                        kind_of=lambda frame: recognized_frame_kind(
                            frame, field="type", recognized=_CLAUDE_STREAM_EVENT_KINDS
                        ),
                        provenance_of=lambda frame: {
                            "session_id": non_blank_text(frame.get("session_id"))
                        },
                        on_frame=lambda frame: context.record_account_usage(
                            claude_rate_limit_usage(frame)
                            if frame.get("session_id") == expected_session
                            else None
                        ),
                    )
                    if streaming
                    else None
                ),
            )
        finally:
            if mcp_root is not None:
                shutil.rmtree(mcp_root, ignore_errors=True)
        warnings = capture_failure_warnings(output)
        if output.overflowed or output.undecodable:
            return context.complete(
                HeadlessTerminalStatus.INVALID_OUTPUT,
                exit_code=output.returncode,
                warnings=warnings,
            )
        session_id: str | None = None
        envelope: dict[str, Any] | None = None
        if not streaming:  # TEXT and JSON both run --output-format json
            envelope = parse_json_object(output.stdout)
            if envelope is not None and envelope.get("type") != "result":
                envelope = None
        else:
            frames = parse_json_lines(output.stdout)
            if frames is None:
                return context.complete(
                    HeadlessTerminalStatus.INVALID_OUTPUT,
                    exit_code=output.returncode,
                    warnings=(*warnings, "Claude Code emitted malformed streaming JSON."),
                )
            # Progress and provenance were already emitted live by the streamer.
            result_count = 0
            saw_result = False
            for frame in frames:
                observed_session_id = non_blank_text(frame.get("session_id"))
                context.validate_provenance(session_id=observed_session_id)
                session_id = session_id or observed_session_id
                if saw_result:
                    warning = (
                        "Claude Code emitted multiple final result envelopes."
                        if non_blank_text(frame.get("type")) == "result"
                        else "Claude Code emitted a frame after its final result envelope."
                    )
                    return context.complete(
                        HeadlessTerminalStatus.INVALID_OUTPUT,
                        exit_code=output.returncode,
                        session_id=session_id,
                        warnings=(*warnings, warning),
                    )
                if non_blank_text(frame.get("type")) == "result":
                    result_count += 1
                    envelope = frame
                    saw_result = True
            if result_count > 1:
                return context.complete(
                    HeadlessTerminalStatus.INVALID_OUTPUT,
                    exit_code=output.returncode,
                    session_id=session_id,
                    warnings=(*warnings, "Claude Code emitted multiple final result envelopes."),
                )
        if envelope is None:
            return context.complete(
                HeadlessTerminalStatus.INVALID_OUTPUT,
                exit_code=output.returncode,
                session_id=session_id,
                warnings=(*warnings, "Claude Code did not emit its final result envelope."),
            )

        session_id = session_id or non_blank_text(envelope.get("session_id"))
        if session_id is not None and session_id != expected_session:
            return context.complete(
                HeadlessTerminalStatus.INVALID_OUTPUT,
                exit_code=output.returncode,
                warnings=(
                    *warnings,
                    "Claude Code reported a different session than the one crossby requested.",
                ),
            )
        denials = envelope.get("permission_denials")
        denials = denials if isinstance(denials, list) else []
        # Native denial entries include untrusted tool names and proposed input;
        # keep only their locally computed count in caller-visible diagnostics.
        if denials:
            context.add_denial(
                f"Claude Code reported {len(denials)} permission denials under "
                "--permission-prompts none"
            )
        # Stripped as the plain-text wire was.
        response_text = (non_blank_text(envelope.get("result")) or "").strip() or None
        # ``subtype`` stays "success" on a failed turn (verified on 2.1.263), so
        # ``is_error`` is the only authoritative native failure signal.
        native_error = envelope.get("is_error")
        if not isinstance(native_error, bool):
            return context.complete(
                HeadlessTerminalStatus.INVALID_OUTPUT,
                exit_code=output.returncode,
                session_id=session_id,
                warnings=(
                    *warnings,
                    "Claude Code omitted its authoritative boolean is_error marker.",
                ),
            )
        if native_error:
            warnings = (
                *warnings,
                "Claude Code reported a native error result.",
            )
            # On an error result ``result`` holds Claude Code's error wording
            # ("Not logged in · Please run /login"), never an answer.
            context.note_failure_evidence(
                non_blank_text(envelope.get("result")),
                http_status=envelope.get("api_error_status"),
            )
        return complete_session(
            context,
            request,
            status=(
                HeadlessTerminalStatus.FAILED
                if native_error or output.returncode != 0
                else HeadlessTerminalStatus.SUCCEEDED
            ),
            exit_code=output.returncode,
            response_text=response_text,
            native_object=envelope,
            structured_output=envelope.get("structured_output", MISSING),
            native_status=non_blank_text(envelope.get("terminal_reason"))
            or non_blank_text(envelope.get("subtype")),
            session_id=session_id,
            usage=_reported_usage(envelope, session_id),
            warnings=warnings,
        )

    def _run_plan_session(
        self,
        request: PlanSessionRequest,
        version: str,
        interaction_handler: PlanInteractionHandler | None,
    ) -> PlanSessionResult:
        """Collect exactly one plan from a unique Claude ``plansDirectory``."""
        from crossby.ai_tools.plan_mode import (
            PlanArtifactAmbiguousError,
            PlanArtifactMalformedError,
            PlanArtifactMissingError,
            PlanBindingMismatchError,
            PlanTransportError,
        )
        from crossby.ai_tools.plan_process import read_text_bounded, run_interactive

        deadline = time.monotonic() + request.timeout_seconds
        capability = self.capabilities().plan_mode
        working_dir = request.working_dir.resolve()
        session_id = str(uuid.uuid4())

        def remaining_timeout() -> float:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise PlanTransportError(
                    "Claude Code plan session exceeded its timeout.",
                    tool_id=self.TOOL_ID,
                    capability=capability,
                    session_id=session_id,
                )
            return remaining

        if interaction_handler is not terminal_interaction_handler:
            interaction = PlanInteraction(
                kind=PlanInteractionKind.QUESTION,
                question_id="terminal-interaction-consent",
                prompt=(
                    "Pass terminal_interaction_handler to allow Claude Code to use the attached "
                    "terminal during plan collection."
                ),
                session_id=session_id,
            )
            raise PlanInteractionRequiredError(
                "Claude Code collection requires explicit terminal interaction consent; pass "
                "terminal_interaction_handler.",
                interaction=interaction,
                tool_id=self.TOOL_ID,
                capability=capability,
            )
        root = (
            request.plan_output_dir
            if request.plan_output_dir is not None
            else working_dir / ".crossby" / "plan-sessions"
        ).resolve()
        if not root.is_relative_to(working_dir):
            from crossby.ai_tools.plan_mode import PlanArtifactLocationError

            raise PlanArtifactLocationError.for_tool(
                tool_id=self.TOOL_ID,
                display_name=self.capabilities().display_name,
                capability=capability,
                requested_dir=root,
            )
        root_fd: int | None = None
        root_stat: os.stat_result | None = None
        workspace_fd: int | None = None
        try:
            if os.name == "posix":
                workspace_fd = _open_posix_directory(working_dir)
                workspace_stat = os.fstat(workspace_fd)
                if not os.path.samestat(workspace_stat, working_dir.lstat()):
                    raise OSError("working directory was replaced while opening it")
                relative_root = root.relative_to(working_dir)
                root_fd = _open_or_create_posix_directories(workspace_fd, relative_root.parts)
                root_stat = os.fstat(root_fd)
                if not os.path.samestat(root_stat, root.lstat()):
                    raise OSError("plan root was replaced while creating or opening it")
            else:
                root.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            if root_fd is not None:
                os.close(root_fd)
            raise PlanTransportError(
                f"Claude Code plan root could not be created or opened safely: {exc}",
                tool_id=self.TOOL_ID,
                capability=capability,
                paths=(root,),
            ) from exc
        finally:
            if workspace_fd is not None:
                os.close(workspace_fd)
        run_dir = root / session_id
        try:
            if root_fd is not None:
                os.mkdir(session_id, dir_fd=root_fd)
            else:
                run_dir.mkdir(parents=False, exist_ok=False)
        except OSError as exc:
            if root_fd is not None:
                os.close(root_fd)
            raise PlanTransportError(
                f"Claude Code isolated plan directory could not be created: {exc}",
                tool_id=self.TOOL_ID,
                capability=capability,
                session_id=session_id,
                paths=(run_dir,),
            ) from exc

        succeeded = False
        run_fd: int | None = None
        try:
            run_stat = (
                os.stat(session_id, dir_fd=root_fd, follow_symlinks=False)
                if root_fd is not None
                else run_dir.lstat()
            )
            if not stat.S_ISDIR(run_stat.st_mode):
                raise OSError("isolated plan directory was replaced before launch")
            if os.name == "posix":
                run_fd = os.open(
                    session_id if root_fd is not None else run_dir,
                    os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                    dir_fd=root_fd,
                )
                if not os.path.samestat(run_stat, os.fstat(run_fd)):
                    raise OSError("isolated plan directory was replaced before launch")

            def validate_run_directory() -> None:
                try:
                    current = run_dir.lstat()
                    anchored = (
                        os.stat(session_id, dir_fd=root_fd, follow_symlinks=False)
                        if root_fd is not None
                        else current
                    )
                    current_root = root.lstat() if root_stat is not None else None
                except OSError:
                    current = None
                    anchored = None
                    current_root = None
                if (
                    current is None
                    or anchored is None
                    or not stat.S_ISDIR(current.st_mode)
                    or not os.path.samestat(run_stat, current)
                    or not os.path.samestat(run_stat, anchored)
                    or (
                        root_stat is not None
                        and (current_root is None or not os.path.samestat(root_stat, current_root))
                    )
                ):
                    raise PlanBindingMismatchError(
                        "Claude Code's plan root or isolated plan directory was replaced during "
                        "collection.",
                        tool_id=self.TOOL_ID,
                        capability=capability,
                        session_id=session_id,
                        paths=(run_dir,),
                    )

            validate_run_directory()
            command = self.build_launch_command(
                model=request.model,
                initial_message=request.prompt,
                plan_mode=True,
                allowed_commands=(
                    list(request.command_policy.allowed_commands)
                    if request.command_policy is not None
                    else None
                ),
                trusted_dirs=[str(path) for path in request.trusted_dirs] or None,
                effort=request.effort,
                working_dir=working_dir,
                plan_output_dir=run_dir,
                sandbox=request.sandbox,
                _skip_plan_version_check=True,
            )
            command.extend(("--session-id", session_id))
            if request.command_policy is not None:
                command.extend(("--setting-sources", ""))
            try:
                exit_code = run_interactive(
                    command,
                    cwd=working_dir,
                    timeout=remaining_timeout(),
                )
            except subprocess.TimeoutExpired as exc:
                raise PlanTransportError(
                    f"Claude Code planning process timed out after {exc.timeout} seconds.",
                    tool_id=self.TOOL_ID,
                    capability=capability,
                    session_id=session_id,
                    paths=(run_dir,),
                ) from None
            except (OSError, subprocess.SubprocessError) as exc:
                raise PlanTransportError(
                    f"Claude Code planning process failed: {exc}",
                    tool_id=self.TOOL_ID,
                    capability=capability,
                    session_id=session_id,
                    paths=(run_dir,),
                ) from exc

            if exit_code != 0:
                raise PlanTransportError(
                    f"Claude Code planning process exited with status {exit_code}.",
                    tool_id=self.TOOL_ID,
                    capability=capability,
                    exit_code=exit_code,
                    session_id=session_id,
                    paths=(run_dir,),
                )

            remaining_timeout()
            validate_run_directory()
            remaining_timeout()
            entries = (
                [run_dir / name for name in os.listdir(run_fd)]
                if run_fd is not None
                else list(run_dir.iterdir())
            )
            entry_stats = {
                path: os.stat(
                    path.name if run_fd is not None else path,
                    dir_fd=run_fd,
                    follow_symlinks=False,
                )
                for path in entries
            }
            remaining_timeout()
            symlinks = tuple(
                path for path, info in entry_stats.items() if stat.S_ISLNK(info.st_mode)
            )
            if symlinks:
                raise PlanArtifactMalformedError(
                    "Claude Code produced a symlink in the isolated plan directory; refusing it.",
                    tool_id=self.TOOL_ID,
                    capability=capability,
                    exit_code=exit_code,
                    session_id=session_id,
                    paths=symlinks,
                )
            candidates = [
                path
                for path, info in entry_stats.items()
                if stat.S_ISREG(info.st_mode) and path.suffix == ".md"
            ]
            if not candidates:
                raise PlanArtifactMissingError(
                    "Claude Code exited successfully without a Markdown plan in its isolated "
                    "plansDirectory.",
                    tool_id=self.TOOL_ID,
                    capability=capability,
                    exit_code=exit_code,
                    session_id=session_id,
                    paths=(run_dir,),
                )
            if len(candidates) != 1 or len(entries) != 1:
                raise PlanArtifactAmbiguousError(
                    "Claude Code produced multiple or unexpected artifacts in the isolated plan "
                    "directory.",
                    tool_id=self.TOOL_ID,
                    capability=capability,
                    exit_code=exit_code,
                    session_id=session_id,
                    paths=tuple(entries),
                )
            artifact = candidates[0]
            try:
                plan = read_text_bounded(
                    Path(artifact.name) if run_fd is not None else artifact,
                    dir_fd=run_fd,
                    expected_stat=entry_stats[artifact],
                )
            except (OSError, UnicodeError) as exc:
                raise PlanArtifactMalformedError(
                    f"Claude Code plan artifact violated the bounded UTF-8 contract: {exc}",
                    tool_id=self.TOOL_ID,
                    capability=capability,
                    exit_code=exit_code,
                    session_id=session_id,
                    paths=(artifact,),
                ) from exc
            remaining_timeout()
            validate_run_directory()
            remaining_timeout()
            if not plan.strip():
                raise PlanArtifactMalformedError(
                    "Claude Code produced a blank plan artifact.",
                    tool_id=self.TOOL_ID,
                    capability=capability,
                    exit_code=exit_code,
                    session_id=session_id,
                    paths=(artifact,),
                )
            usage = _plan_session_usage(working_dir, session_id)
            remaining_timeout()
            result = PlanSessionResult(
                tool=self.TOOL_ID,
                version=version,
                plan=plan,
                session_id=session_id,
                native_mode="--permission-mode plan",
                artifact_source=PlanArtifactSource.REQUESTED_PATH,
                binding=PlanSessionBinding.ISOLATED_RUN_PATH,
                exit_code=exit_code,
                artifact_id=artifact.name,
                artifact_path=artifact,
                usage=usage,
            )
            succeeded = True
            return result
        except (OSError, ValueError) as exc:
            raise PlanTransportError(
                f"Claude Code plan session failed after creating its isolated directory: {exc}",
                tool_id=self.TOOL_ID,
                capability=capability,
                session_id=session_id,
                paths=(run_dir,),
            ) from exc
        finally:
            if run_fd is not None:
                os.close(run_fd)
            if not succeeded:
                # Retain failed/partial artifacts for inspection. Removing only
                # an empty directory cannot destroy a replacement run's files.
                with suppress(OSError):
                    if root_fd is not None:
                        os.rmdir(session_id, dir_fd=root_fd)
                    else:
                        run_dir.rmdir()
            if root_fd is not None:
                os.close(root_fd)

    def _finalize_launch_command(self, cmd: list[str]) -> list[str]:
        """Collapse Crossby's Claude settings fragments into one settings source.

        Claude treats repeated ``--settings`` options as replacement, not a
        merge. Plan-output routing is emitted before scene arguments, so keep
        earlier keys authoritative while folding a generated scene settings
        file (for example ``skillOverrides``) into the same inline JSON value.
        """
        settings_flag = self.capabilities().scene_settings_flag or "--settings"
        settings_pairs = [
            (index, cmd[index + 1])
            for index, token in enumerate(cmd[:-1])
            if token == settings_flag
            and (cmd[index + 1].lstrip().startswith("{") or Path(cmd[index + 1]).is_file())
        ]
        if len(settings_pairs) < 2:
            return cmd

        sources: list[dict[str, Any]] = []
        try:
            for _, value in settings_pairs:
                raw = value if value.lstrip().startswith("{") else Path(value).read_text()
                parsed = json.loads(raw)
                if not isinstance(parsed, dict):
                    raise TypeError("Claude settings must be a JSON object")
                sources.append(parsed)
        except (OSError, json.JSONDecodeError, TypeError) as exc:
            from crossby.ai_tools.plan_mode import PlanModeAdapterContractError

            raise PlanModeAdapterContractError(
                f"Claude Code could not combine plan and scene settings: {exc}",
                tool_id=self.TOOL_ID,
                capability=self.capabilities().plan_mode,
            ) from exc

        merged: dict[str, Any] = {}
        for source in sources:
            for key, value in source.items():
                merged.setdefault(key, value)

        combined = json.dumps(merged, separators=(",", ":"), sort_keys=True)
        result: list[str] = []
        emitted = False
        settings_indexes = {index for index, _ in settings_pairs}
        index = 0
        while index < len(cmd):
            if index in settings_indexes:
                if not emitted:
                    result.extend((settings_flag, combined))
                    emitted = True
                index += 2
                continue
            result.append(cmd[index])
            index += 1
        return result

    def plan_dir_args(self, plan_dir: str) -> list[str]:
        """Claude uses --add-dir for plan directory access."""
        return ["--add-dir", plan_dir]

    def normalize_model_format(self, model_id: str) -> str:
        """Claude uses dashed format for model IDs."""
        if model_id.startswith("claude-"):
            import re

            # Convert claude-haiku-4.5 -> claude-haiku-4-5
            return re.sub(r"(\d)\.(\d)", r"\1-\2", model_id)
        return model_id

    def standardize_model_id(self, raw_model_id: str) -> str:
        """Convert Claude's dashed format back to the internal dotted format."""
        if raw_model_id.startswith("claude-"):
            import re

            # Convert claude-haiku-4-5 -> claude-haiku-4.5
            return re.sub(r"(\d)-(\d)", r"\1.\2", raw_model_id)
        return raw_model_id

    def preserve_session_data(self, working_dir: Path, main_checkout_path: Path) -> bool:
        """Copy Claude Code session data from source directory to target's project dir.

        Claude Code stores sessions in ``~/.claude/projects/<encoded-path>/``.
        The path encoding replaces every ``/`` with ``-`` **and** every ``.``
        with ``-``, so ``/Users/foo/.worktrees/bar`` becomes
        ``-Users-foo--worktrees-bar``.

        Files are copied without overwriting any that already exist in the
        target's session directory, so existing memory and settings are
        preserved.
        """
        claude_projects_dir = Path.home() / ".claude" / "projects"

        wt_encoded = _encode_claude_path(working_dir)
        main_encoded = _encode_claude_path(main_checkout_path)

        wt_session_dir = claude_projects_dir / wt_encoded
        main_session_dir = claude_projects_dir / main_encoded

        if not wt_session_dir.exists():
            logger.debug(
                "claude.preserve_session_data.no_source",
                working_dir=str(working_dir),
            )
            return True

        main_session_dir.mkdir(parents=True, exist_ok=True)

        copied = 0
        for item in wt_session_dir.iterdir():
            dest = main_session_dir / item.name
            if dest.exists():
                continue
            if item.is_file():
                shutil.copy2(item, dest)
                copied += 1
            elif item.is_dir():
                shutil.copytree(item, dest)
                copied += 1

        logger.info(
            "claude.preserve_session_data.copied",
            working_dir=str(working_dir),
            main=str(main_checkout_path),
            items=copied,
        )
        return True

    def session_data_dirs(self) -> list[str]:
        return [".claude"]

    def allowed_commands_args(self, commands: list[str]) -> list[str]:
        """Translate canonical patterns to Claude --allowedTools flags.

        Canonical ``"cmd:args"`` becomes ``"Bash(cmd:args)"``.
        """
        from crossby.config.claude_allowlist import canonical_to_claude

        patterns = [canonical_to_claude(cmd) for cmd in commands]
        if not patterns:
            return []
        return ["--allowedTools", *patterns]

    def structured_output_args(self, json_schema: dict[str, Any]) -> list[str]:
        return ["--output-format", "json", "--json-schema", json.dumps(json_schema)]

    def headless_prompt_stdin_args(self) -> list[str] | None:
        """Claude reads a headless prompt from stdin under ``--print`` with no
        positional prompt (``--input-format`` "only works with ``--print``")."""
        return ["--print"]

    def unwrap_structured_output(self, raw: str) -> str:
        """Unwrap Claude's ``--print --output-format json`` envelope.

        Claude wraps the model response in:
        ``{"type": "result", "is_error": bool, "result": "<str>",
           "structured_output": {...}, ...}``

        Prefers ``structured_output`` (schema-conformant object, re-serialized
        to JSON). Falls back to ``result`` (a JSON string for structured
        prompts, plain text otherwise). Returns ``raw`` unchanged when the
        output is not an envelope so plain-text and markdown prompts still work.
        """
        from crossby.handoff.summarizer import SummarizerParseError

        stripped = raw.strip()
        try:
            envelope = json.loads(stripped)
        except json.JSONDecodeError:
            return raw
        if not isinstance(envelope, dict) or envelope.get("type") != "result":
            return raw
        if envelope.get("is_error"):
            msg = envelope.get("result") or "unknown error"
            raise SummarizerParseError(f"Claude reported an error: {msg}")
        structured = envelope.get("structured_output")
        if structured is not None:
            return json.dumps(structured)
        result = envelope.get("result")
        if result is not None:
            return str(result)
        return raw

    def effort_args(self, effort: EffortLevel) -> list[str]:
        """Claude uses the native ``--effort <level>`` flag."""
        return ["--effort", effort.value]

    def yolo_args(self) -> list[str]:
        """Claude uses ``--dangerously-skip-permissions``."""
        return ["--dangerously-skip-permissions"]

    def accept_edits_args(self) -> list[str]:
        """Claude auto-applies edits with ``--permission-mode acceptEdits``."""
        return ["--permission-mode", "acceptEdits"]

    def auto_args(self) -> list[str]:
        """Claude's classifier-mediated guarded autonomy: ``--permission-mode auto``.

        This is a real launch flag. Claude itself reports "unavailable" and
        degrades if the account/model is ineligible — that is a Claude-side
        decision, not a crossby error.
        """
        return ["--permission-mode", "auto"]

    def scene_launch_concerns(self) -> set[str]:
        """Claude scopes MCP, skills, and agents at launch."""
        return {"mcp", "skills", "agents"}

    def scene_launch_args(self, scene: SceneLaunchContext) -> SceneLaunchArgs:
        """Render a scene into session-scoped Claude flags — nothing tracked.

        Three levers, emitted only when the scene actually narrows the concern:

        - **MCP** → an ``.crossby/scene/<name>/launch/mcp.json`` of the selected
          servers, passed as ``--mcp-config <file> --strict-mcp-config`` so
          Claude loads *only* those for the session (mirrors the persistent
          engine, which no-ops when nothing is deselected).
        - **skills** → a ``settings.json`` of ``skillOverrides: {"<name>":
          "off"}`` for each deselected skill, passed as ``--settings <file>``.
          Gated on ``claude >= 2.1.129`` (older builds silently ignore the key);
          on an older/unknown build the overrides are skipped with a warning.
        - **agents** → ``--disallowedTools "Agent(<name>)"`` per deselected
          subagent.

        Writes nothing into ``.claude/`` or ``.mcp.json``.
        """
        import warnings

        from crossby.config.skills import SKILLS_DIR, list_skills
        from crossby.scenes import projection, versioning
        from crossby.scenes.launch import SceneLaunchArgs, mcp_json_config
        from crossby.sync.agents import _AGENT_TARGET_PATHS

        caps = self.capabilities()
        args: list[str] = []

        # MCP — strict config of exactly the selected servers.
        if scene.narrows_mcp():
            path = scene.write_artifact("mcp.json", mcp_json_config(scene.selected_mcp()))
            args += [caps.scene_mcp_config_flag or "--mcp-config", str(path)]
            if caps.scene_mcp_strict_flag:
                args.append(caps.scene_mcp_strict_flag)

        # skills — skillOverrides off for each deselected skill (version-gated).
        # When the scene omits ``skills``, ``resolve_scene`` selects the whole
        # universe (an absent selector filters nothing), so ``selected("skills")``
        # is a superset of the on-disk skills and the disable set is empty — the
        # ``if skills_disable`` guard is the concern-narrowing gate, mirroring MCP.
        skills_dir = scene.project_root / SKILLS_DIR[AIToolID.CLAUDE]
        skills_disable = set(list_skills(skills_dir)) - scene.selected("skills")
        if skills_disable:
            version = versioning.detect_tool_version(AIToolID.CLAUDE)
            if versioning.at_least(version, versioning.CLAUDE_SKILL_OVERRIDES_MIN):
                overrides = {name: "off" for name in sorted(skills_disable)}
                body = {"skillOverrides": overrides}
                settings = json.dumps(body, indent=2, sort_keys=True) + "\n"
                path = scene.write_artifact("settings.json", settings)
                args += [caps.scene_settings_flag or "--settings", str(path)]
            else:
                floor = ".".join(map(str, versioning.CLAUDE_SKILL_OVERRIDES_MIN))
                detected = ".".join(map(str, version)) if version else "unknown"
                warnings.warn(
                    f"skillOverrides needs claude >= {floor} (detected {detected}); "
                    f"{len(skills_disable)} deselected skill(s) not filtered for this launch.",
                    UserWarning,
                    stacklevel=2,
                )

        # agents — block each deselected subagent via --disallowedTools.
        agents_target = _AGENT_TARGET_PATHS.get(str(AIToolID.CLAUDE))
        if agents_target is not None:
            universe = projection.scene_names(scene.project_root, agents_target, "agents")
            agents_disable = universe - scene.selected("agents")
            if agents_disable:
                args.append(caps.scene_tool_denylist_flag or "--disallowedTools")
                args += [f"Agent({name})" for name in sorted(agents_disable)]

        return SceneLaunchArgs(args=tuple(args))


def _reported_usage(envelope: dict[str, Any], session_id: str | None) -> TokenUsage | None:
    """Tokens, the reported cost and the models used, from one result envelope.

    ``total_cost_usd`` is Claude Code's own figure, passed through unchanged;
    ``modelUsage`` is keyed by the models that served the turn.
    """
    from crossby.ai_tools.headless_cli import optional_int, usage_from
    from crossby.ai_tools.session_usage import reported_usd
    from crossby.models.usage_detail import ModelUsage, UsageDetails

    usage = usage_from(
        envelope.get("usage"),
        total="total_tokens",
        input_tokens="input_tokens",
        output_tokens="output_tokens",
        cached="cache_read_input_tokens",
        session_id=session_id,
    )
    cost = envelope.get("total_cost_usd")
    models = envelope.get("modelUsage")
    names = (
        [name for name in models if isinstance(name, str) and name.strip()]
        if isinstance(models, dict)
        else []
    )
    # ``num_turns`` counts the model's turns: one per tool round, plus the answer
    # (verified on 2.1.322: 1 with no tool call, 3 after a Read and a Grep).
    turns = envelope.get("num_turns")
    steps = (
        turns - 1 if isinstance(turns, int) and not isinstance(turns, bool) and turns >= 1 else None
    )
    raw = envelope.get("usage")
    raw = raw if isinstance(raw, dict) else {}
    items = []
    if isinstance(models, dict):
        for name in names:
            data = models[name] if isinstance(models[name], dict) else {}
            try:
                items.append(
                    ModelUsage(
                        model=name,
                        provider=data.get("provider"),
                        cost_basis=data.get("costBasis"),
                        reported_cost_usd=reported_usd(data.get("costUSD")),
                        input_tokens=optional_int(data.get("inputTokens")),
                        output_tokens=optional_int(data.get("outputTokens")),
                        cached_tokens=optional_int(data.get("cacheReadInputTokens")),
                        cache_creation_tokens=optional_int(data.get("cacheCreationInputTokens")),
                        reasoning_tokens=optional_int(data.get("thinkingTokens")),
                    )
                )
            except ValueError:
                continue

    def uniform(field: str) -> str | None:
        values = {getattr(m, field) for m in items}
        if len(items) != len(names) or None in values or not values:
            return None
        return str(values.pop()) if len(values) == 1 else "mixed"

    def counter(native: str, field: str) -> int | None:
        value = optional_int(raw.get(native))
        if value is not None:
            return value
        values = [getattr(m, field) for m in items]
        if not values or None in values or len(items) != len(names):
            return None
        return int(sum(values))

    details = UsageDetails(
        models=tuple(items),
        provider=uniform("provider"),
        cost_basis=uniform("cost_basis"),
        cache_creation_tokens=counter("cache_creation_input_tokens", "cache_creation_tokens"),
        reasoning_tokens=counter("thinking_tokens", "reasoning_tokens"),
    )
    dollars = reported_usd(cost)
    extra = (
        items or details.cache_creation_tokens is not None or details.reasoning_tokens is not None
    )
    if usage is None and steps is None and dollars is None and not extra:
        return None
    return (usage or TokenUsage(session_id=session_id)).model_copy(
        update={
            "tool_steps": steps,
            "reported_cost_usd": dollars,
            "details": details if extra else None,
            "model_breakdown": [ModelBreakdown(model=item.model) for item in items],
        }
    )
