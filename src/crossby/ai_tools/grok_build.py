"""Unified Grok Build backend for the existing Cursor tool ID."""

from __future__ import annotations

import os
import shutil
import subprocess
import time
import warnings
from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path
from typing import Any, ClassVar

from crossby.ai_tools.cursor import (
    CursorAdapter,
    _answer_cursor_permission,
    _cursor_acp_initialize_params,
    _cursor_acp_prompt_params,
    _cursor_acp_session_params,
    _cursor_bound_params,
    _cursor_config_option,
)
from crossby.ai_tools.headless import HeadlessRequestError, HeadlessUnsupportedError
from crossby.ai_tools.headless_cli import usage_from
from crossby.ai_tools.model_utils import classify_tier_universal, has_date_suffix
from crossby.ai_tools.plan_mode import (
    PlanArtifactAmbiguousError,
    PlanArtifactMalformedError,
    PlanArtifactMissingError,
    PlanInteractionHandler,
    PlanSessionUnsupportedError,
    PlanTransportError,
)
from crossby.ai_tools.plan_process import JsonRpcProcess
from crossby.ai_tools.session_protocol import ProtocolSessionController
from crossby.handoff.models import ConversationTranscript, SessionRef
from crossby.handoff.readers import grok_build as grok_reader
from crossby.models.ai import (
    AIModel,
    AIToolCapabilities,
    EffortLevel,
    HeadlessInteractionMode,
    HeadlessNativeOutput,
    HeadlessSessionRequest,
    OwnedWorkspaceLayout,
    PlanApprovalPolicy,
    PlanInteractionKind,
    PlanSessionRequest,
    PlanSessionResult,
    RestrictionChannel,
    RestrictionState,
)
from crossby.utils.versioning import BinaryVersion, detect_binary_version_info

_VERIFIED_VERSION = "2.0.9"
_PLAN_REVIEW = "_x.ai/exit_plan_mode"
_MODEL_CACHE_SECONDS = 30
_ACP_CLOSE_TIMEOUT_SECONDS = 5


@lru_cache(maxsize=8)
def _installed_version(path: str, mtime_ns: int, inode: int) -> BinaryVersion | None:
    # The stat fields invalidate the probe when the installer swaps the binary.
    return detect_binary_version_info(path)


def grok_build_binary() -> str | None:
    """Find the unified CLI without mistaking the older Cursor or Grok CLI for it."""
    aliases = ("cursor-agent", "grok")
    paths = {binary: shutil.which(binary) for binary in ("agent", *aliases)}
    for binary, path in paths.items():
        if path is None:
            continue
        try:
            executable = Path(path).resolve()
            if binary == "agent":
                # An unrelated generic agent executable is not a version probe target.
                grok_home = Path(os.environ.get("GROK_HOME") or Path.home() / ".grok")
                known_targets = {grok_home.expanduser().resolve() / "bin" / "agent-host"}
                for alias in aliases:
                    alias_path = paths[alias]
                    if alias_path is not None:
                        known_targets.add(Path(alias_path).resolve())
                if executable not in known_targets:
                    continue
            stat = executable.stat()
        except (OSError, RuntimeError):
            continue
        version = _installed_version(path, stat.st_mtime_ns, stat.st_ino)
        if version is None:
            continue
        if version.text.casefold().startswith("grok ") and version.normalized[0] >= 2:
            return binary
        if binary == "agent" and version.normalized[0] >= 2020:
            # Prefer legacy Cursor when it owns the primary agent command.
            break
    return None


@lru_cache(maxsize=8)
def _model_ids(binary: str, refresh_window: int) -> tuple[str, ...]:
    # The cache window keeps the picker responsive and refreshes account model access.
    proc = subprocess.run([binary, "models"], capture_output=True, text=True, timeout=5, check=True)
    _, separator, catalog = proc.stdout.partition("Available models:")
    if not separator:
        return ()
    models = []
    for line in catalog.splitlines():
        fields = line.split()
        if len(fields) >= 2 and fields[0] in {"*", "-"}:
            models.append(fields[1])
    return tuple(models)


class GrokBuildAdapter(CursorAdapter, register=False):
    """Reuse Cursor's compatible result envelopes with Grok Build's own CLI contract."""

    OWNED_WORKSPACE_LAYOUT: ClassVar[OwnedWorkspaceLayout | None] = OwnedWorkspaceLayout(
        instructions="AGENTS.md", skills=".grok/skills", verified_version=_VERIFIED_VERSION
    )
    HEADLESS_READ_ONLY_RESTRICTIONS: ClassVar[
        Mapping[RestrictionChannel, tuple[RestrictionState, str]]
    ] = {
        **CursorAdapter.HEADLESS_READ_ONLY_RESTRICTIONS,
        RestrictionChannel.FILE_EDITS: (RestrictionState.ENFORCED, "--tools read_file,grep,glob"),
        RestrictionChannel.SHELL_COMMANDS: (RestrictionState.ENFORCED, "--tools excludes shell"),
        RestrictionChannel.SHELL_WRITES: (RestrictionState.ENFORCED, "--tools excludes shell"),
        RestrictionChannel.WEB: (RestrictionState.ENFORCED, "--disable-web-search"),
        RestrictionChannel.MCP_TOOLS: (RestrictionState.ENFORCED, "--deny mcp__*"),
    }

    def __init__(self, binary: str) -> None:
        self.binary = binary

    def capabilities(self) -> AIToolCapabilities:
        original = super().capabilities()
        brokered = original.headless.brokered
        assert brokered is not None
        return original.model_copy(
            update={
                "binary": self.binary,
                "display_name": "Grok Build",
                "update_command": (self.binary, "update"),
                "headless_flag": "--single",
                "supports_resume": True,
                # Cursor hook entries for these events are not supported by the unified CLI.
                "supports_stop_hook": False,
                "supports_user_prompt_submit_hook": False,
                "supports_session_start_hook": False,
                "headless": original.headless.model_copy(
                    update={
                        "verified_version": _VERIFIED_VERSION,
                        "version_requirement": (
                            "Grok Build unified CLI with Cursor-compatible stream-json."
                        ),
                        "remediation": "Update the unified Grok Build CLI.",
                        "brokered": brokered.model_copy(
                            update={
                                "verified_version": _VERIFIED_VERSION,
                                "version_requirement": "Grok Build unified CLI with ACP.",
                                "supported_interaction_kinds": (PlanInteractionKind.PERMISSION,),
                                "limitation": (
                                    "ACP uses native model IDs. Explicit reasoning effort "
                                    "and interactive questions are unavailable."
                                ),
                            }
                        ),
                    }
                ),
                "plan_mode": original.plan_mode.model_copy(
                    update={
                        "verified_version": _VERIFIED_VERSION,
                        "activation_detail": "Passes --permission-mode plan before the first turn.",
                        "version_requirement": "Grok Build unified CLI with native plan mode.",
                        "supported_launch_approval_modes": (),
                        "additional_transports": (),
                        "artifact_location_detail": "Grok Build keeps the plan in its session.",
                        "command_policy_detail": (
                            "Grok Build has no verified Crossby command policy."
                        ),
                    }
                ),
            }
        )

    def get_models(self) -> list[AIModel]:
        try:
            binary = shutil.which(self.binary) or self.binary
            model_ids = _model_ids(binary, int(time.monotonic() // _MODEL_CACHE_SECONDS))
        except (OSError, subprocess.SubprocessError, UnicodeError):
            return []
        return [
            AIModel(
                id=model, tier=classify_tier_universal(model), is_alias=not has_date_suffix(model)
            )
            for model in model_ids
        ]

    def initial_message_args(self, prompt: str) -> list[str]:
        # A first word like "help" or "update" is also a CLI subcommand.
        return ["--", prompt]

    def _finalize_launch_command(self, cmd: list[str]) -> list[str]:
        # Crossby normally places the initial prompt before flags. Grok's
        # end-of-options marker must travel with it to the end of argv.
        if cmd[1:2] == ["--"]:
            return [cmd[0], *cmd[3:], *cmd[1:3]]
        return cmd

    def plan_mode_args(self) -> list[str]:
        return ["--permission-mode", "plan"]

    def yolo_args(self) -> list[str]:
        return ["--always-approve"]

    def auto_args(self) -> list[str]:
        return ["--permission-mode", "auto"]

    def accept_edits_args(self) -> list[str]:
        return ["--permission-mode", "acceptEdits"]

    def resolve_effort_model(
        self, model: str | None, effort: EffortLevel | None, *, warn_on_fallback: bool = True
    ) -> str | None:
        if not model:
            if effort is not None and warn_on_fallback:
                warnings.warn(
                    "Grok Build uses the default model effort. Supply a model ID to set effort.",
                    UserWarning,
                    stacklevel=2,
                )
            return model
        # The unified harness can ignore the standalone --reasoning-effort flag.
        # The parameterized model selector validates the value against the actual model.
        base, bracket, settings = model.partition("[")
        options: dict[str, str] = {}
        if bracket:
            if not settings.endswith("]") or "[" in settings or "]" in settings[:-1]:
                raise ValueError("Grok Build model has malformed bracket settings.")
            for setting in settings[:-1].split(","):
                key, equals, value = setting.partition("=")
                if not equals or not key.strip() or not value.strip():
                    raise ValueError("Grok Build model has malformed bracket settings.")
                options[key.strip()] = value.strip()
        legacy_effort = options.pop("effort", None)
        if effort is not None:
            options["reasoning_effort"] = effort.value
        elif legacy_effort is not None:
            supplied = options.setdefault("reasoning_effort", legacy_effort)
            if supplied != legacy_effort:
                raise ValueError("Grok Build model has conflicting reasoning effort settings.")
        else:
            return model
        return f"{base}[{','.join(f'{key}={value}' for key, value in options.items())}]"

    def headless_prompt_stdin_args(self) -> list[str]:
        return ["--single", "-"]

    def build_resume_command(
        self,
        session_id: str,
        *,
        working_dir: Path | None = None,
        network_access: bool = False,
        sandbox: bool = True,
    ) -> list[str]:
        return [
            self.binary,
            "--sandbox",
            "enabled" if sandbox else "disabled",
            f"--resume={session_id}",
        ]

    def _validate_headless_requirements(self, request: HeadlessSessionRequest) -> None:
        capability = self.capabilities().headless
        if request.interaction_mode is HeadlessInteractionMode.BROKERED:
            if request.resume_id is not None and request.model is not None:
                raise HeadlessUnsupportedError(
                    "Grok Build ACP cannot verify a model override when resuming.",
                    tool_id=self.TOOL_ID,
                    capability=capability,
                )
            if request.effort is not None or "[" in (request.model or ""):
                raise HeadlessUnsupportedError(
                    "Grok Build ACP requires a plain model ID and uses its default effort.",
                    tool_id=self.TOOL_ID,
                    capability=capability,
                )
        else:
            if request.effort is not None and not request.model:
                raise HeadlessRequestError(
                    "Grok Build requires a model ID when reasoning effort is specified.",
                    tool_id=self.TOOL_ID,
                    capability=capability,
                )
            try:
                self.resolve_effort_model(request.model, request.effort)
            except ValueError as exc:
                raise HeadlessRequestError(
                    str(exc), tool_id=self.TOOL_ID, capability=capability
                ) from exc

    def _headless_command(self, request: HeadlessSessionRequest) -> list[str]:
        command = [
            self.binary,
            "--no-auto-update",
            "--single",
            "-",
            "--output-format",
            "json" if request.native_output is HeadlessNativeOutput.JSON else "stream-json",
            "--sandbox",
            "enabled" if request.sandbox else "disabled",
            "--permission-mode",
            "dontAsk",
        ]
        if request.read_only:
            command.extend(
                (
                    "--tools",
                    "read_file,grep,glob",
                    "--disable-web-search",
                    "--no-subagents",
                    "--no-memory",
                    "--disallowed-tools",
                    "CallMcpTool,GetMcpTools,FetchMcpResource,ListMcpResources",
                    "--deny",
                    "mcp__*",
                )
            )
        if request.resume_id is not None:
            command.append(f"--resume={request.resume_id}")
        model = self.resolve_effort_model(request.model, request.effort)
        if model is not None:
            command.extend(("--model", model))
        return command

    def _acp_command(self, sandbox: bool) -> list[str]:
        # The compatibility entry point forwards the CLI sandbox selection to ACP.
        return [
            self.binary,
            "--no-auto-update",
            "--sandbox",
            "enabled" if sandbox else "disabled",
            "acp",
        ]

    def _headless_permission_warnings(self, request: HeadlessSessionRequest) -> tuple[str, ...]:
        if request.read_only:
            return ()
        return ("Grok Build denies tool calls that require interactive approval.",)

    def _acp_message_id(self, update: dict[str, Any]) -> str | None:
        # The unified CLI emits ordered text chunks without Cursor's messageId extension.
        return "assistant" if "messageId" not in update else super()._acp_message_id(update)

    def _acp_authentication_params(self, initialized: dict[str, Any]) -> dict[str, Any]:
        methods = initialized.get("authMethods")
        if not isinstance(methods, list) or not any(
            isinstance(method, dict) and method.get("id") == "cached_token" for method in methods
        ):
            raise ValueError("Grok Build requires a cached sign-in for managed ACP sessions.")
        return {"methodId": "cached_token", "_meta": {"headless": True}}

    def _brokered_model_settings(
        self, request: HeadlessSessionRequest
    ) -> tuple[str | None, EffortLevel | None, tuple[tuple[str, str], ...]]:
        return request.model, None, ()

    def _close_acp_session(
        self, rpc: ProtocolSessionController, session_id: str, request_id: int
    ) -> int | None:
        deadline = time.monotonic() + _ACP_CLOSE_TIMEOUT_SECONDS
        rpc.request(request_id, "session/close", {"sessionId": session_id})
        while True:
            frame = rpc.read(timeout_seconds=deadline - time.monotonic())
            if "method" in frame and "id" in frame:
                raise ValueError("Grok Build requested an interaction after the turn ended.")
            if frame.get("id") == request_id:
                if "result" not in frame or "error" in frame:
                    raise ValueError("Grok Build did not acknowledge session/close.")
                break
        exit_code = rpc.close_cleanly()
        # The session is closed even if the shared process owner has to stop the idle bridge.
        return None if rpc.process.forced_close else exit_code

    def _validate_collected_plan_requirements(self, request: PlanSessionRequest) -> None:
        if request.effort is not None or "[" in (request.model or ""):
            raise PlanSessionUnsupportedError(
                "Grok Build ACP requires a plain model ID and uses its default effort.",
                tool_id=self.TOOL_ID,
                capability=self.capabilities().plan_mode,
            )

    def _run_plan_session(
        self,
        request: PlanSessionRequest,
        version: str,
        interaction_handler: PlanInteractionHandler | None,
    ) -> PlanSessionResult:
        capability = self.capabilities().plan_mode
        deadline = time.monotonic() + request.timeout_seconds
        rpc: JsonRpcProcess | None = None
        session_id: str | None = None

        def transport_error(message: str) -> PlanTransportError:
            return PlanTransportError(
                message,
                tool_id=self.TOOL_ID,
                capability=capability,
                session_id=session_id,
                stderr=rpc.stderr if rpc is not None else None,
            )

        try:
            with JsonRpcProcess(
                self._acp_command(request.sandbox), cwd=request.working_dir, deadline=deadline
            ) as rpc:

                def reply(request_id: int) -> dict[str, Any]:
                    while True:
                        frame = rpc.read(timeout=max(0, deadline - time.monotonic()))
                        if "method" in frame and "id" in frame:
                            raise transport_error(
                                "Grok Build requested an interaction during plan setup."
                            )
                        if frame.get("id") == request_id:
                            result = frame.get("result")
                            if not isinstance(result, dict) or "error" in frame:
                                raise transport_error(
                                    f"Grok Build ACP rejected setup request {request_id}."
                                )
                            return result

                rpc.request(1, "initialize", _cursor_acp_initialize_params("plan-session-v1"))
                rpc.request(2, "authenticate", self._acp_authentication_params(reply(1)))
                reply(2)
                rpc.request(3, "session/new", _cursor_acp_session_params(request.working_dir))
                state = reply(3)
                native_id = state.get("sessionId")
                if not isinstance(native_id, str) or not native_id.strip():
                    raise transport_error("Grok Build omitted the new session ID.")
                session_id = native_id
                if request.model is not None:
                    rpc.request(
                        4,
                        "session/set_config_option",
                        {
                            "sessionId": session_id,
                            "configId": "model",
                            "value": request.model,
                        },
                    )
                    if (
                        _cursor_config_option(reply(4), option_id="model")["currentValue"]
                        != request.model
                    ):
                        raise transport_error("Grok Build did not select the requested model.")
                rpc.request(5, "session/set_mode", {"sessionId": session_id, "modeId": "plan"})
                reply(5)
                rpc.request(
                    6, "session/prompt", _cursor_acp_prompt_params(session_id, request.prompt)
                )

                artifact: tuple[str, str] | None = None
                while True:
                    frame = rpc.read(timeout=max(0, deadline - time.monotonic()))
                    method = frame.get("method")
                    if frame.get("id") == 6 and method is None:
                        result = frame.get("result")
                        expected_stop = "cancelled" if artifact is not None else "end_turn"
                        if (
                            not isinstance(result, dict)
                            or result.get("stopReason") != expected_stop
                        ):
                            raise transport_error(
                                "Grok Build ACP did not finish the planning turn."
                            )
                        break
                    if "id" not in frame:
                        continue
                    if method == _PLAN_REVIEW:
                        params = _cursor_bound_params(
                            frame,
                            session_id=session_id,
                            tool_id=self.TOOL_ID,
                            capability=capability,
                            require_session_id=True,
                        )
                        plan = params.get("planContent")
                        artifact_id = params.get("toolCallId")
                        if (
                            not isinstance(plan, str)
                            or not plan.strip()
                            or not isinstance(artifact_id, str)
                            or not artifact_id.strip()
                        ):
                            raise PlanArtifactMalformedError(
                                "Grok Build omitted the plan text or its tool call ID.",
                                tool_id=self.TOOL_ID,
                                capability=capability,
                                session_id=session_id,
                            )
                        if artifact is not None:
                            raise PlanArtifactAmbiguousError(
                                "Grok Build submitted multiple plans.",
                                tool_id=self.TOOL_ID,
                                capability=capability,
                                session_id=session_id,
                            )
                        artifact = artifact_id, plan
                        # End the turn at the review gate, which leaves implementation unapproved.
                        rpc.notify("session/cancel", {"sessionId": session_id})
                        rpc.respond(frame["id"], {"outcome": "cancelled"})
                    elif method == "session/request_permission":
                        _answer_cursor_permission(
                            rpc,
                            frame,
                            session_id=session_id,
                            handler=interaction_handler,
                            tool_id=self.TOOL_ID,
                            capability=capability,
                            deny_automatically=(
                                artifact is not None
                                or request.approval_policy is PlanApprovalPolicy.NEVER
                            ),
                        )
                    else:
                        raise transport_error(
                            f"Grok Build requested unsupported ACP method {method!r}."
                        )
                if artifact is None:
                    raise PlanArtifactMissingError(
                        "Grok Build completed the turn without submitting a native plan.",
                        tool_id=self.TOOL_ID,
                        capability=capability,
                        session_id=session_id,
                    )
                meta = result.get("_meta")
                bound_id = meta.get("sessionId") if isinstance(meta, dict) else None
                if bound_id is not None and bound_id != session_id:
                    raise transport_error(
                        "Grok Build returned completion metadata for a different session."
                    )
                usage = usage_from(
                    meta.get("usage")
                    if isinstance(meta, dict) and bound_id == session_id
                    else None,
                    total="totalTokens",
                    input_tokens="inputTokens",
                    output_tokens="outputTokens",
                    cached="cachedReadTokens",
                    session_id=session_id,
                )
                exit_code = rpc.close()
                # Grok can keep its stdio server alive after acknowledging the cancellation.
                # The shared process owner kills it if closing stdin doesn't stop it.
                if exit_code != 0 and not rpc.forced_close:
                    raise transport_error(f"Grok Build ACP exited with status {exit_code}.")
        except (OSError, ValueError, EOFError, TimeoutError) as exc:
            raise transport_error(f"Grok Build ACP plan session failed: {exc}") from exc

        return PlanSessionResult(
            tool=self.TOOL_ID,
            version=version,
            plan=artifact[1],
            session_id=session_id,
            native_mode="ACP session/set_mode plan",
            artifact_source=capability.artifact_source,
            binding=capability.binding,
            exit_code=exit_code,
            artifact_id=artifact[0],
            usage=usage,
        )

    def locate_sessions(self, project_path: Path) -> list[SessionRef]:
        native = grok_reader.locate_sessions(project_path)
        native_ids = {ref.session_id for ref in native}
        return [
            *native,
            *(
                ref
                for ref in super().locate_sessions(project_path)
                if ref.session_id not in native_ids
            ),
        ]

    def read_session(self, ref: SessionRef) -> ConversationTranscript:
        if ref.path.name == "session.sqlite":
            return grok_reader.read_session(
                ref, self._acp_command(sandbox=True), self._acp_authentication_params
            )
        return super().read_session(ref)
