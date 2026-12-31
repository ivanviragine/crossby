"""Cursor CLI adapter."""

from __future__ import annotations

import io
import shutil
import subprocess
import time
import warnings
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar, cast

import structlog

from crossby.ai_tools.base import AbstractAITool
from crossby.ai_tools.plan_mode import (
    PlanInteractionHandler,
    parse_plan_question_options,
    validate_plan_option_selection,
)
from crossby.data import get_models_for_tool
from crossby.handoff.models import ConversationTranscript, SessionRef
from crossby.handoff.readers import cursor as cursor_reader
from crossby.models.ai import (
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
    HookOutputDialect,
    HookStopDialect,
    OwnedWorkspaceLayout,
    PlanApprovalPolicy,
    PlanArtifactLocation,
    PlanArtifactSource,
    PlanCommandPolicySupport,
    PlanInteraction,
    PlanInteractionKind,
    PlanInteractionOutcome,
    PlanInteractionSupport,
    PlanLaunchApprovalMode,
    PlanModeActivation,
    PlanModeCapability,
    PlanNativeBindingID,
    PlanOperation,
    PlanOperationKind,
    PlanPermissionTarget,
    PlanPermissionTargetKind,
    PlanQuestionOption,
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
    from crossby.ai_tools.session_protocol import ProtocolSessionController

logger = structlog.get_logger()
_CURSOR_MESSAGE_LIMIT = 8 * 1024 * 1024
_CURSOR_MESSAGE_ID_BYTES_LIMIT = 1024 * 1024
_CURSOR_MESSAGE_COUNT_LIMIT = 4096

# Cursor encodes reasoning effort in the model ID rather than a flag:
# ``<family>[-thinking]-<effort>[-fast]`` (``claude-opus-5-5-high-fast``,
# ``claude-opus-5-thinking-xhigh``) or, for older families,
# ``<family>-<effort>-thinking`` (``claude-4.6-sonnet-medium-thinking``). GPT-5.5
# spells xhigh as ``extra-high``, and some bare IDs (``gpt-5.3-codex``) are the
# family's default effort. ``none``/``minimal`` exist in the catalog but are not
# Crossby effort levels, so they are recognized only as a position, never chosen.
_EFFORT_WORDS = frozenset({"none", "minimal", "low", "medium", "high", "xhigh", "max"})
_EFFORT_SPELLINGS: dict[EffortLevel, tuple[str, ...]] = {
    EffortLevel.LOW: ("low",),
    EffortLevel.MEDIUM: ("medium",),
    EffortLevel.HIGH: ("high",),
    EffortLevel.XHIGH: ("xhigh", "extra-high"),
    EffortLevel.MAX: ("max",),
}
_EFFORT_ORDER: tuple[EffortLevel, ...] = tuple(_EFFORT_SPELLINGS)
# Tokens that may follow the effort word without being part of the family name.
_TRAILING_VARIANT_TOKENS = frozenset({"fast", "thinking"})
_EFFORT_SLOT = "\0"
_CURSOR_STREAM_EVENT_KINDS = frozenset({"system", "user", "thinking", "assistant", "result"})

# Models that have no "-thinking" variant — appending the suffix produces an invalid ID.
_NO_THINKING_MODELS: frozenset[str] = frozenset({"auto"})

_THINKING_EFFORTS = frozenset({EffortLevel.HIGH, EffortLevel.XHIGH, EffortLevel.MAX})
# The read-only session's closed tool set, in Cursor's proto ToolCall names:
# reading, searching and listing, with no edit, delete, shell or MCP tool.
_READ_ONLY_TOOLS = "read_tool_call,grep_tool_call,glob_tool_call,ls_tool_call,sem_search_tool_call"
_PLAN_ONLY_TOOLS = (
    _READ_ONLY_TOOLS
    + ",create_plan_tool_call,ask_question_tool_call,update_todos_tool_call,read_todos_tool_call"
)
_PLAN_STREAM_TOOLS = frozenset(
    {
        "readToolCall",
        "grepToolCall",
        "globToolCall",
        "lsToolCall",
        "semSearchToolCall",
        "createPlanToolCall",
        "askQuestionToolCall",
        "updateTodosToolCall",
        "readTodosToolCall",
    }
)


def _cursor_acp_initialize_params(client_version: str) -> dict[str, Any]:
    return {
        "protocolVersion": 1,
        "clientCapabilities": {"_meta": {"parameterizedModelPicker": True}},
        "clientInfo": {"name": "crossby", "version": client_version},
    }


def _cursor_acp_session_params(working_dir: Path) -> dict[str, Any]:
    return {"cwd": str(working_dir.resolve()), "mcpServers": []}


def _cursor_acp_prompt_params(session_id: str, prompt: str) -> dict[str, Any]:
    return {"sessionId": session_id, "prompt": [{"type": "text", "text": prompt}]}


def _assistant_texts(frame: dict[str, Any]) -> list[str]:
    """Text blocks of one stream-json ``assistant`` frame."""
    message = frame.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, list):
        return []
    return [
        block["text"]
        for block in content
        if isinstance(block, dict)
        and block.get("type") == "text"
        and isinstance(block.get("text"), str)
    ]


def _effort_template(model: str) -> tuple[str, EffortLevel | None, bool]:
    """Split a Cursor model ID into an effort template and its effort.

    Returns ``(template, effort, explicit)``: ``template`` has the effort token
    replaced by ``_EFFORT_SLOT``; ``explicit`` is False for a bare ID (no effort
    token), whose template gains a slot before any trailing ``-fast``. Only an
    effort word followed solely by ``-fast``/``-thinking`` counts, so an effort
    word inside a family name is never mistaken for the effort.
    """
    tokens = model.split("-")
    end = len(tokens)
    while end > 0 and tokens[end - 1] in _TRAILING_VARIANT_TOKENS:
        end -= 1
    if end > 0 and tokens[end - 1] in _EFFORT_WORDS:
        start = end - 1
        if tokens[start] == "high" and start > 0 and tokens[start - 1] == "extra":
            start -= 1
        word = "-".join(tokens[start:end])
        effort = next((lvl for lvl, names in _EFFORT_SPELLINGS.items() if word in names), None)
        template = "-".join([*tokens[:start], _EFFORT_SLOT, *tokens[end:]])
        return template, effort, True
    base, fast = model.removesuffix("-fast"), model.endswith("-fast")
    return f"{base}-{_EFFORT_SLOT}" + ("-fast" if fast else ""), None, False


def _nearest_effort(requested: EffortLevel, offered: set[EffortLevel]) -> EffortLevel:
    """Pick ``requested`` if offered, else the closest tier (ties go higher)."""
    rank = _EFFORT_ORDER.index(requested)
    return min(
        offered,
        key=lambda lvl: (abs(_EFFORT_ORDER.index(lvl) - rank), -_EFFORT_ORDER.index(lvl)),
    )


def _encoded_effort(model: str) -> EffortLevel | None:
    """Return an explicit effort tier encoded near the end of a Cursor model ID."""
    parts = model.split("[", 1)[0].removesuffix("-fast").split("-")
    if len(parts) > 1 and parts[-2:] == ["extra", "high"]:
        return EffortLevel.XHIGH
    candidate = parts[-2] if parts[-1] == "thinking" and len(parts) > 1 else parts[-1]
    try:
        return EffortLevel(candidate)
    except ValueError:
        return None


def _parameterized_effort(model: str) -> EffortLevel | None:
    """Return an effort value from Cursor's documented bracket overrides."""
    if "[" not in model and "]" not in model:
        return None
    if not model.endswith("]") or model.count("[") != 1 or model.count("]") != 1:
        raise ValueError("malformed bracket overrides")
    parameters = model.rsplit("[", 1)[1][:-1]
    efforts: list[EffortLevel] = []
    for parameter in parameters.split(","):
        key, separator, value = parameter.partition("=")
        key = key.strip()
        if not separator or key != "effort":
            raise ValueError(f"unsupported bracket override {key or parameter.strip()!r}")
        efforts.append(EffortLevel(value.strip()))
    if len(efforts) > 1:
        raise ValueError("multiple effort overrides")
    return efforts[0] if efforts else None


def _cursor_model_base(model: str) -> str:
    """Translate a CLI variant ID to the base ID exposed by ACP's model picker."""
    base = model.split("[", 1)[0].removesuffix("-fast")
    effort_suffixes = (
        "-extra-high",
        "-xhigh",
        "-medium",
        "-high",
        "-low",
        "-max",
    )
    for _pass in range(2):
        if base.endswith("-thinking"):
            base = base.removesuffix("-thinking")
        for suffix in effort_suffixes:
            if base.endswith(suffix):
                base = base.removesuffix(suffix)
                break
    return base


def _cursor_config_option(
    result: dict[str, Any],
    *,
    option_id: str | None = None,
    category: str | None = None,
) -> dict[str, Any]:
    """Return one validated Cursor ACP configuration option from a response."""
    options = result.get("configOptions")
    if not isinstance(options, list) or any(not isinstance(item, dict) for item in options):
        raise ValueError("Cursor ACP omitted valid session configuration options")
    matches = [
        item
        for item in options
        if (option_id is None or item.get("id") == option_id)
        and (category is None or item.get("category") == category)
    ]
    if len(matches) != 1:
        target = option_id or category or "requested"
        raise ValueError(f"Cursor ACP did not advertise exactly one {target} configuration option")
    option = matches[0]
    if not isinstance(option.get("id"), str) or not isinstance(option.get("currentValue"), str):
        raise ValueError("Cursor ACP returned malformed session configuration state")
    values = option.get("options")
    if not isinstance(values, list) or any(
        not isinstance(item, dict) or not isinstance(item.get("value"), str) for item in values
    ):
        raise ValueError("Cursor ACP returned malformed session configuration choices")
    return cast(dict[str, Any], option)


def _cursor_optional_config_option(
    result: dict[str, Any], *, option_id: str
) -> dict[str, Any] | None:
    """Return one validated option when the selected model exposes it."""
    options = result.get("configOptions")
    if not isinstance(options, list) or any(not isinstance(item, dict) for item in options):
        raise ValueError("Cursor ACP omitted valid session configuration options")
    matches = [item for item in options if item.get("id") == option_id]
    if not matches:
        return None
    return _cursor_config_option(result, option_id=option_id)


def _cursor_effort_value(option: dict[str, Any], effort: EffortLevel) -> str | None:
    """Map Crossby's effort vocabulary to one exact ACP option value."""
    values = {item["value"] for item in option["options"]}
    candidates = ("xhigh", "extra-high") if effort is EffortLevel.XHIGH else (effort.value,)
    return next((candidate for candidate in candidates if candidate in values), None)


def _cursor_effort_option(
    result: dict[str, Any], effort: EffortLevel
) -> tuple[dict[str, Any], str] | None:
    """Select the one thought-level option whose choices encode ``effort``."""
    options = result.get("configOptions")
    if not isinstance(options, list) or any(not isinstance(item, dict) for item in options):
        raise ValueError("Cursor ACP omitted valid session configuration options")
    matches: list[tuple[dict[str, Any], str]] = []
    for item in options:
        if item.get("category") != "thought_level":
            continue
        option_id = item.get("id")
        if not isinstance(option_id, str) or not option_id:
            raise ValueError("Cursor ACP returned malformed thought-level configuration")
        option = _cursor_config_option(result, option_id=option_id)
        value = _cursor_effort_value(option, effort)
        if value is not None:
            matches.append((option, value))
    if len(matches) > 1:
        raise ValueError("Cursor ACP advertised ambiguous reasoning-effort configuration")
    return matches[0] if matches else None


class CursorAdapter(AbstractAITool):
    """Adapter for Cursor CLI (``agent`` binary).

    Cursor is an AI-powered IDE with a terminal CLI that supports plan mode,
    model selection, headless execution, and skill discovery.

    Cursor uses its own model ID namespace — e.g. ``claude-sonnet-4-6``,
    ``claude-opus-4-6``, ``gpt-5.3-codex`` — so no format normalization is
    needed.

    Cursor has no effort flag: effort is part of the model ID
    (``claude-opus-5-5-high``), so ``resolve_effort_model`` swaps in the catalog
    sibling that carries the requested effort.
    """

    TOOL_ID: ClassVar[AIToolID] = AIToolID.CURSOR

    def __init__(self, binary: str = "agent") -> None:
        self.binary = binary

    @classmethod
    def _create(cls) -> CursorAdapter:
        from crossby.ai_tools.cursor_family import find_binary

        return cls(find_binary(cls.TOOL_ID) or "")

    # A persona folder's instructions and skills; verified live in a plain
    # folder (docs/unattended-headless-verification.md#persona-folders).
    OWNED_WORKSPACE_LAYOUT: ClassVar[OwnedWorkspaceLayout | None] = OwnedWorkspaceLayout(
        instructions="AGENTS.md", skills=".cursor/skills", verified_version="2026.11.05-86047df"
    )
    # Verified live on the read-only floor; see
    # docs/unattended-headless-verification.md#what-read-only-blocks.
    HEADLESS_READ_ONLY_RESTRICTIONS: ClassVar[
        Mapping[RestrictionChannel, tuple[RestrictionState, str]]
    ] = {
        RestrictionChannel.FILE_EDITS: (
            RestrictionState.ENFORCED,
            "--allowed-tools read, grep, glob, ls and semantic search only",
        ),
        RestrictionChannel.SHELL_COMMANDS: (
            RestrictionState.ENFORCED,
            "--allowed-tools leaves out the shell tool",
        ),
        RestrictionChannel.SHELL_WRITES: (
            RestrictionState.ENFORCED,
            "--allowed-tools leaves out the shell tool",
        ),
        RestrictionChannel.HOOKS: (
            RestrictionState.NOT_ENFORCED,
            "the read-only profile leaves hooks enabled",
        ),
        RestrictionChannel.WEB: (
            RestrictionState.ENFORCED,
            "--allowed-tools leaves out the web tools",
        ),
        RestrictionChannel.READS_OUTSIDE_WORKSPACE: (
            RestrictionState.NOT_ENFORCED,
            "the read tool opens any path",
        ),
    }

    def capabilities(self) -> AIToolCapabilities:
        return AIToolCapabilities(
            tool_id=self.TOOL_ID,
            display_name="Cursor",
            binary=self.binary,
            tool_type=AIToolType.TERMINAL,
            update_command=(self.binary, "update") if self.binary else None,
            supports_model_flag=True,
            headless_flag="--print",
            supports_headless=True,
            supports_effort=True,
            supports_yolo=True,
            headless=HeadlessCapability(
                transport=HeadlessNativeTransport.HEADLESS_CLI,
                # Print mode reads a piped prompt when no prompt argument is given.
                prompt_transport=HeadlessPromptTransport.STDIN,
                # Plain-text output carries no terminal status, so TEXT is served
                # from the stream-json result envelope, never ``--output-format text``.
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
                    transport=HeadlessNativeTransport.ACP,
                    prompt_transport=HeadlessPromptTransport.PROTOCOL,
                    native_outputs=(HeadlessNativeOutput.TEXT,),
                    supports_resume=True,
                    supports_native_abort=True,
                    terminal_event_required=True,
                    terminal_event_authoritative=True,
                    successful_native_statuses=("end_turn",),
                    supported_interaction_kinds=(
                        PlanInteractionKind.QUESTION,
                        PlanInteractionKind.PERMISSION,
                    ),
                    version_requirement="Cursor Agent with the verified ACP v1 protocol.",
                    verified_version="2026.09.10-fd3934a",
                    limitation=(
                        "Only text and exact ACP loadSession resumption are verified. Loaded "
                        "sessions cannot override model or effort; command policy is unavailable."
                    ),
                ),
                supports_response_schema=False,
                # ``--resume <chatId>`` continues the exact chat.
                supports_resume=True,
                # A closed tool set of read and search tools.
                supports_read_only=True,
                successful_native_statuses=("success",),
                sandbox_behavior=PlanRequestBehavior.PRESERVED,
                approval_behavior=PlanRequestBehavior.PRESERVED,
                command_policy_support=PlanCommandPolicySupport.UNSUPPORTED,
                version_requirement=(
                    "Cursor Agent reading a piped prompt in --print with --output-format "
                    "json|stream-json, --trust, --resume, and --allowed-tools."
                ),
                # A piped prompt, --resume, and the read-only tool set were all
                # verified live on this build.
                verified_version="2026.11.05-86047df",
                remediation=(
                    "Upgrade Cursor Agent to the 2026.11.05 build or newer. Cursor exposes no "
                    "final-response JSON Schema flag, so schema-constrained sessions must use "
                    "Claude Code, Codex CLI, or Antigravity CLI."
                ),
            ),
            plan_mode=PlanModeCapability(
                supported_launch_approval_modes=(
                    PlanLaunchApprovalMode.YOLO,
                    PlanLaunchApprovalMode.AUTO,
                ),
                activation=PlanModeActivation.CLI_ARGUMENT,
                activation_detail="Passes --mode plan before the first user turn.",
                version_requirement="Cursor Agent exposing --mode plan.",
                verified_version="2026.09.02-c22c1a3",
                initial_prompt_after_activation=True,
                artifact_location=PlanArtifactLocation.SESSION,
                artifact_location_detail=(
                    "Cursor returns its plan in the interactive session and exposes no launch "
                    "option that guarantees an on-disk plan file at a requested path."
                ),
                remediation=(
                    "Use run_plan_session() for ACP collection, or use Claude when a specific "
                    "filesystem output directory is required."
                ),
                collector_activation=PlanModeActivation.ACP,
                transport=PlanSessionTransport.ACP,
                additional_transports=(PlanSessionTransport.HEADLESS_CLI,),
                artifact_source=PlanArtifactSource.PROTOCOL_EVENT,
                binding=PlanSessionBinding.SESSION_ID,
                interaction=PlanInteractionSupport.CALLBACK,
                sandbox_behavior=PlanRequestBehavior.PRESERVED,
                approval_behavior=PlanRequestBehavior.PRESERVED,
                supported_approval_policies=(
                    PlanApprovalPolicy.ON_REQUEST,
                    PlanApprovalPolicy.NEVER,
                ),
                command_policy_support=PlanCommandPolicySupport.UNSUPPORTED,
                command_policy_detail=(
                    "The verified Cursor ACP permission request omits authoritative raw command "
                    "input and exposes only display text."
                ),
            ),
            supports_accept_edits=True,
            supports_auto=True,
            supports_sandbox_toggle=True,
            supports_stop_hook=True,
            supports_user_prompt_submit_hook=True,
            # Cursor does fire `sessionStart`, and its `additional_context` does
            # reach the model — both verified against cursor-agent
            # 2026.04.17. Caveats worth knowing before relying on it:
            #   * it is fire-and-forget — the agent loop does not wait for or
            #     enforce a blocking response, so it can inject but not gate;
            #   * it is not supported in cloud agents;
            #   * which events `cursor-agent` fires has varied across versions,
            #     so treat CLI coverage as version-dependent rather than
            #     guaranteed by the docs.
            supports_session_start_hook=True,
            hook_output_dialect=HookOutputDialect.PERMISSION,
            hook_stop_dialect=HookStopDialect.FOLLOWUP_MESSAGE,
            # Cursor is the one tool that defaults hooks to fail-*open*, so a
            # security guard must set HookEntry.fail_closed to be worth
            # anything. `failClosed` is a generic per-script option: Cursor's
            # published docs name it only for beforeShellExecution /
            # beforeMCPExecution / beforeReadFile, but the shipped
            # implementation also honours it on preToolUse — verified by
            # reading cursor-agent's bundled hook runtime, where preToolUse is
            # in the fail-closed event set and a failed hook there is converted
            # into {"permission": "deny"}. Documented as under-documented
            # rather than unsupported.
            hook_fail_open_default=True,
            # No session-scoped scene lever: CURSOR_CONFIG_DIR is Cursor's only
            # per-session config knob, but it relocates the *entire* config base
            # (auth + cli-config.json, not just mcp.json), so pointing it at a
            # scene-only dir would launch Cursor unauthenticated. crossby falls
            # back to persistent ``scene use`` activation for Cursor instead.
        )

    def sandbox_config_args(
        self,
        *,
        autonomy_args: list[str],
        trusted_dirs: list[str] | None,
        working_dir: Path | None,
        network_access: bool | None,
        sandbox: bool | None = None,
    ) -> list[str]:
        """Inherit the Cursor setting unless the caller selects a sandbox."""
        if not self.capabilities().supports_sandbox_toggle:
            return super().sandbox_config_args(
                autonomy_args=autonomy_args,
                trusted_dirs=trusted_dirs,
                working_dir=working_dir,
                network_access=network_access,
            )
        if sandbox is None and self.TOOL_ID is AIToolID.CURSOR:
            return []
        return ["--sandbox", "disabled" if sandbox is False else "enabled"]

    def initial_message_args(self, prompt: str) -> list[str]:
        """Cursor accepts the initial message as a positional argument."""
        return [prompt]

    def parse_transcript(self, transcript_path: Path) -> TokenUsage:
        from crossby.ai_tools.session_usage import parse_provider_transcript

        return parse_provider_transcript(transcript_path, self.TOOL_ID)

    def locate_sessions(self, project_path: Path) -> list[SessionRef]:
        return cursor_reader.locate_sessions(project_path)

    def read_session(self, ref: SessionRef) -> ConversationTranscript:
        return cursor_reader.read_session(ref)

    def is_model_compatible(self, model: str) -> bool:
        """Cursor accepts all model IDs."""
        return True

    def plan_mode_args(self) -> list[str]:
        """Cursor supports ``--mode plan``."""
        return ["--mode", "plan"]

    def _validate_headless_requirements(self, request: HeadlessSessionRequest) -> None:
        """Reject effort requests whose selected model cannot encode the exact tier."""
        from crossby.ai_tools.headless import HeadlessRequestError, HeadlessUnsupportedError

        if (
            request.interaction_mode is HeadlessInteractionMode.BROKERED
            and request.resume_id is not None
            and (request.model is not None or request.effort is not None)
        ):
            raise HeadlessUnsupportedError(
                "Cursor ACP loadSession cannot verify model or effort overrides before prompting.",
                tool_id=self.TOOL_ID,
                capability=self.capabilities().headless,
            )

        if request.effort is None and (
            request.interaction_mode is not HeadlessInteractionMode.BROKERED
            or request.model is None
        ):
            return
        if not request.model:
            raise HeadlessRequestError(
                "Cursor requires an explicit model when effort is requested.",
                tool_id=self.TOOL_ID,
                capability=self.capabilities().headless,
            )

        model = request.model
        try:
            parameterized_effort = _parameterized_effort(model)
        except ValueError as exc:
            raise HeadlessRequestError(
                f"Cursor model {model!r} has invalid effort overrides: {exc}.",
                tool_id=self.TOOL_ID,
                capability=self.capabilities().headless,
            ) from exc
        encoded_effort = _encoded_effort(model)
        if (
            parameterized_effort is not None
            and encoded_effort is not None
            and (parameterized_effort is not encoded_effort)
        ):
            raise HeadlessRequestError(
                f"Cursor model {model!r} contains conflicting effort encodings.",
                tool_id=self.TOOL_ID,
                capability=self.capabilities().headless,
            )
        if request.effort is None:
            return
        if model.split("[", 1)[0] == "auto":
            raise HeadlessRequestError(
                f"Cursor cannot preserve effort={request.effort.value!r} with model='auto' "
                "because the selected model is not known before launch.",
                tool_id=self.TOOL_ID,
                capability=self.capabilities().headless,
            )
        if parameterized_effort is not None:
            if parameterized_effort is request.effort:
                return
            raise HeadlessRequestError(
                f"Cursor cannot preserve effort={request.effort.value!r} with model {model!r}, "
                f"which encodes effort={parameterized_effort.value!r}.",
                tool_id=self.TOOL_ID,
                capability=self.capabilities().headless,
            )

        resolved = self.resolve_effort_model(model, request.effort, warn_on_fallback=False)
        registry = set(get_models_for_tool(AIToolID.CURSOR))
        if resolved not in registry:
            raise HeadlessRequestError(
                f"Cursor cannot preserve effort={request.effort.value!r} with unknown model "
                f"{model!r}.",
                tool_id=self.TOOL_ID,
                capability=self.capabilities().headless,
            )
        if _encoded_effort(resolved) is request.effort:
            return

        template, _current, _explicit = _effort_template(resolved)
        bare = template.replace(f"-{_EFFORT_SLOT}", "")
        has_explicit_sibling = any(
            template.replace(_EFFORT_SLOT, spelling) in registry
            for spellings in _EFFORT_SPELLINGS.values()
            for spelling in spellings
        )
        if request.effort is EffortLevel.MEDIUM and resolved == bare and has_explicit_sibling:
            # The registry documents these bare families (e.g. gpt-5.3-codex)
            # as the medium tier when no explicit -medium sibling exists.
            return
        raise HeadlessRequestError(
            f"Cursor cannot preserve effort={request.effort.value!r} with model {model!r}; "
            f"it resolves to {resolved!r}.",
            tool_id=self.TOOL_ID,
            capability=self.capabilities().headless,
        )

    def _headless_argv_for_validation(
        self, request: HeadlessSessionRequest, **_kwargs: object
    ) -> list[str]:
        """Return Cursor's complete command; the prompt itself is piped on stdin."""
        if request.interaction_mode is HeadlessInteractionMode.BROKERED:
            return self._acp_command(request.sandbox)
        return self._headless_command(request)

    def _acp_command(self, sandbox: bool) -> list[str]:
        return [self.binary, "--sandbox", "enabled" if sandbox else "disabled", "acp"]

    def _acp_message_id(self, update: dict[str, Any]) -> str | None:
        value = update.get("messageId")
        return value if isinstance(value, str) else None

    def _acp_authentication_params(self, initialized: dict[str, Any]) -> dict[str, Any] | None:
        methods = initialized.get("authMethods")
        if not isinstance(methods, list) or not methods:
            return None
        first = methods[0]
        method_id = first.get("id") if isinstance(first, dict) else first
        if not isinstance(method_id, str) or not method_id.strip():
            raise ValueError("Cursor advertised a malformed authentication method")
        return {"methodId": method_id}

    def _brokered_model_settings(
        self, request: HeadlessSessionRequest
    ) -> tuple[str | None, EffortLevel | None, tuple[tuple[str, str], ...]]:
        if request.model is None:
            return None, request.effort, ()
        model_name = request.model.split("[", 1)[0]
        effort = (
            request.effort or _parameterized_effort(request.model) or _encoded_effort(request.model)
        )
        return (
            _cursor_model_base(request.model),
            effort,
            (
                ("thinking", "true" if "-thinking" in model_name else "false"),
                ("fast", "true" if model_name.endswith("-fast") else "false"),
            ),
        )

    def _close_acp_session(
        self, rpc: ProtocolSessionController, session_id: str, request_id: int
    ) -> int | None:
        return rpc.close_cleanly()

    def _headless_command(self, request: HeadlessSessionRequest) -> list[str]:
        """Build the exact unattended ``agent --print`` invocation.

        There is no prompt argument: print mode reads the piped prompt, so its
        size is not bounded by the command line.
        """
        command = [
            self.binary,
            "--print",
            "--output-format",
            "json" if request.native_output is HeadlessNativeOutput.JSON else "stream-json",
            # Without this Cursor stops on its interactive workspace-trust
            # gate, which an unattended session can never answer. Approval of
            # individual tool calls stays separate: --force/--yolo is never
            # emitted here.
            "--trust",
            "--sandbox",
            "enabled" if request.sandbox else "disabled",
        ]
        if request.read_only:
            # Verified on 2026.11.05-86047df: neither --mode ask nor --mode plan
            # stops print mode's edit tool (a forced edit wrote the file), but
            # this closed tool set leaves only read and search tools. The flag
            # is hidden; Cursor validates the names, so a build that renames
            # them fails the session instead of widening it.
            command.extend(("--allowed-tools", _READ_ONLY_TOOLS))
        if request.resume_id is not None:
            command.extend(("--resume", request.resume_id))
        model = self.resolve_effort_model(request.model, request.effort)
        if model:
            command.extend(("--model", model))
        return command

    def _headless_permission_warnings(self, request: HeadlessSessionRequest) -> tuple[str, ...]:
        return (
            "Cursor print mode ran without --force/--yolo, so tool calls needing explicit "
            "approval are not auto-approved and file changes may remain proposals.",
        )

    def _run_headless_session(
        self,
        request: HeadlessSessionRequest,
        version: str,
        context: HeadlessRuntimeContext,
    ) -> HeadlessSessionResult:
        """Run one unattended Cursor print turn and normalize its result envelope."""
        if request.interaction_mode is HeadlessInteractionMode.BROKERED:
            return self._run_brokered_session(request, context)
        from crossby.ai_tools.headless_cli import (
            capture_failure_warnings,
            complete_session,
            frame_streamer,
            non_blank_text,
            parse_json_lines,
            parse_json_object,
            recognized_frame_kind,
            run_managed_command,
            usage_from,
        )

        # TEXT shares the stream-json wire with JSONL (see _headless_command).
        streaming = request.native_output is not HeadlessNativeOutput.JSON
        output = run_managed_command(
            context,
            argv=self._headless_command(request),
            cwd=request.working_dir,
            extra_env={"NO_COLOR": "1"},
            stdin_text=request.prompt,
            on_stdout_lines=(
                frame_streamer(
                    context,
                    kind_of=lambda frame: recognized_frame_kind(
                        frame, field="type", recognized=_CURSOR_STREAM_EVENT_KINDS
                    ),
                    provenance_of=lambda frame: {
                        "session_id": non_blank_text(frame.get("session_id"))
                    },
                )
                if streaming
                else None
            ),
        )
        warnings = (*capture_failure_warnings(output), *self._headless_permission_warnings(request))
        if output.overflowed or output.undecodable:
            return context.complete(
                HeadlessTerminalStatus.INVALID_OUTPUT,
                exit_code=output.returncode,
                warnings=warnings,
            )

        session_id: str | None = None
        envelope: dict[str, Any] | None = None
        # Assistant text after the last tool call (stream-json only): the
        # answer, without the "I'll read X" commentary ``result`` prepends.
        answer_parts: list[str] = []
        if request.native_output is HeadlessNativeOutput.JSON:
            envelope = parse_json_object(output.stdout)
            if envelope is not None and envelope.get("type") != "result":
                envelope = None
        else:
            frames = parse_json_lines(output.stdout)
            if frames is None:
                return context.complete(
                    HeadlessTerminalStatus.INVALID_OUTPUT,
                    exit_code=output.returncode,
                    warnings=(*warnings, "Cursor emitted malformed streaming JSON."),
                )
            # Progress and provenance were already emitted live by the streamer,
            # which never copies Cursor's prompt-echoing ``user`` frame content.
            saw_result = False
            for frame in frames:
                observed_session_id = non_blank_text(frame.get("session_id"))
                context.validate_provenance(session_id=observed_session_id)
                session_id = session_id or observed_session_id
                if saw_result:
                    warning = (
                        "Cursor emitted multiple final result envelopes."
                        if non_blank_text(frame.get("type")) == "result"
                        else "Cursor emitted a frame after its final result envelope."
                    )
                    return context.complete(
                        HeadlessTerminalStatus.INVALID_OUTPUT,
                        exit_code=output.returncode,
                        session_id=session_id,
                        warnings=(*warnings, warning),
                    )
                frame_type = non_blank_text(frame.get("type"))
                if frame_type == "result":
                    envelope = frame
                    saw_result = True
                elif frame_type == "tool_call":
                    answer_parts = []
                elif frame_type == "assistant":
                    answer_parts.extend(_assistant_texts(frame))
        if envelope is None:
            return context.complete(
                HeadlessTerminalStatus.INVALID_OUTPUT,
                exit_code=output.returncode,
                session_id=session_id,
                warnings=(*warnings, "Cursor did not emit its final result envelope."),
            )

        session_id = session_id or non_blank_text(envelope.get("session_id"))
        if request.resume_id is not None and session_id != request.resume_id:
            return context.complete(
                HeadlessTerminalStatus.INVALID_OUTPUT,
                exit_code=output.returncode,
                session_id=session_id,
                warnings=(
                    *warnings,
                    "Cursor reported a different chat than the one crossby resumed.",
                ),
            )
        response_text = non_blank_text(envelope.get("result"))
        answer = non_blank_text("".join(answer_parts))
        # Trim only a prefix of Cursor's own result; otherwise keep it whole.
        if response_text is not None and answer is not None and response_text.endswith(answer):
            response_text = answer.strip()
        native_error = envelope.get("is_error")
        if not isinstance(native_error, bool):
            return context.complete(
                HeadlessTerminalStatus.INVALID_OUTPUT,
                exit_code=output.returncode,
                session_id=session_id,
                warnings=(*warnings, "Cursor omitted its authoritative boolean is_error marker."),
            )
        if native_error:
            warnings = (
                *warnings,
                "Cursor reported a native error result.",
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
            native_status=non_blank_text(envelope.get("subtype")),
            session_id=session_id,
            usage=usage_from(
                envelope.get("usage"),
                input_tokens="inputTokens",
                output_tokens="outputTokens",
                cached="cacheReadTokens",
                session_id=session_id,
            ),
            warnings=warnings,
        )

    def _run_brokered_session(
        self,
        request: HeadlessSessionRequest,
        context: HeadlessRuntimeContext,
    ) -> HeadlessSessionResult:
        """Run an ordinary ACP prompt without entering native plan mode."""
        from crossby.ai_tools.session_protocol import ProtocolSessionController

        rpc = ProtocolSessionController(
            context,
            self._acp_command(request.sandbox),
            cwd=request.working_dir,
        )

        def response(request_id: int, *, replay_session_id: str | None = None) -> dict[str, Any]:
            while True:
                message = rpc.read()
                if message.get("id") != request_id:
                    if "method" in message and "id" in message:
                        raise ValueError("Cursor requested an interaction before session setup")
                    if replay_session_id is not None and message.get("method") == "session/update":
                        params = message.get("params")
                        if not isinstance(params, dict) or params.get("sessionId") != (
                            replay_session_id
                        ):
                            raise ValueError("Cursor replayed a different native session")
                    continue
                result = message.get("result")
                if replay_session_id is not None and result is None and "error" not in message:
                    return {}
                if "error" in message or not isinstance(result, dict):
                    raise ValueError(f"Cursor ACP rejected request {request_id}")
                return result

        rpc.request(
            1,
            "initialize",
            _cursor_acp_initialize_params("session-v1"),
        )
        initialized = response(1)
        auth = self._acp_authentication_params(initialized)
        if auth is not None:
            rpc.request(2, "authenticate", auth)
            response(2)
        if request.resume_id is None:
            rpc.request(3, "session/new", _cursor_acp_session_params(request.working_dir))
            state = response(3)
            session_id = state.get("sessionId")
        else:
            agent_capabilities = initialized.get("agentCapabilities")
            if (
                not isinstance(agent_capabilities, dict)
                or agent_capabilities.get("loadSession") is not True
            ):
                raise ValueError("Cursor ACP did not advertise loadSession")
            rpc.request(
                3,
                "session/load",
                {
                    **_cursor_acp_session_params(request.working_dir),
                    "sessionId": request.resume_id,
                },
            )
            state = response(3, replay_session_id=request.resume_id)
            session_id = request.resume_id
        if not isinstance(session_id, str) or not session_id.strip():
            raise ValueError("Cursor session/new omitted its native session ID")
        context.set_provenance(session_id=session_id)
        rpc.set_abort("session/cancel", {"sessionId": session_id}, notify=True)

        next_id = 4
        model_base, requested_effort, variants = self._brokered_model_settings(request)
        configured_variants: dict[str, str] = {}
        configured_effort: tuple[str, str] | None = None
        if model_base is not None:
            offered = _cursor_config_option(state, option_id="model")
            if model_base not in {option["value"] for option in offered["options"]}:
                raise ValueError("Cursor did not advertise the requested model")
            rpc.request(
                next_id,
                "session/set_config_option",
                {"sessionId": session_id, "configId": "model", "value": model_base},
            )
            state = response(next_id)
            if _cursor_config_option(state, option_id="model")["currentValue"] != model_base:
                raise ValueError("Cursor did not preserve the requested model")
            next_id += 1
        if requested_effort is not None:
            configured = _cursor_effort_option(state, requested_effort)
            if configured is None:
                raise ValueError("Cursor did not advertise the requested effort")
            option, value = configured
            rpc.request(
                next_id,
                "session/set_config_option",
                {"sessionId": session_id, "configId": option["id"], "value": value},
            )
            state = response(next_id)
            confirmed = _cursor_effort_option(state, requested_effort)
            if confirmed is None or confirmed[0]["currentValue"] != value:
                raise ValueError("Cursor did not preserve the requested effort")
            configured_effort = (option["id"], value)
            next_id += 1
        if variants:
            for variant_id, variant_value in variants:
                variant_option = _cursor_optional_config_option(state, option_id=variant_id)
                if variant_option is None:
                    if variant_value == "true":
                        raise ValueError(f"Cursor cannot preserve the requested {variant_id} model")
                    continue
                if variant_value not in {item["value"] for item in variant_option["options"]}:
                    raise ValueError(f"Cursor cannot preserve the requested {variant_id} model")
                rpc.request(
                    next_id,
                    "session/set_config_option",
                    {
                        "sessionId": session_id,
                        "configId": variant_option["id"],
                        "value": variant_value,
                    },
                )
                state = response(next_id)
                if _cursor_config_option(state, option_id=variant_id)["currentValue"] != (
                    variant_value
                ):
                    raise ValueError(f"Cursor did not preserve the requested {variant_id} model")
                configured_variants[variant_id] = variant_value
                next_id += 1
        if (
            model_base is not None
            and _cursor_config_option(state, option_id="model")["currentValue"] != model_base
        ):
            raise ValueError("Cursor reset the requested model while configuring the session")
        if requested_effort is not None:
            final_effort = _cursor_effort_option(state, requested_effort)
            if (
                final_effort is None
                or configured_effort is None
                or final_effort[0]["id"] != configured_effort[0]
                or final_effort[0]["currentValue"] != configured_effort[1]
            ):
                raise ValueError("Cursor reset the requested effort while configuring the session")
        for variant_id, variant_value in configured_variants.items():
            if _cursor_config_option(state, option_id=variant_id)["currentValue"] != variant_value:
                raise ValueError(f"Cursor reset the requested {variant_id} model")
        prompt_id = next_id
        rpc.request(
            prompt_id,
            "session/prompt",
            _cursor_acp_prompt_params(session_id, request.prompt),
        )
        context.emit(HeadlessEventKind.STARTED)
        from crossby.ai_tools.headless_cli import BoundedProgress, tool_event_payload

        chunk_progress = BoundedProgress(context)
        tool_events = 0
        messages: dict[str, io.StringIO] = {}
        message_bytes = 0
        message_id_bytes = 0
        while True:
            message = rpc.read()
            if message.get("id") == prompt_id and "method" not in message:
                result = message.get("result")
                if "error" in message or not isinstance(result, dict):
                    raise ValueError("Cursor ACP prompt failed")
                stop_reason = result.get("stopReason")
                if stop_reason != "end_turn":
                    context.emit(
                        HeadlessEventKind.TERMINAL,
                        terminal_status=HeadlessTerminalStatus.FAILED,
                    )
                    return context.complete(
                        HeadlessTerminalStatus.FAILED,
                        native_status=str(stop_reason or "unknown"),
                        session_id=session_id,
                    )
                break
            method = message.get("method")
            params = message.get("params")
            if method == "session/update":
                if not isinstance(params, dict) or params.get("sessionId") != session_id:
                    raise ValueError("Cursor emitted an update for another session")
                update = params.get("update")
                if not isinstance(update, dict):
                    raise ValueError("Cursor emitted a malformed session update")
                kind = update.get("sessionUpdate")
                if kind == "agent_message_chunk":
                    message_id = self._acp_message_id(update)
                    content = update.get("content")
                    text = content.get("text") if isinstance(content, dict) else None
                    if (
                        not isinstance(message_id, str)
                        or not message_id.strip()
                        or not isinstance(text, str)
                    ):
                        raise ValueError("Cursor message chunk lacked exact ID or text")
                    chunk_bytes = len(text.encode("utf-8"))
                    if message_id not in messages:
                        next_id_bytes = len(message_id.encode("utf-8"))
                        if (
                            len(messages) >= _CURSOR_MESSAGE_COUNT_LIMIT
                            or message_id_bytes + next_id_bytes > _CURSOR_MESSAGE_ID_BYTES_LIMIT
                        ):
                            raise context.transport_error(
                                "Cursor assistant message identifiers exceeded the size limit."
                            )
                        message_id_bytes += next_id_bytes
                    if message_id not in messages and messages:
                        chunk_bytes += 1  # Separator between assistant messages.
                    if message_bytes + chunk_bytes > _CURSOR_MESSAGE_LIMIT:
                        raise context.transport_error(
                            "Cursor assistant messages exceeded the final output size limit."
                        )
                    message_bytes += chunk_bytes
                    if message_id not in messages:
                        messages[message_id] = io.StringIO()
                    # Keep text in a compact buffer; empty/tiny native chunks
                    # must not create an unbounded list of Python objects.
                    messages[message_id].write(text)
                    chunk_progress.note(HeadlessEventKind.ASSISTANT_MESSAGE)
                elif kind in {"tool_call", "tool_call_update"}:
                    tool_id = update.get("toolCallId")
                    if not isinstance(tool_id, str) or not tool_id.strip():
                        raise ValueError("Cursor tool update omitted its native ID")
                    if tool_events < 512:
                        tool_events += 1
                        context.emit(
                            HeadlessEventKind.TOOL_COMPLETED
                            if update.get("status") in {"completed", "failed"}
                            else HeadlessEventKind.TOOL_STARTED,
                            payload=tool_event_payload(tool_id, prompt=request.prompt),
                        )
                    else:
                        context.mark_progress()
                elif kind == "usage_update":
                    chunk_progress.note(HeadlessEventKind.USAGE)
                else:
                    chunk_progress.note(HeadlessEventKind.PROGRESS)
                continue
            if method == "cursor/ask_question" and "id" in message:
                rpc.track_native_request(message)
                _answer_cursor_question(
                    rpc,
                    message,
                    session_id=session_id,
                    handler=context.native_interaction_response,
                    tool_id=self.TOOL_ID,
                    capability=self.capabilities().plan_mode,
                )
                continue
            if method in {"session/request_permission", "cursor/request_permission"} and (
                "id" in message
            ):
                rpc.track_native_request(message)
                _answer_cursor_permission(
                    rpc,
                    message,
                    session_id=session_id,
                    handler=context.native_interaction_response,
                    tool_id=self.TOOL_ID,
                    capability=self.capabilities().plan_mode,
                    deny_automatically=False,
                )
                continue
            if isinstance(method, str) and "id" in message:
                raise ValueError(f"Cursor requested unsupported ACP method {method!r}")
        joined = "\n".join(buffer.getvalue() for buffer in messages.values())
        final_text = joined if joined.strip() else None
        exit_code = self._close_acp_session(rpc, session_id, prompt_id + 1)
        if exit_code not in (None, 0):
            terminal = HeadlessTerminalStatus.FAILED
        elif final_text is None:
            terminal = HeadlessTerminalStatus.INVALID_OUTPUT
            context.add_warning("Cursor ended the turn without assistant text.")
        else:
            terminal = HeadlessTerminalStatus.SUCCEEDED
        context.emit(HeadlessEventKind.TERMINAL, terminal_status=terminal)
        return context.complete(
            terminal,
            final_text=final_text,
            native_status="end_turn",
            exit_code=exit_code,
            session_id=session_id,
        )

    def _collected_plan_capability(self, request: PlanSessionRequest) -> PlanModeCapability:
        if (
            request.transport is not PlanSessionTransport.HEADLESS_CLI
            or request.transport not in self.capabilities().plan_mode.additional_transports
        ):
            return super()._collected_plan_capability(request)
        return self.capabilities().plan_mode.model_copy(
            update={
                "transport": PlanSessionTransport.HEADLESS_CLI,
                "additional_transports": (),
                "collector_activation": PlanModeActivation.CLI_ARGUMENT,
                "collector_verified_version": "2026.11.22-e9042b2",
                "interaction": PlanInteractionSupport.NONE,
                "version_requirement": (
                    "Cursor Agent with --mode plan, --print --output-format stream-json, "
                    "and --allowed-tools."
                ),
                "remediation": (
                    "Use ACP for callback-based questions and final plan outcomes. "
                    "Headless planning requires an explicit model and cannot answer questions."
                ),
            }
        )

    def _validate_collected_plan_requirements(self, request: PlanSessionRequest) -> None:
        """Validate model/effort encodings before prospective workspace creation."""
        from crossby.ai_tools.plan_mode import PlanSessionUnsupportedError

        capability = self._collected_plan_capability(request)
        if request.transport is PlanSessionTransport.HEADLESS_CLI:
            if request.model is None or not request.model.strip():
                raise PlanSessionUnsupportedError(
                    "Cursor headless planning requires an explicit model.",
                    tool_id=self.TOOL_ID,
                    capability=capability,
                )
            from crossby.ai_tools.headless import HeadlessSessionError

            try:
                self._validate_headless_requirements(
                    HeadlessSessionRequest(
                        prompt=request.prompt,
                        working_dir=request.working_dir,
                        model=request.model,
                        effort=request.effort,
                    )
                )
            except HeadlessSessionError as exc:
                raise PlanSessionUnsupportedError(
                    str(exc), tool_id=self.TOOL_ID, capability=capability
                ) from exc
            return
        if request.model is None or not request.model.strip() or request.effort is None:
            raise PlanSessionUnsupportedError(
                "Cursor requires an explicit model and effort for collected plan sessions.",
                tool_id=self.TOOL_ID,
                capability=capability,
            )
        try:
            parameterized_effort = _parameterized_effort(request.model)
        except ValueError as exc:
            raise PlanSessionUnsupportedError(
                f"Cursor model {request.model!r} has invalid effort overrides: {exc}.",
                tool_id=self.TOOL_ID,
                capability=capability,
            ) from exc
        encoded_effort = _encoded_effort(request.model)
        if (
            parameterized_effort is not None
            and encoded_effort is not None
            and parameterized_effort is not encoded_effort
        ):
            raise PlanSessionUnsupportedError(
                f"Cursor model {request.model!r} contains conflicting effort encodings.",
                tool_id=self.TOOL_ID,
                capability=capability,
            )
        declared_effort = parameterized_effort or encoded_effort
        if declared_effort is not None and declared_effort is not request.effort:
            raise PlanSessionUnsupportedError(
                f"Cursor model {request.model!r} encodes effort={declared_effort.value!r}, "
                f"which conflicts with requested effort={request.effort.value!r} for a "
                "collected plan session.",
                tool_id=self.TOOL_ID,
                capability=capability,
            )
        if request.model.split("[", 1)[0] == "auto":
            raise PlanSessionUnsupportedError(
                f"Cursor cannot preserve effort={request.effort.value!r} with model='auto' "
                "because the selected model is not known before launch.",
                tool_id=self.TOOL_ID,
                capability=capability,
            )

    def _run_plan_session(
        self,
        request: PlanSessionRequest,
        version: str,
        interaction_handler: PlanInteractionHandler | None,
    ) -> PlanSessionResult:
        """Collect the blocking ``cursor/create_plan`` request from one ACP session."""
        if request.transport is PlanSessionTransport.HEADLESS_CLI:
            return self._run_headless_plan_session(request, version, interaction_handler)
        from crossby.ai_tools.headless_cli import usage_from
        from crossby.ai_tools.plan_mode import (
            PlanArtifactAmbiguousError,
            PlanArtifactMalformedError,
            PlanArtifactMissingError,
            PlanInteractionRequiredError,
            PlanSessionError,
            PlanSessionUnsupportedError,
            PlanTransportError,
        )
        from crossby.ai_tools.plan_process import JsonRpcProcess

        capability = self.capabilities().plan_mode
        assert request.model is not None and request.effort is not None
        command = [self.binary, "--sandbox", "enabled" if request.sandbox else "disabled"]
        effective_model = request.model
        model_base = _cursor_model_base(effective_model)
        thinking_value = "true" if "-thinking" in effective_model.split("[", 1)[0] else "false"
        fast_value = "true" if effective_model.split("[", 1)[0].endswith("-fast") else "false"
        command.append("acp")
        deadline = time.monotonic() + request.timeout_seconds
        rpc: JsonRpcProcess | None = None
        rpc_closed = False

        def remaining() -> float:
            wait = deadline - time.monotonic()
            if wait <= 0:
                raise TimeoutError("Cursor ACP plan session exceeded its timeout")
            return wait

        def wait_response(request_id: int) -> dict[str, Any]:
            assert rpc is not None
            while True:
                message = rpc.read(timeout=remaining())
                if message.get("id") != request_id:
                    if "method" in message and "id" in message:
                        raise PlanTransportError(
                            f"Cursor ACP requested {message.get('method')!r} before session setup "
                            "completed.",
                            tool_id=self.TOOL_ID,
                            capability=capability,
                        )
                    continue
                if "error" in message:
                    raise PlanTransportError(
                        f"Cursor ACP rejected request {request_id}.",
                        tool_id=self.TOOL_ID,
                        capability=capability,
                        stderr=rpc.stderr,
                    )
                result = message.get("result")
                if not isinstance(result, dict):
                    raise PlanTransportError(
                        "Cursor ACP returned a malformed response.",
                        tool_id=self.TOOL_ID,
                        capability=capability,
                    )
                return result

        try:
            rpc = JsonRpcProcess(command, cwd=request.working_dir, timeout=remaining())
            rpc.request(
                1,
                "initialize",
                _cursor_acp_initialize_params("plan-session-v1"),
            )
            initialized = wait_response(1)
            auth_methods = initialized.get("authMethods")
            if isinstance(auth_methods, list) and auth_methods:
                first = auth_methods[0]
                method_id = first.get("id") if isinstance(first, dict) else first
                if not isinstance(method_id, str) or not method_id:
                    raise PlanTransportError(
                        "Cursor ACP advertised a malformed authentication method.",
                        tool_id=self.TOOL_ID,
                        capability=capability,
                    )
                rpc.request(2, "authenticate", {"methodId": method_id})
                wait_response(2)

            rpc.request(
                3,
                "session/new",
                _cursor_acp_session_params(request.working_dir),
            )
            session_result = wait_response(3)
            session_id = session_result.get("sessionId")
            if not isinstance(session_id, str) or not session_id.strip():
                raise PlanTransportError(
                    "Cursor ACP session/new response omitted sessionId.",
                    tool_id=self.TOOL_ID,
                    capability=capability,
                )
            modes = session_result.get("modes")
            available = modes.get("availableModes") if isinstance(modes, dict) else None
            if not isinstance(available, list) or not any(
                (mode.get("id") if isinstance(mode, dict) else mode) == "plan" for mode in available
            ):
                raise PlanSessionUnsupportedError(
                    "Cursor ACP did not advertise the native plan session mode.",
                    tool_id=self.TOOL_ID,
                    capability=capability,
                    session_id=session_id,
                )
            model_option = _cursor_config_option(session_result, option_id="model")
            model_values = {item["value"] for item in model_option["options"]}
            if model_base not in model_values:
                raise PlanSessionUnsupportedError(
                    f"Cursor ACP did not advertise requested model {request.model!r}.",
                    tool_id=self.TOOL_ID,
                    capability=capability,
                    session_id=session_id,
                )
            rpc.request(
                4,
                "session/set_config_option",
                {"sessionId": session_id, "configId": "model", "value": model_base},
            )
            configured_model = wait_response(4)
            model_option = _cursor_config_option(configured_model, option_id="model")
            if model_option["currentValue"] != model_base:
                raise PlanTransportError(
                    "Cursor ACP did not preserve the requested model.",
                    tool_id=self.TOOL_ID,
                    capability=capability,
                    session_id=session_id,
                )
            effort_config = _cursor_effort_option(configured_model, request.effort)
            if effort_config is None:
                raise PlanSessionUnsupportedError(
                    f"Cursor ACP model {request.model!r} cannot preserve "
                    f"effort={request.effort.value!r}.",
                    tool_id=self.TOOL_ID,
                    capability=capability,
                    session_id=session_id,
                )
            effort_option, effort_value = effort_config
            rpc.request(
                5,
                "session/set_config_option",
                {
                    "sessionId": session_id,
                    "configId": effort_option["id"],
                    "value": effort_value,
                },
            )
            configuration_state = wait_response(5)
            confirmed_effort = _cursor_effort_option(configuration_state, request.effort)
            if (
                confirmed_effort is None
                or confirmed_effort[0]["id"] != effort_option["id"]
                or confirmed_effort[0]["currentValue"] != effort_value
            ):
                raise PlanTransportError(
                    "Cursor ACP did not preserve the requested reasoning effort.",
                    tool_id=self.TOOL_ID,
                    capability=capability,
                    session_id=session_id,
                )
            next_request_id = 6
            configured_variants: dict[str, str] = {}
            for variant_id, variant_value in (
                ("thinking", thinking_value),
                ("fast", fast_value),
            ):
                variant_option = _cursor_optional_config_option(
                    configuration_state,
                    option_id=variant_id,
                )
                if variant_option is None:
                    if variant_value == "true":
                        raise PlanSessionUnsupportedError(
                            f"Cursor ACP model {request.model!r} cannot preserve its "
                            f"{variant_id} setting.",
                            tool_id=self.TOOL_ID,
                            capability=capability,
                            session_id=session_id,
                        )
                    continue
                if variant_value not in {item["value"] for item in variant_option["options"]}:
                    raise PlanSessionUnsupportedError(
                        f"Cursor ACP model {request.model!r} cannot preserve its "
                        f"{variant_id} setting.",
                        tool_id=self.TOOL_ID,
                        capability=capability,
                        session_id=session_id,
                    )
                rpc.request(
                    next_request_id,
                    "session/set_config_option",
                    {
                        "sessionId": session_id,
                        "configId": variant_option["id"],
                        "value": variant_value,
                    },
                )
                configuration_state = wait_response(next_request_id)
                confirmed_variant = _cursor_config_option(
                    configuration_state,
                    option_id=variant_id,
                )
                if confirmed_variant["currentValue"] != variant_value:
                    raise PlanTransportError(
                        f"Cursor ACP did not preserve the requested {variant_id} model setting.",
                        tool_id=self.TOOL_ID,
                        capability=capability,
                        session_id=session_id,
                    )
                configured_variants[variant_id] = variant_value
                next_request_id += 1
            final_model = _cursor_config_option(configuration_state, option_id="model")
            final_effort = _cursor_effort_option(configuration_state, request.effort)
            if final_model["currentValue"] != model_base:
                raise PlanTransportError(
                    "Cursor ACP reset the requested model while configuring the session.",
                    tool_id=self.TOOL_ID,
                    capability=capability,
                    session_id=session_id,
                )
            if (
                final_effort is None
                or final_effort[0]["id"] != effort_option["id"]
                or final_effort[0]["currentValue"] != effort_value
            ):
                raise PlanTransportError(
                    "Cursor ACP reset the requested reasoning effort while configuring the "
                    "session.",
                    tool_id=self.TOOL_ID,
                    capability=capability,
                    session_id=session_id,
                )
            for variant_id, variant_value in configured_variants.items():
                final_variant = _cursor_config_option(
                    configuration_state,
                    option_id=variant_id,
                )
                if final_variant["currentValue"] != variant_value:
                    raise PlanTransportError(
                        f"Cursor ACP reset the requested {variant_id} model setting while "
                        "configuring the session.",
                        tool_id=self.TOOL_ID,
                        capability=capability,
                        session_id=session_id,
                    )
            rpc.request(
                next_request_id,
                "session/set_mode",
                {"sessionId": session_id, "modeId": "plan"},
            )
            wait_response(next_request_id)
            prompt_request_id = next_request_id + 1
            rpc.request(
                prompt_request_id,
                "session/prompt",
                _cursor_acp_prompt_params(session_id, request.prompt),
            )

            plans: list[tuple[str, str]] = []
            usage = None
            prompt_completed = False
            while not prompt_completed:
                message = rpc.read(timeout=remaining())
                if message.get("id") == prompt_request_id and "method" not in message:
                    if "error" in message:
                        raise PlanTransportError(
                            "Cursor ACP session/prompt failed.",
                            tool_id=self.TOOL_ID,
                            capability=capability,
                            session_id=session_id,
                            stderr=rpc.stderr,
                        )
                    result = message.get("result")
                    if not isinstance(result, dict):
                        raise PlanTransportError(
                            "Cursor ACP returned a malformed session/prompt response.",
                            tool_id=self.TOOL_ID,
                            capability=capability,
                            session_id=session_id,
                        )
                    stop_reason = result.get("stopReason")
                    if not isinstance(stop_reason, str) or not stop_reason.strip():
                        raise PlanTransportError(
                            "Cursor ACP returned a malformed session/prompt stopReason.",
                            tool_id=self.TOOL_ID,
                            capability=capability,
                            session_id=session_id,
                        )
                    if stop_reason != "end_turn":
                        raise PlanTransportError(
                            f"Cursor ACP session/prompt ended with stop reason {stop_reason!r}.",
                            tool_id=self.TOOL_ID,
                            capability=capability,
                            session_id=session_id,
                        )
                    usage = usage_from(
                        result.get("usage"),
                        total="totalTokens",
                        input_tokens="inputTokens",
                        output_tokens="outputTokens",
                        cached="cachedReadTokens",
                        session_id=session_id,
                    )
                    prompt_completed = True
                    continue
                method = message.get("method")
                if method == "cursor/create_plan" and "id" in message:
                    params = _cursor_bound_params(
                        message,
                        session_id=session_id,
                        tool_id=self.TOOL_ID,
                        capability=capability,
                    )
                    plan = params.get("plan") or params.get("markdown") or params.get("content")
                    if not isinstance(plan, str):
                        raise PlanArtifactMalformedError(
                            "Cursor create_plan request omitted Markdown content.",
                            tool_id=self.TOOL_ID,
                            capability=capability,
                            session_id=session_id,
                            artifact_id=str(message["id"]),
                        )
                    tool_call_id = params.get("toolCallId")
                    artifact_id = (
                        tool_call_id
                        if isinstance(tool_call_id, str) and tool_call_id.strip()
                        else str(message["id"])
                    )
                    plans.append((artifact_id, plan))
                    interaction = PlanInteraction(
                        kind=PlanInteractionKind.PLAN_APPROVAL,
                        question_id=artifact_id,
                        prompt=str(
                            params.get("overview")
                            or params.get("name")
                            or "Cursor produced the plan. Choose a non-executing outcome."
                        ),
                        options=(
                            PlanQuestionOption(option_id="rejected", label="Keep plan only"),
                            PlanQuestionOption(option_id="cancelled", label="Cancel"),
                        ),
                        session_id=session_id,
                        artifact_id=artifact_id,
                    )
                    if interaction_handler is None:
                        raise PlanInteractionRequiredError(
                            "Cursor requires a final plan outcome; Crossby will not approve "
                            "implementation automatically.",
                            interaction=interaction,
                            tool_id=self.TOOL_ID,
                            capability=capability,
                        )
                    outcome = interaction_handler(interaction)
                    if outcome.outcome is PlanInteractionOutcome.APPROVED:
                        raise PlanInteractionRequiredError(
                            "Approving Cursor's plan would authorize implementation; choose a "
                            "non-executing outcome.",
                            interaction=interaction,
                            tool_id=self.TOOL_ID,
                            capability=capability,
                        )
                    if outcome.outcome is PlanInteractionOutcome.CANCELLED:
                        native_outcome: dict[str, str] = {"outcome": "cancelled"}
                    elif outcome.outcome in {
                        PlanInteractionOutcome.DENIED,
                        PlanInteractionOutcome.SKIPPED,
                    }:
                        native_outcome = {
                            "outcome": "rejected",
                            "reason": outcome.answer or "Plan collected without implementation.",
                        }
                    else:
                        try:
                            selected = validate_plan_option_selection(interaction, outcome)
                            if len(selected) != 1:
                                raise ValueError("final plan outcome requires one native option")
                        except ValueError as exc:
                            raise PlanInteractionRequiredError(
                                "Cursor final plan outcomes require one valid native option ID.",
                                interaction=interaction,
                                tool_id=self.TOOL_ID,
                                capability=capability,
                            ) from exc
                        native_outcome = {"outcome": selected[0]}
                        if selected[0] == "rejected":
                            native_outcome["reason"] = (
                                outcome.answer or "Plan collected without implementation."
                            )
                    rpc.respond(message["id"], {"outcome": native_outcome})
                    continue
                if method == "cursor/ask_question" and "id" in message:
                    _answer_cursor_question(
                        rpc,
                        message,
                        session_id=session_id,
                        handler=interaction_handler,
                        tool_id=self.TOOL_ID,
                        capability=capability,
                    )
                    continue
                if method in {"session/request_permission", "cursor/request_permission"} and (
                    "id" in message
                ):
                    _answer_cursor_permission(
                        rpc,
                        message,
                        session_id=session_id,
                        handler=interaction_handler,
                        tool_id=self.TOOL_ID,
                        capability=capability,
                        deny_automatically=request.approval_policy is PlanApprovalPolicy.NEVER,
                    )
                    continue
                if isinstance(method, str) and "id" in message:
                    raise PlanTransportError(
                        f"Cursor ACP requested unsupported method {method!r}.",
                        tool_id=self.TOOL_ID,
                        capability=capability,
                        session_id=session_id,
                    )

            if not plans:
                raise PlanArtifactMissingError(
                    "Cursor ACP session completed without a blocking cursor/create_plan request.",
                    tool_id=self.TOOL_ID,
                    capability=capability,
                    session_id=session_id,
                )
            unique_plans = list(dict.fromkeys(plan for _, plan in plans))
            if len(plans) != 1 or len(unique_plans) != 1:
                raise PlanArtifactAmbiguousError(
                    "Cursor ACP emitted multiple plan artifacts for one session.",
                    tool_id=self.TOOL_ID,
                    capability=capability,
                    session_id=session_id,
                    artifact_id=",".join(item_id for item_id, _ in plans),
                )
            artifact_id, plan = plans[0]
            if not plan.strip():
                raise PlanArtifactMalformedError(
                    "Cursor ACP emitted a blank plan artifact.",
                    tool_id=self.TOOL_ID,
                    capability=capability,
                    session_id=session_id,
                    artifact_id=artifact_id,
                )
            exit_code = rpc.close()
            rpc_closed = True
            if exit_code != 0:
                raise PlanTransportError(
                    f"Cursor ACP exited with status {exit_code} after completing the session.",
                    tool_id=self.TOOL_ID,
                    capability=capability,
                    exit_code=exit_code,
                    session_id=session_id,
                    stderr=rpc.stderr,
                )
            return PlanSessionResult(
                tool=self.TOOL_ID,
                version=version,
                plan=plan,
                session_id=session_id,
                native_mode="ACP session/set_mode plan",
                artifact_source=PlanArtifactSource.PROTOCOL_EVENT,
                binding=PlanSessionBinding.SESSION_ID,
                exit_code=exit_code,
                artifact_id=artifact_id,
                usage=usage,
            )
        except PlanSessionError:
            raise
        except (OSError, ValueError, EOFError, TimeoutError) as exc:
            raise PlanTransportError(
                f"Cursor ACP plan session failed: {exc}",
                tool_id=self.TOOL_ID,
                capability=capability,
                stderr=rpc.stderr if rpc is not None else None,
            ) from exc
        finally:
            if rpc is not None and not rpc_closed:
                rpc.close()

    def _run_headless_plan_session(
        self,
        request: PlanSessionRequest,
        version: str,
        interaction_handler: PlanInteractionHandler | None,
    ) -> PlanSessionResult:
        """Collect a native print-mode plan with per-run token accounting."""
        from crossby.ai_tools.headless_cli import usage_from
        from crossby.ai_tools.plan_mode import (
            PlanArtifactAmbiguousError,
            PlanArtifactMalformedError,
            PlanArtifactMissingError,
            PlanBindingMismatchError,
            PlanInteractionRequiredError,
            PlanSessionUnsupportedError,
            PlanTransportError,
        )
        from crossby.ai_tools.plan_process import parse_jsonl, run_captured

        capability = self._collected_plan_capability(request)
        if interaction_handler is not None:
            raise PlanSessionUnsupportedError(
                "Cursor headless planning cannot deliver callback answers. Use the ACP "
                "transport for interactive questions and final plan outcomes.",
                tool_id=self.TOOL_ID,
                capability=capability,
            )
        assert request.model is not None
        # Native --mode plan alone does not prevent edits in print mode. Keep
        # only reads and planning tools, excluding shell, MCP, edits, subagents,
        # and mode switching even when the model attempts implementation.
        command = [
            self.binary,
            "--print",
            "--output-format",
            "stream-json",
            "--mode",
            "plan",
            "--trust",
            "--sandbox",
            "enabled" if request.sandbox else "disabled",
            "--allowed-tools",
            _PLAN_ONLY_TOOLS,
            "--model",
            self.resolve_effort_model(request.model, request.effort) or request.model,
        ]
        deadline = time.monotonic() + request.timeout_seconds
        try:
            run = run_captured(
                command,
                cwd=request.working_dir,
                timeout=request.timeout_seconds,
                input_text=request.prompt,
                deadline=deadline,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise PlanTransportError(
                "Cursor headless plan process failed or exceeded its timeout/output limit.",
                tool_id=self.TOOL_ID,
                capability=capability,
            ) from exc
        if run.returncode != 0:
            raise PlanTransportError(
                f"Cursor headless planning exited with status {run.returncode}.",
                tool_id=self.TOOL_ID,
                capability=capability,
                exit_code=run.returncode,
                stderr=run.stderr,
            )
        try:
            frames = parse_jsonl(run.stdout)
        except ValueError as exc:
            raise PlanArtifactMalformedError(
                "Cursor headless planning returned malformed stream-json.",
                tool_id=self.TOOL_ID,
                capability=capability,
            ) from exc

        session_id: str | None = None
        terminal: dict[str, Any] | None = None
        plans: list[tuple[str, str]] = []
        for frame in frames:
            if time.monotonic() >= deadline:
                raise PlanTransportError(
                    "Cursor headless plan collection exceeded its timeout.",
                    tool_id=self.TOOL_ID,
                    capability=capability,
                    session_id=session_id,
                )
            if terminal is not None:
                raise PlanArtifactMalformedError(
                    "Cursor emitted additional output after its terminal plan result.",
                    tool_id=self.TOOL_ID,
                    capability=capability,
                    session_id=session_id,
                )
            emitted_id = frame.get("session_id")
            if session_id is None:
                if (
                    frame.get("type") != "system"
                    or frame.get("subtype") != "init"
                    or not isinstance(emitted_id, str)
                    or not emitted_id.strip()
                    or frame.get("cwd") != str(request.working_dir)
                ):
                    raise PlanBindingMismatchError(
                        "Cursor headless stream omitted the fresh session initialization "
                        "bound to the requested working directory.",
                        tool_id=self.TOOL_ID,
                        capability=capability,
                    )
                session_id = emitted_id
            elif emitted_id != session_id:
                raise PlanBindingMismatchError(
                    "Cursor headless output changed or omitted the bound session ID.",
                    tool_id=self.TOOL_ID,
                    capability=capability,
                    session_id=session_id,
                )
            elif frame.get("type") == "system" and frame.get("subtype") == "init":
                raise PlanBindingMismatchError(
                    "Cursor emitted multiple session initializations.",
                    tool_id=self.TOOL_ID,
                    capability=capability,
                    session_id=session_id,
                )

            kind = frame.get("type")
            if kind == "result":
                if frame.get("subtype") != "success" or frame.get("is_error") is not False:
                    raise PlanTransportError(
                        "Cursor headless planning did not report a successful terminal result.",
                        tool_id=self.TOOL_ID,
                        capability=capability,
                        session_id=session_id,
                    )
                terminal = frame
            elif kind == "interaction_query":
                if frame.get("query_type") == "askQuestionInteractionQuery":
                    raise PlanInteractionRequiredError(
                        "Cursor asked a question that print mode cannot answer. Use the ACP "
                        "transport with an interaction handler.",
                        interaction=PlanInteraction(
                            kind=PlanInteractionKind.QUESTION,
                            question_id="cursor-headless-question",
                            prompt="Cursor requires an interactive planning answer.",
                            session_id=session_id,
                        ),
                        tool_id=self.TOOL_ID,
                        capability=capability,
                    )
            elif kind == "tool_call":
                call = frame.get("tool_call")
                tools = (
                    [key for key in call if key.endswith("ToolCall")]
                    if isinstance(call, dict)
                    else []
                )
                if len(tools) != 1 or tools[0] not in _PLAN_STREAM_TOOLS:
                    raise PlanTransportError(
                        "Cursor emitted a tool outside the closed planning tool set.",
                        tool_id=self.TOOL_ID,
                        capability=capability,
                        session_id=session_id,
                    )
                if tools[0] == "askQuestionToolCall":
                    raise PlanInteractionRequiredError(
                        "Cursor asked a question that print mode cannot answer. Use ACP.",
                        interaction=PlanInteraction(
                            kind=PlanInteractionKind.QUESTION,
                            question_id=str(frame.get("call_id") or "cursor-headless-question"),
                            prompt="Cursor requires an interactive planning answer.",
                            session_id=session_id,
                        ),
                        tool_id=self.TOOL_ID,
                        capability=capability,
                    )
                if tools[0] != "createPlanToolCall" or frame.get("subtype") != "completed":
                    continue
                assert isinstance(call, dict)
                native = call["createPlanToolCall"]
                args = native.get("args") if isinstance(native, dict) else None
                outcome = native.get("result") if isinstance(native, dict) else None
                artifact_id = frame.get("call_id")
                plan = args.get("plan") if isinstance(args, dict) else None
                if (
                    not isinstance(artifact_id, str)
                    or not artifact_id.strip()
                    or call.get("toolCallId") != artifact_id
                    or not isinstance(plan, str)
                    or not plan.strip()
                    or not isinstance(outcome, dict)
                    or not isinstance(outcome.get("success"), dict)
                    or "error" in outcome
                ):
                    raise PlanArtifactMalformedError(
                        "Cursor returned a malformed or unsuccessful native plan tool call.",
                        tool_id=self.TOOL_ID,
                        capability=capability,
                        session_id=session_id,
                    )
                plans.append((artifact_id, plan))
        if terminal is None:
            raise PlanTransportError(
                "Cursor headless stream omitted a successful terminal result.",
                tool_id=self.TOOL_ID,
                capability=capability,
                session_id=session_id,
            )
        if not plans:
            raise PlanArtifactMissingError(
                "Cursor completed without a successful native createPlanToolCall.",
                tool_id=self.TOOL_ID,
                capability=capability,
                session_id=session_id,
            )
        if len(plans) != 1:
            raise PlanArtifactAmbiguousError(
                "Cursor emitted multiple completed native plan artifacts.",
                tool_id=self.TOOL_ID,
                capability=capability,
                session_id=session_id,
            )
        assert session_id is not None
        artifact_id, plan = plans[0]
        return PlanSessionResult(
            tool=self.TOOL_ID,
            version=version,
            plan=plan,
            session_id=session_id,
            native_mode="--mode plan --print --allowed-tools",
            artifact_source=PlanArtifactSource.PROTOCOL_EVENT,
            binding=PlanSessionBinding.SESSION_ID,
            exit_code=run.returncode,
            artifact_id=artifact_id,
            usage=usage_from(
                terminal.get("usage"),
                total="totalTokens",
                input_tokens="inputTokens",
                output_tokens="outputTokens",
                cached="cacheReadTokens",
                session_id=session_id,
            ),
        )

    def yolo_args(self) -> list[str]:
        """Cursor uses ``--force`` (``--yolo`` is an alias)."""
        return ["--force"]

    def auto_args(self) -> list[str]:
        """Use Cursor CLI's native classifier-mediated Smart Auto run mode."""
        return ["--auto-review"]

    def accept_edits_args(self) -> list[str]:
        """No flag needed — the Cursor CLI's default Agent mode *is* accept-edits
        (auto-applies edits, prompts for shell). Declaring
        ``supports_accept_edits=True`` while returning ``[]`` means ``--accept-edits``
        is honored with no warning. (This is the inverse of the Cursor *IDE*
        default, which confirms edits and auto-runs allowlisted commands — the
        CLI and IDE differ.)"""
        return []

    def resolve_effort_model(
        self,
        model: str | None,
        effort: EffortLevel | None,
        *,
        warn_on_fallback: bool = True,
    ) -> str | None:
        """Swap ``model`` for the Cursor catalog ID that encodes ``effort``.

        Cursor bakes effort into the model ID, so the requested effort selects a
        sibling of ``model`` from the bundled Cursor registry:
        ``claude-opus-5-5-medium`` + HIGH -> ``claude-opus-5-5-high``. The
        requested effort overrides one already in the ID; the ``-thinking`` and
        ``-fast`` choices are kept. A bare ID whose family also ships explicit
        efforts (``gpt-5.3-codex``) stands for medium.

        When the family lacks the requested tier, the nearest offered tier is
        used (ties go higher) with a warning. A result is always a registry ID:
        unknown models, families without effort variants (``gemini-3.1-pro``),
        ``auto``, and IDs carrying Cursor's bracket overrides
        (``claude-opus-4-8[effort=high]``, which only some models accept) are
        returned unchanged. As a last resort, a bare ID with a registered
        ``<model>-thinking`` twin still upgrades to it for high/xhigh/max.
        """
        if not model or effort is None or model in _NO_THINKING_MODELS or "[" in model:
            return model

        registry = set(get_models_for_tool(AIToolID.CURSOR))
        template, current, explicit = _effort_template(model)
        offered: dict[EffortLevel, str] = {}
        for level, spellings in _EFFORT_SPELLINGS.items():
            for spelling in spellings:
                candidate = template.replace(_EFFORT_SLOT, spelling)
                if candidate in registry:
                    offered[level] = candidate
                    break
        bare = template.replace(f"-{_EFFORT_SLOT}", "")
        if offered and EffortLevel.MEDIUM not in offered and bare in registry:
            # The family's bare ID (gpt-5.3-codex) is its default, medium tier.
            offered[EffortLevel.MEDIUM] = bare
        if model == offered.get(EffortLevel.MEDIUM):
            current = EffortLevel.MEDIUM

        if not offered:
            thinking = f"{model}-thinking"
            if effort in _THINKING_EFFORTS and not explicit and thinking in registry:
                return thinking
            return model

        chosen = _nearest_effort(effort, set(offered))
        if chosen is not effort and warn_on_fallback:
            kept = " (keeping the model as given)" if chosen is current else ""
            warnings.warn(
                f"Cursor offers no {effort.value!r} effort for {model!r}; "
                f"using {chosen.value!r} ({offered[chosen]!r}) instead{kept}.",
                UserWarning,
                stacklevel=2,
            )
        return offered[chosen]

    def preserve_session_data(self, working_dir: Path, main_checkout_path: Path) -> bool:
        """Copy Cursor session data from source directory to target's project dir.

        Cursor stores sessions in ``~/.cursor/projects/<encoded-path>/``.
        The path encoding strips the leading ``/`` then replaces remaining
        ``/`` with ``-``, so ``/Users/foo/bar`` becomes ``Users-foo-bar``
        (note: no leading dash, unlike Claude Code).

        Files are copied without overwriting any that already exist in the
        target's session directory, so existing data is preserved.
        """
        cursor_projects_dir = Path.home() / ".cursor" / "projects"

        wt_encoded = str(working_dir).lstrip("/").replace("/", "-")
        main_encoded = str(main_checkout_path).lstrip("/").replace("/", "-")

        wt_session_dir = cursor_projects_dir / wt_encoded
        main_session_dir = cursor_projects_dir / main_encoded

        if not wt_session_dir.exists():
            logger.debug(
                "cursor.preserve_session_data.no_source",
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
            "cursor.preserve_session_data.copied",
            working_dir=str(working_dir),
            main=str(main_checkout_path),
            items=copied,
        )
        return True

    def session_data_dirs(self) -> list[str]:
        return [".cursor"]


def _cursor_bound_params(
    message: dict[str, Any],
    *,
    session_id: str,
    tool_id: AIToolID,
    capability: PlanModeCapability,
    require_session_id: bool = False,
) -> dict[str, Any]:
    from crossby.ai_tools.plan_mode import PlanBindingMismatchError, PlanTransportError

    params = message.get("params")
    if not isinstance(params, dict):
        raise PlanTransportError(
            "Cursor ACP request had malformed params.",
            tool_id=tool_id,
            capability=capability,
            session_id=session_id,
        )
    # Cursor's extension methods (cursor/ask_question and cursor/create_plan)
    # omit sessionId in the verified ACP shape. This client creates exactly one
    # session in a dedicated child process, so request correlation plus that
    # process boundary is the binding; standard ACP permission requests do carry
    # sessionId and require it below.
    emitted_session_id = params.get("sessionId")
    if (require_session_id and emitted_session_id != session_id) or (
        emitted_session_id is not None and emitted_session_id != session_id
    ):
        raise PlanBindingMismatchError(
            "Cursor ACP request belonged to a different session.",
            tool_id=tool_id,
            capability=capability,
            session_id=session_id,
            artifact_id=str(message.get("id") or "") or None,
        )
    return params


def _answer_cursor_question(
    rpc: Any,
    message: dict[str, Any],
    *,
    session_id: str,
    handler: PlanInteractionHandler | None,
    tool_id: AIToolID,
    capability: PlanModeCapability,
) -> None:
    from crossby.ai_tools.plan_mode import PlanInteractionRequiredError, PlanTransportError

    params = _cursor_bound_params(
        message,
        session_id=session_id,
        tool_id=tool_id,
        capability=capability,
    )
    raw_questions = params.get("questions")
    if not isinstance(raw_questions, list) or not raw_questions:
        raise PlanTransportError(
            "Cursor ACP ask_question request contained no native questions.",
            tool_id=tool_id,
            capability=capability,
            session_id=session_id,
        )
    tool_call_id = str(params.get("toolCallId") or message.get("id"))
    interactions: list[PlanInteraction] = []
    question_ids: set[str] = set()
    for raw_question in raw_questions:
        if not isinstance(raw_question, dict):
            raise PlanTransportError(
                "Cursor ACP emitted a malformed planning question.",
                tool_id=tool_id,
                capability=capability,
                session_id=session_id,
            )
        question_id = raw_question.get("id")
        prompt = raw_question.get("prompt")
        if not isinstance(question_id, str) or not isinstance(prompt, str):
            raise PlanTransportError(
                "Cursor ACP planning question omitted its ID or prompt.",
                tool_id=tool_id,
                capability=capability,
                session_id=session_id,
            )
        if not question_id.strip() or not prompt.strip():
            raise PlanTransportError(
                "Cursor ACP planning question contained a blank ID or prompt.",
                tool_id=tool_id,
                capability=capability,
                session_id=session_id,
            )
        if question_id in question_ids:
            raise PlanTransportError(
                "Cursor ACP planning questions contained a duplicate native ID.",
                tool_id=tool_id,
                capability=capability,
                session_id=session_id,
            )
        question_ids.add(question_id)
        allow_multiple = raw_question.get("allowMultiple", False)
        if not isinstance(allow_multiple, bool):
            raise PlanTransportError(
                "Cursor ACP planning question had a non-boolean multi-select field.",
                tool_id=tool_id,
                capability=capability,
                session_id=session_id,
            )
        options = parse_plan_question_options(
            raw_question.get("options"),
            require_id=True,
        )
        interactions.append(
            PlanInteraction(
                kind=PlanInteractionKind.QUESTION,
                question_id=question_id,
                prompt=prompt,
                options=options,
                allow_multiple=allow_multiple,
                session_id=session_id,
                artifact_id=tool_call_id,
                request_id=str(message["id"]),
            )
        )

    native_answers: list[dict[str, Any]] = []
    for interaction in interactions:
        if handler is None:
            raise PlanInteractionRequiredError(
                "Cursor requires an answer to continue the planning session.",
                interaction=interaction,
                tool_id=tool_id,
                capability=capability,
            )
        response = handler(interaction)
        if response.outcome in {
            PlanInteractionOutcome.DENIED,
            PlanInteractionOutcome.CANCELLED,
            PlanInteractionOutcome.SKIPPED,
        }:
            rpc.respond(
                message["id"],
                {
                    "outcome": {
                        "outcome": (
                            "cancelled"
                            if response.outcome is PlanInteractionOutcome.CANCELLED
                            else "skipped"
                        ),
                        "reason": response.answer or "Question was not answered.",
                    }
                },
            )
            return
        selected_ids = (
            *((response.option_id,) if response.option_id is not None else ()),
            *response.option_ids,
        )
        if response.answer and selected_ids:
            raise PlanInteractionRequiredError(
                "Cursor planning questions cannot combine answer text with native option IDs.",
                interaction=interaction,
                tool_id=tool_id,
                capability=capability,
            )
        if response.answer and not selected_ids:
            textual_matches = tuple(
                option.option_id
                for option in interaction.options
                if response.answer in {option.option_id, option.label}
            )
            if len(textual_matches) == 1:
                selected_ids = textual_matches
        valid_ids = {option.option_id for option in interaction.options}
        if (
            not selected_ids
            or len(set(selected_ids)) != len(selected_ids)
            or any(option_id not in valid_ids for option_id in selected_ids)
            or (not interaction.allow_multiple and len(selected_ids) != 1)
        ):
            raise PlanInteractionRequiredError(
                "Cursor planning questions require valid native option IDs.",
                interaction=interaction,
                tool_id=tool_id,
                capability=capability,
            )
        native_answers.append(
            {
                "questionId": interaction.question_id,
                "selectedOptionIds": list(selected_ids),
            }
        )
    rpc.respond(
        message["id"],
        {"outcome": {"outcome": "answered", "answers": native_answers}},
    )


def _answer_cursor_permission(
    rpc: Any,
    message: dict[str, Any],
    *,
    session_id: str,
    handler: PlanInteractionHandler | None,
    tool_id: AIToolID,
    capability: PlanModeCapability,
    deny_automatically: bool,
) -> None:
    from crossby.ai_tools.plan_mode import PlanInteractionRequiredError, PlanTransportError

    params = _cursor_bound_params(
        message,
        session_id=session_id,
        tool_id=tool_id,
        capability=capability,
        require_session_id=True,
    )
    options = parse_plan_question_options(
        params.get("options"),
        id_fields=("optionId",),
        label_fields=("name", "label"),
        require_id=True,
    )
    raw_options = params.get("options")
    native_kinds = (
        {
            option["optionId"]: option.get("kind")
            for option in raw_options
            if isinstance(option, dict) and isinstance(option.get("optionId"), str)
        }
        if isinstance(raw_options, list)
        else {}
    )

    def option_of_kind(kind: str) -> str | None:
        return next(
            (option.option_id for option in options if native_kinds.get(option.option_id) == kind),
            None,
        )

    tool_call = params.get("toolCall")
    tool_call_id = tool_call.get("toolCallId") if isinstance(tool_call, dict) else None
    title = tool_call.get("title") if isinstance(tool_call, dict) else None
    native_kind = tool_call.get("kind") if isinstance(tool_call, dict) else None
    if not isinstance(native_kind, str):
        native_kind = ""
    operation_kind = {
        "execute": PlanOperationKind.COMMAND,
        "edit": PlanOperationKind.FILE_CHANGE,
        "delete": PlanOperationKind.FILE_CHANGE,
        "move": PlanOperationKind.FILE_CHANGE,
        "fetch": PlanOperationKind.NETWORK,
    }.get(native_kind, PlanOperationKind.OTHER)
    raw_input = tool_call.get("rawInput") if isinstance(tool_call, dict) else None
    argv: tuple[str, ...] | None = None
    shell_expression: str | None = None
    execution_dir: Path | None = None
    if isinstance(raw_input, dict):
        has_argv_field = "argv" in raw_input
        has_command_field = "command" in raw_input
        raw_argv = raw_input.get("argv")
        raw_command = raw_input.get("command")
        parsed_argv: tuple[str, ...] | None = None
        if (
            isinstance(raw_argv, list)
            and raw_argv
            and all(isinstance(value, str) for value in raw_argv)
        ):
            parsed_argv = tuple(raw_argv)
        has_command = isinstance(raw_command, str) and bool(raw_command.strip())
        if has_argv_field and has_command_field:
            raise PlanTransportError(
                "Cursor ACP permission request contained conflicting command representations.",
                tool_id=tool_id,
                capability=capability,
                session_id=session_id,
            )
        if parsed_argv is not None:
            argv = parsed_argv
        elif has_command:
            shell_expression = raw_command
        raw_cwd = raw_input.get("cwd")
        raw_working_directory = raw_input.get("workingDirectory")
        cwd = raw_cwd if isinstance(raw_cwd, str) and raw_cwd.strip() else None
        working_directory = (
            raw_working_directory
            if isinstance(raw_working_directory, str) and raw_working_directory.strip()
            else None
        )
        if cwd is not None and working_directory is not None and cwd != working_directory:
            raise PlanTransportError(
                "Cursor ACP permission request contained conflicting working directories.",
                tool_id=tool_id,
                capability=capability,
                session_id=session_id,
            )
        selected_directory = cwd if cwd is not None else working_directory
        if selected_directory is not None:
            execution_dir = Path(selected_directory)
    locations = tool_call.get("locations") if isinstance(tool_call, dict) else None
    permission_targets: list[PlanPermissionTarget] = []
    if locations is not None:
        if not isinstance(locations, list):
            raise PlanTransportError(
                "Cursor ACP permission request contained malformed locations.",
                tool_id=tool_id,
                capability=capability,
                session_id=session_id,
            )
        for location in locations:
            path = location.get("path") if isinstance(location, dict) else None
            if not isinstance(path, str) or not path.strip():
                raise PlanTransportError(
                    "Cursor ACP permission request contained malformed locations.",
                    tool_id=tool_id,
                    capability=capability,
                    session_id=session_id,
                )
            permission_targets.append(
                PlanPermissionTarget(
                    kind=(
                        PlanPermissionTargetKind.FILESYSTEM_WRITE
                        if operation_kind is PlanOperationKind.FILE_CHANGE
                        else PlanPermissionTargetKind.RESOURCE
                    ),
                    value=path,
                )
            )
    request_id = str(message.get("id"))
    binding_value = (
        tool_call_id if isinstance(tool_call_id, str) and tool_call_id.strip() else request_id
    )
    native_binding_ids = [PlanNativeBindingID(name="request_id", value=request_id)]
    if isinstance(tool_call_id, str) and tool_call_id.strip():
        native_binding_ids.append(PlanNativeBindingID(name="tool_call_id", value=tool_call_id))
    interaction = PlanInteraction(
        kind=PlanInteractionKind.PERMISSION,
        question_id=request_id,
        prompt=str(title or params.get("reason") or "Cursor requests permission during planning."),
        options=options,
        session_id=session_id,
        artifact_id=binding_value,
        request_id=request_id,
        operation=PlanOperation(
            kind=operation_kind,
            argv=argv,
            shell_expression=shell_expression,
            execution_dir=execution_dir,
            permission_targets=tuple(permission_targets),
            native_binding_ids=tuple(native_binding_ids),
        ),
    )
    if deny_automatically:
        selected = option_of_kind("reject_once") or option_of_kind("reject_always")
    elif handler is None:
        raise PlanInteractionRequiredError(
            "Cursor requires a permission decision to continue planning.",
            interaction=interaction,
            tool_id=tool_id,
            capability=capability,
        )
    else:
        response = handler(interaction)
        if response.outcome is PlanInteractionOutcome.CANCELLED:
            selected = None
        elif response.outcome in {
            PlanInteractionOutcome.DENIED,
            PlanInteractionOutcome.SKIPPED,
        }:
            selected = option_of_kind("reject_once") or option_of_kind("reject_always")
        else:
            if response.answer is not None:
                raise PlanInteractionRequiredError(
                    "Cursor permission decisions do not accept free text.",
                    interaction=interaction,
                    tool_id=tool_id,
                    capability=capability,
                )
            selected_ids = (
                *((response.option_id,) if response.option_id is not None else ()),
                *response.option_ids,
            )
            if len(selected_ids) > 1:
                raise PlanInteractionRequiredError(
                    "Cursor permissions require one valid native option ID.",
                    interaction=interaction,
                    tool_id=tool_id,
                    capability=capability,
                )
            selected = next(iter(selected_ids), None)
            if selected is None and response.outcome is PlanInteractionOutcome.APPROVED:
                selected = option_of_kind("allow_once")
            valid_ids = {option.option_id for option in options}
            if selected is None or selected not in valid_ids:
                raise PlanInteractionRequiredError(
                    "Cursor permissions require one valid native option ID.",
                    interaction=interaction,
                    tool_id=tool_id,
                    capability=capability,
                )
    if selected is None:
        rpc.respond(message["id"], {"outcome": {"outcome": "cancelled"}})
    else:
        rpc.respond(
            message["id"],
            {"outcome": {"outcome": "selected", "optionId": selected}},
        )
