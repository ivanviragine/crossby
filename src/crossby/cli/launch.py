"""crossby launch — launch an AI tool with resolved config."""

from __future__ import annotations

import warnings
from contextlib import ExitStack
from pathlib import Path
from typing import TYPE_CHECKING, Annotated

import typer
from rich.markup import escape

from crossby.ui.console import console

if TYPE_CHECKING:
    from crossby.ai_tools.base import AbstractAITool
    from crossby.models.ai import AIToolCapabilities, AIToolID, EffortLevel
    from crossby.models.config import CrossbyConfig, SceneConfig
    from crossby.scenes.launch import SceneLaunchContext
    from crossby.services.scene_activation import SceneActivationOutcome


def launch(
    path: Path = typer.Argument(Path("."), help="Working directory or profile name."),
    tool: str | None = typer.Option(
        None, "--tool", "-t", help="AI tool to use (grok for Grok Build, cursor for legacy Cursor)."
    ),
    model: str | None = typer.Option(
        None, "--model", "-m", help="Model name or alias to pass to the tool."
    ),
    effort: str | None = typer.Option(None, "--effort", "-e", help="Effort level."),
    yolo: bool | None = typer.Option(None, "--yolo", help="Skip permission prompts."),
    plan: bool = typer.Option(
        False, "--plan", help="Start in the tool's native plan/approval mode."
    ),
    accept_edits: bool | None = typer.Option(
        None,
        "--accept-edits",
        help=(
            "Permission mode (not model selection): auto-approve file edits, "
            "still prompt for shell. Falls back to default prompting where "
            "unsupported (OpenCode, GUIs)."
        ),
    ),
    auto: bool | None = typer.Option(
        None,
        "--auto",
        help=(
            "Request classifier-mediated approvals where available "
            "(Claude, Grok Build, and legacy Cursor). With --plan, requires native support."
        ),
    ),
    command: str | None = typer.Option(
        None, "--command", "-c", help="Command name for config lookup."
    ),
    prompt: str | None = typer.Option(None, "--prompt", "-p", help="Initial prompt to send."),
    complexity: str | None = typer.Option(
        None, "--complexity", help="Task complexity for model selection."
    ),
    transcript: Path | None = typer.Option(
        None, "--transcript", help="Path to save session transcript."
    ),
    profile: str | None = typer.Option(
        None, "--profile", "-P", help="Named launch profile from .crossby.yml."
    ),
    scene: str | None = typer.Option(
        None,
        "--scene",
        "-S",
        help=(
            "Apply a scene from .crossby.yml for this session only — session-scoped "
            "and writes nothing tracked (falls back to persistent activation on "
            "tools without a launch lever)."
        ),
    ),
    isolate: Annotated[
        str | None, typer.Option("--isolate", help="Scene checkout isolation: worktree or none.")
    ] = None,
    keep_worktree: Annotated[
        bool,
        typer.Option("--keep-worktree", help="Retain the owned isolated checkout after launch."),
    ] = False,
    force: bool = typer.Option(
        False,
        "--force",
        help=(
            "With --scene: apply the scene even if its managed files drifted, "
            "as `scene use --force` does."
        ),
    ),
    resume: str | None = typer.Option(None, "--resume", help="Resume a previous session by ID."),
    trusted_dirs: list[str] | None = typer.Option(
        None, "--trusted-dir", help="Pre-authorize a directory (repeatable)."
    ),
    network: bool | None = typer.Option(
        None,
        "--network",
        help=(
            "Allow network access inside the Codex sandbox. Defaults to your Codex setting. "
            "Security-sensitive: lets sandboxed commands reach the network. "
            "Warned and ignored on tools without a sandbox network opt-in."
        ),
    ),
    plan_output_dir: Path | None = typer.Option(
        None,
        "--plan-output-dir",
        help=(
            "Require native plan artifacts to be writable in this directory. "
            "Requires --plan; non-routable artifact harnesses reject it."
        ),
    ),
) -> None:
    """Launch an AI tool with resolved configuration.

    Resolves tool, model, effort, and yolo from CLI flags, profiles,
    config file, and auto-detection. Works without any config file.

    Examples::

        crossby launch                     # auto-detect everything
        crossby launch --tool claude       # specific tool
        crossby launch --profile ccyolo    # use saved profile
    """
    from crossby.ai_tools.base import AbstractAITool
    from crossby.config.json_utils import PathContainmentError
    from crossby.config.loader import ConfigError, load_config
    from crossby.services.ai_resolution import (
        confirm_ai_selection,
        resolve_accept_edits,
        resolve_ai_tool,
        resolve_auto,
        resolve_effort,
        resolve_model,
        resolve_yolo,
    )
    from crossby.services.prompt_delivery import deliver_prompt_if_needed
    from crossby.utils.process import run_with_transcript

    # Apply profile overrides (--profile or positional profile name)
    profile_name = profile
    path_str = str(path)
    if (
        not profile_name
        and not path.exists()
        and path_str != "."
        and not path.is_absolute()
        and len(path.parts) == 1
    ):
        # Simple name without path structure — treat as profile name
        profile_name = path_str
        work_dir = Path(".").resolve()
    else:
        work_dir = path.resolve()

    if resume is not None and (plan or plan_output_dir is not None):
        console.error("--resume cannot be combined with --plan or --plan-output-dir.")
        raise typer.Exit(1)

    if force and scene is None:
        console.error("--force needs --scene.")
        raise typer.Exit(2)

    plan_output_was_absolute = plan_output_dir is not None and plan_output_dir.is_absolute()
    transcript_was_absolute = transcript is not None and transcript.is_absolute()
    if plan_output_dir is not None and not plan_output_dir.is_absolute():
        plan_output_dir = work_dir / plan_output_dir

    try:
        config = load_config(work_dir)
    except ConfigError as exc:
        console.error(str(exc))
        raise typer.Exit(1) from exc

    # Validate --scene early. Precedence is explicit CLI flags > scene > profile >
    # ai: defaults, and a scene may name a default `profile:`. An explicit
    # --profile (or a positional profile name) therefore wins over the scene's
    # profile: only fall back to it when no profile was named.
    scene_cfg = None
    if scene is not None:
        if resume is not None:
            console.error("--scene cannot be combined with --resume.")
            raise typer.Exit(1)
        try:
            scene_cfg = config.get_scene(scene)
        except ConfigError as exc:
            console.error(str(exc))
            raise typer.Exit(1) from exc
        if scene_cfg is None:
            console.error(f"Unknown scene: {scene!r}")
            available = sorted(config.scenes)
            console.hint(
                f"Available scenes: {', '.join(available)}"
                if available
                else "No scenes are defined in .crossby.yml."
            )
            raise typer.Exit(1)
        if profile_name is None and scene_cfg.profile:
            profile_name = scene_cfg.profile

    from crossby.scenes.worktree import WorktreeError, isolation_requested
    from crossby.utils.owned_launch import ProcessTreeCleanupError

    try:
        isolated = isolation_requested(scene_cfg, isolate, keep_worktree)
        if isolated and resume is not None:
            raise WorktreeError("Worktree isolation cannot be combined with --resume.")
    except WorktreeError as exc:
        console.error(str(exc))
        raise typer.Exit(1) from exc

    profile_allow_tools: list[str] = []
    if profile_name:
        prof = config.get_profile(profile_name)
        if prof is None:
            console.error(f"Unknown profile: {profile_name!r}")
            console.hint("Check .crossby.yml profiles section")
            raise typer.Exit(1)
        # Profile values serve as defaults — explicit CLI flags take precedence
        if not tool and prof.tool:
            tool = prof.tool
        if model is None and prof.model and (not prof.tool or prof.tool == tool):
            model = prof.model
        if effort is None and prof.effort:
            effort = prof.effort
        if yolo is None and prof.yolo is not None:
            yolo = prof.yolo
        if accept_edits is None and prof.accept_edits is not None:
            accept_edits = prof.accept_edits
        if auto is None and prof.auto is not None:
            auto = prof.auto
        profile_allow_tools = list(prof.allow_tools)

    # Resolve relative transcript path against work_dir so that mkdir and the
    # subprocess cwd=work_dir agree on where the file lands.
    if transcript is not None and not transcript.is_absolute():
        transcript = work_dir / transcript

    # Resolve AI selection
    command_name = command or "default"
    resolved_tool = resolve_ai_tool(tool, config, command_name)
    if not resolved_tool:
        console.error("No AI tool specified or detected.")
        console.hint("Install an AI tool or specify --tool")
        raise typer.Exit(1)

    # --resume path: short-circuit before model/effort/yolo resolution and
    # interactive confirmation — those flags are irrelevant when resuming.
    if resume is not None:
        resume = resume.strip()
        if not resume:
            console.error("--resume requires a non-empty session ID.")
            raise typer.Exit(1)
        try:
            adapter = AbstractAITool.get(resolved_tool)
        except (ValueError, KeyError) as e:
            console.error(str(e))
            raise typer.Exit(1) from e
        caps = adapter.capabilities()
        if not caps.supports_resume:
            console.error(f"{caps.display_name} does not support session resume.")
            raise typer.Exit(1)
        # Gate --network before the resume short-circuit so a non-Codex resume
        # warns and ignores it rather than silently dropping the request.
        resume_network = _resolve_network_access(network, caps)
        resume_cmd = adapter.build_resume_command(
            resume, working_dir=work_dir, network_access=resume_network
        )
        if resume_cmd is None:
            console.error(
                f"{caps.display_name}.build_resume_command returned None "
                "despite supports_resume=True."
            )
            raise typer.Exit(1)
        console.kv("AI tool", caps.display_name)
        console.kv("Session", resume)
        console.empty()
        if transcript:
            try:
                transcript.parent.mkdir(parents=True, exist_ok=True)
            except OSError as e:
                console.error(f"Cannot create transcript directory: {e}")
                raise typer.Exit(1) from e
        exit_code = run_with_transcript(resume_cmd, transcript, cwd=work_dir)
        if exit_code != 0:
            console.warn(f"AI tool exited with code {exit_code}")
        if transcript and transcript.exists():
            usage = adapter.parse_transcript(transcript)
            if usage.total_tokens is not None:
                console.kv("Tokens", f"{usage.total_tokens:,}")
            if usage.session_id:
                console.kv("Session ID", usage.session_id)
        raise typer.Exit(exit_code)

    def choices_for(
        selected: str, *, strict: bool = False
    ) -> tuple[str | None, EffortLevel | None]:
        resolved_model = resolve_model(
            model,
            config,
            command_name,
            tool=selected,
            complexity=complexity,
            strict=strict and model is not None,
        )
        resolved_effort = resolve_effort(
            effort,
            config,
            command_name,
            tool=selected,
            complexity=complexity,
            strict=strict and effort is not None,
        )
        return resolved_model, resolved_effort

    try:
        resolved_model, resolved_effort = choices_for(resolved_tool, strict=True)
        resolved_yolo = resolve_yolo(
            yolo,
            config,
            command_name,
            tool=resolved_tool,
            strict=yolo is not None,
        )
        resolved_accept_edits = resolve_accept_edits(accept_edits, config, command_name)
        resolved_auto = resolve_auto(auto, config, command_name)
    except ValueError as e:
        console.error(str(e))
        raise typer.Exit(1) from e

    # The three switches select one autonomy mode. A saved false is a choice too.
    autonomy_set = any(
        value is not None
        for value in (
            yolo,
            auto,
            accept_edits,
            config.get_yolo(command_name),
            config.get_auto(command_name),
            config.get_accept_edits(command_name),
        )
    )
    (
        resolved_tool,
        resolved_model,
        resolved_effort,
        resolved_accept_edits,
        resolved_auto,
        resolved_yolo,
    ) = confirm_ai_selection(
        resolved_tool,
        resolved_model,
        tool_explicit=bool(tool or config.get_ai_tool(command_name)),
        choices_for=choices_for if complexity else None,
        model_explicit=resolved_model is not None,
        resolved_effort=resolved_effort,
        effort_explicit=resolved_effort is not None,
        resolved_accept_edits=resolved_accept_edits,
        accept_edits_explicit=autonomy_set,
        resolved_auto=resolved_auto,
        auto_explicit=autonomy_set,
        resolved_yolo=resolved_yolo,
        yolo_explicit=autonomy_set,
    )

    if not resolved_tool:
        console.error("No AI tool selected.")
        raise typer.Exit(1)

    try:
        adapter = AbstractAITool.get(resolved_tool)
    except (ValueError, KeyError) as e:
        console.error(str(e))
        raise typer.Exit(1) from e
    caps = adapter.capabilities()

    from crossby.ai_tools.plan_mode import PlanModeLaunchError

    try:
        model_label = (
            _launched_model_label(adapter, resolved_model, resolved_effort)
            if resolved_model and caps.supports_model_flag
            else None
        )
        adapter.validate_plan_mode_request(
            plan_mode=plan,
            yolo=resolved_yolo,
            auto=resolved_auto,
            accept_edits=resolved_accept_edits,
            initial_message=prompt,
            plan_output_dir=plan_output_dir,
            working_dir=work_dir,
        )
    except (PlanModeLaunchError, ValueError) as exc:
        console.error(str(exc))
        raise typer.Exit(1) from exc

    normalized_trusted_dirs = list(trusted_dirs) if trusted_dirs else None
    if normalized_trusted_dirs and not caps.supports_trusted_dirs:
        console.error(f"{caps.display_name} does not support --trusted-dir.")
        raise typer.Exit(1)

    # Normalize --network against the tool's capability (warn + ignore on tools
    # with no sandbox network opt-in). Applied here so GUI adapters — which
    # override launch() and never reach the builder — still surface the warning.
    network_effective = _resolve_network_access(network, caps)

    # Normalize accept-edits/auto against the tool's capabilities and surface any
    # downgrade through crossby's own UI. resolve_accept_edits()/resolve_auto()
    # intentionally don't validate tool support — the downgrade lives in
    # build_launch_command(). But GUI adapters (VS Code, Antigravity IDE) override
    # launch() and never reach the builder, so an unsupported flag would be
    # dropped silently; normalizing here keeps the summary honest for every tool.
    if not plan and resolved_auto and not caps.supports_auto:
        if caps.supports_accept_edits:
            console.warn(f"{caps.display_name} does not support --auto; using accept-edits.")
            resolved_accept_edits = True
        else:
            console.warn(f"{caps.display_name} does not support --auto; using default prompting.")
        resolved_auto = False
    if not plan and resolved_accept_edits and not caps.supports_accept_edits:
        console.warn(
            f"{caps.display_name} does not support --accept-edits; using default prompting."
        )
        resolved_accept_edits = False

    request = None
    isolated_scene_root = None
    retained = None
    if isolated:
        from crossby.models.ai import AIToolID, AIToolType
        from crossby.scenes.launch import validate_scene_name
        from crossby.scenes.worktree import WorktreeRequest
        from crossby.services.scene_resolution import scene_root as compute_scene_root

        try:
            if caps.tool_type == AIToolType.GUI:
                raise WorktreeError("Worktree isolation requires a foreground CLI tool.")
            if transcript is not None:
                import os

                if os.name != "posix":
                    raise WorktreeError("Isolated transcript capture currently requires POSIX.")
            assert scene_cfg is not None and scene is not None
            validate_scene_name(scene)
            request = WorktreeRequest.prepare(
                work_dir, compute_scene_root(work_dir), scene_cfg, AIToolID(resolved_tool)
            )
            for output, absolute in (
                (transcript, transcript_was_absolute),
                (plan_output_dir, plan_output_was_absolute),
            ):
                if (
                    output is not None
                    and not absolute
                    and not output.resolve().is_relative_to(request.repository)
                ):
                    raise WorktreeError(
                        "Relative isolated output paths must stay inside the checkout."
                    )
        except (WorktreeError, OSError, ValueError) as exc:
            console.error(str(exc))
            raise typer.Exit(1) from exc

    try:
        with ExitStack() as lifecycle:
            if request is not None:
                from crossby.scenes.worktree import cancellation_cleanup

                lifecycle.enter_context(cancellation_cleanup())

                def remember_retained(path: Path) -> None:
                    nonlocal retained
                    retained = path

                owned = lifecycle.enter_context(
                    request.create(keep=keep_worktree, on_retained=remember_retained)
                )
                retained = owned.path
                original_dir = work_dir
                work_dir = owned.path / request.cwd_relative
                isolated_scene_root = owned.path / request.scene_relative
                if transcript is not None and not transcript_was_absolute:
                    transcript = work_dir / transcript.relative_to(original_dir)
                if plan_output_dir is not None and not plan_output_was_absolute:
                    plan_output_dir = work_dir / plan_output_dir.relative_to(original_dir)
                if transcript is not None and not transcript_was_absolute:
                    from crossby.config.json_utils import assert_within

                    assert_within(owned.path, transcript)
                console.kv("Isolated worktree", str(owned.path))
            # Planning and approval are independent native dimensions. Show both;
            # approval flags retain yolo > auto > accept-edits precedence.
            console.kv("AI tool", caps.display_name)
            if model_label is not None:
                console.kv("Model", model_label)
            if resolved_effort:
                if not resolved_model and resolved_tool in ("cursor", "antigravity-cli", "grok"):
                    console.warn(f"{resolved_tool} needs a model to apply effort.")
                    resolved_effort = None
                else:
                    console.kv("Effort", resolved_effort.value)
            if plan:
                console.kv("Plan mode", "on")
            autonomy_tiers = (
                ("YOLO mode", resolved_yolo),
                ("Auto mode", resolved_auto),
                ("Accept-edits mode", resolved_accept_edits),
            )
            effective_shown = False
            for label, requested in autonomy_tiers:
                if not requested:
                    continue
                console.kv(label, "on" if not effective_shown else "superseded")
                effective_shown = True
            console.empty()

            # Resolve a session-scoped scene into a per-launch context (or apply the
            # persistent fallback / warn for GUI tools) before dispatch.
            scene_ctx = None
            if scene is not None and scene_cfg is not None:
                from crossby.services.scene_resolution import scene_root as compute_scene_root

                scene_ctx = _prepare_scene_launch(
                    scene_name=scene,
                    scene_cfg=scene_cfg,
                    resolved_tool=resolved_tool,
                    adapter=adapter,
                    caps=caps,
                    scene_root=isolated_scene_root or compute_scene_root(work_dir),
                    config=config,
                    isolated=isolated,
                    force=force,
                )

            # Deliver prompt if tool doesn't support initial messages
            if prompt:
                deliver_prompt_if_needed(adapter, prompt)

            # Ensure transcript parent directory exists
            if transcript:
                try:
                    transcript.parent.mkdir(parents=True, exist_ok=True)
                except OSError as e:
                    console.error(f"Cannot create transcript directory: {e}")
                    raise typer.Exit(1) from e

            def _dispatch(scene_for_launch: SceneLaunchContext | None) -> int:
                from typing import Any

                ownership_kwargs: dict[str, Any] = {"owned_process": True} if isolated else {}
                return adapter.launch(
                    working_dir=work_dir,
                    model=resolved_model,
                    prompt=prompt if caps.supports_initial_message else None,
                    transcript_path=transcript,
                    trusted_dirs=normalized_trusted_dirs,
                    effort=resolved_effort,
                    allow_tools=profile_allow_tools,
                    yolo=resolved_yolo,
                    plan_mode=plan,
                    accept_edits=resolved_accept_edits,
                    auto=resolved_auto,
                    scene=scene_for_launch,
                    network_access=network_effective,
                    plan_output_dir=plan_output_dir,
                    **ownership_kwargs,
                )

            # Launch. A scene artefact write that would escape the project root raises
            # PathContainmentError from inside adapter.launch → scene_launch_args; abort
            # cleanly here rather than let it become a persistent-write fallback (the
            # adapters catch only their own errors, e.g. Codex's FileExistsError, so a
            # containment error already propagates untouched).
            from crossby.scenes.launch import SceneLaunchFallbackError, SceneLaunchInputError

            try:
                exit_code = _dispatch(scene_ctx)
            except (PathContainmentError, SceneLaunchInputError) as exc:
                console.error(f"Refusing to launch scene {scene!r}: {exc}")
                raise typer.Exit(1) from exc
            except SceneLaunchFallbackError as exc:
                # The adapter signals before spawning.  Preserve the hand-written
                # artefact, activate through the same recoverable lifecycle as every
                # other fallback, then launch exactly once without the unusable profile.
                if scene_ctx is None or scene_cfg is None or scene is None:
                    console.error(f"Could not prepare persistent scene fallback: {exc}")
                    raise typer.Exit(1) from exc
                console.warn(
                    f"{exc} The hand-written profile was preserved; falling back to "
                    f"persistent activation for scene {scene!r}."
                )
                from crossby.models.ai import AIToolID

                _activate_persistent_scene(
                    scene_name=scene,
                    scene_cfg=scene_cfg,
                    context=scene_ctx,
                    tool_id=AIToolID(resolved_tool),
                    installed=AbstractAITool.detect_installed(),
                    display_name=caps.display_name,
                    force=force,
                )
                exit_code = _dispatch(None)
            except PlanModeLaunchError as exc:
                console.error(str(exc))
                raise typer.Exit(1) from exc

            if exit_code != 0:
                console.warn(f"AI tool exited with code {exit_code}")

            # Parse transcript if captured
            if transcript and transcript.exists():
                usage = adapter.parse_transcript(transcript)
                if usage.total_tokens is not None:
                    console.kv("Tokens", f"{usage.total_tokens:,}")
                if usage.session_id:
                    console.kv("Session ID", usage.session_id)

            raise typer.Exit(exit_code)
    except (WorktreeError, ProcessTreeCleanupError, OSError, PathContainmentError) as exc:
        console.error(str(exc))
        raise typer.Exit(1) from exc
    except KeyboardInterrupt as exc:
        console.warn("Isolated launch cancelled." if isolated else "Launch cancelled.")
        raise typer.Exit(130) from exc
    finally:
        if retained is not None and retained.exists():
            console.kv("Retained worktree", str(retained))


def _resolve_network_access(requested: bool | None, caps: AIToolCapabilities) -> bool | None:
    """Return the effective ``--network`` value for *caps*.

    ``--network`` is CLI-only (no ``.crossby.yml`` field). On a tool without a
    sandbox network opt-in (``supports_network_access`` False — everything but
    Codex) the request is warned about and ignored on every path (launch,
    resume, GUI), so a non-Codex tool never receives a network flag it cannot
    honor.
    """
    if requested and not caps.supports_network_access:
        console.warn(f"{caps.display_name} does not support --network; ignoring.")
        return None
    return requested


def _prepare_scene_launch(
    *,
    scene_name: str,
    scene_cfg: SceneConfig,
    resolved_tool: str,
    adapter: AbstractAITool,
    caps: AIToolCapabilities,
    scene_root: Path,
    config: CrossbyConfig,
    isolated: bool = False,
    force: bool = False,
) -> SceneLaunchContext | None:
    """Resolve *scene_cfg* for one launch and pick how it applies to the tool.

    Everything scene-related — scan, resolve, the persistent-fallback apply,
    stale-artifact pruning, and the :class:`SceneLaunchContext` an adapter
    builds session-scoped launch args from — is rooted at *scene_root*
    (``scene_root(work_dir)``, the found config's parent), never the
    invocation directory. The context's ``project_root`` in particular is not
    just an artefact-write location: adapters also read it back (e.g.
    Claude's ``skills_dir = scene.project_root / SKILLS_DIR[...]``) to build
    the disable set, and that read must land on the same inventory
    ``resolve_scene`` used, or a launch from a subdirectory would silently
    stop narrowing anything. The caller keeps ``work_dir`` (the invocation
    directory) entirely separate — it drives only the subprocess cwd and the
    transcript path, never anything scene-related.

    Returns a :class:`SceneLaunchContext` when the tool can take the scene on the
    command line for the session. Returns ``None`` (after warning) when:

    - the tool is a GUI launcher (VS Code / Antigravity IDE), which overrides
      ``launch()`` and never reaches the launch flags — the scene can't apply, so
      the launch proceeds without it; or
    - the tool has no session-scoped lever (Antigravity CLI, OpenCode), or a
      runtime gate failed (Codex CLI too old) — crossby *attempts* **persistent**
      ``scene use`` activation for that tool and surfaces the results. What that
      writes is tool-dependent: it applies what the tool has a persistent
      mechanism for, reports genuinely-unsupported narrowings (e.g. OpenCode's
      MCP servers that stay enabled), and can be a complete no-op for a tool with
      no persistent mechanism — so the message states the attempt, not a
      guaranteed write.

    The resolver runs across every tool (``tool_id=None``) so its disable sets
    stay anchored on the real project inventory; the adapters and the persistent
    engine narrow to the launch's single tool themselves.
    """
    from crossby.ai_tools.base import AbstractAITool
    from crossby.models.ai import AIToolID, AIToolType
    from crossby.scenes.launch import (
        SceneLaunchContext,
        prune_stale_artifacts,
        validate_scene_name,
    )
    from crossby.services.scene_resolution import resolve_scene
    from crossby.sync.base import SyncConcern
    from crossby.sync.readers import build_sync_data, scan_project

    # A scene name is interpolated into artefact paths — reject an unsafe one
    # (separators, ``..``, reserved ``active``) before any path is built.
    try:
        validate_scene_name(scene_name)
    except ValueError as exc:
        console.error(str(exc))
        raise typer.Exit(1) from exc

    tool_id = AIToolID(resolved_tool)
    installed = AbstractAITool.detect_installed()
    scan = scan_project(scene_root, installed)
    sync_data = build_sync_data(scene_root)
    if (
        scene_cfg.mcp is not None
        and caps.tool_type != AIToolType.GUI
        and sync_data.source_errors.get(SyncConcern.MCP)
    ):
        console.error("Refusing to launch scene: invalid native MCP activation configuration.")
        console.hint("Fix the MCP source configuration; the AI tool was not started.")
        raise typer.Exit(1)
    resolved = resolve_scene(scene_cfg, scan, scene_root, tool_id=None)
    for warning in resolved.warnings:
        console.warn(warning)

    # Clean up artefacts left by scenes since renamed or deleted (best-effort).
    if not isolated:
        for pruned in prune_stale_artifacts(scene_root, set(config.scenes)):
            console.detail(f"pruned stale scene artefact: {pruned}")

    if caps.tool_type == AIToolType.GUI:
        console.warn(
            f"{caps.display_name} is a GUI tool; scene {scene_name!r} cannot be applied "
            "to it — launching without the scene."
        )
        return None

    if adapter.scene_launch_ready():
        if isolated:
            from dataclasses import replace

            persistent = (
                resolved.configured_concerns or frozenset()
            ) - adapter.scene_launch_concerns()
            if persistent:
                _activate_persistent_scene(
                    scene_name=scene_name,
                    scene_cfg=scene_cfg,
                    context=SceneLaunchContext(
                        name=scene_name,
                        resolved=replace(resolved, configured_concerns=frozenset(persistent)),
                        project_root=scene_root,
                        sync_data=sync_data,
                        isolated=True,
                    ),
                    tool_id=tool_id,
                    installed=installed,
                    display_name=caps.display_name,
                    force=force,
                )
        else:
            _warn_unsupported_scene_concerns(scene_cfg, adapter, caps, scene_name)
        return SceneLaunchContext(
            name=scene_name,
            resolved=resolved,
            project_root=scene_root,
            sync_data=sync_data,
            isolated=isolated,
        )

    reason = (
        "CLI is too old for a session-scoped scene"
        if caps.supports_scene_launch
        else "has no session-scoped scene lever"
    )
    # Result-dependent: state the *attempt*, then let the surfaced results say
    # what actually happened. For a tool whose narrowed concern has no lever
    # (OpenCode's MCP), persistent activation writes nothing, so a premature
    # "this writes tool config files" claim would be false.
    console.warn(
        f"{caps.display_name} {reason}; attempting persistent activation for scene "
        f"{scene_name!r} instead — results follow."
    )
    _activate_persistent_scene(
        scene_name=scene_name,
        scene_cfg=scene_cfg,
        context=SceneLaunchContext(
            name=scene_name,
            resolved=resolved,
            project_root=scene_root,
            sync_data=sync_data,
            isolated=isolated,
        ),
        tool_id=tool_id,
        installed=installed,
        display_name=caps.display_name,
        force=force,
    )
    # A concern the scene declares that this tool can scope neither at launch nor
    # persistently (its cell is UNSUPPORTED) produces no result at all, so it
    # would be silently ignored. Name it. ``mcp`` is excluded — it has its own
    # surfaced result above (and its universe drives whether there is anything to
    # scope). This restores the honesty the pre-de-scope ``scene_launch_ready``
    # path gave, e.g. for OpenCode's skills/agents/hooks/permissions.
    from crossby.models.config import SCENE_CONCERNS
    from crossby.scenes.mechanism import SceneMechanism, base_mechanism

    no_mechanism = [
        concern
        for concern in SCENE_CONCERNS
        if concern != "mcp"
        and getattr(scene_cfg, concern) is not None
        and base_mechanism(tool_id, concern) == SceneMechanism.UNSUPPORTED
    ]
    if no_mechanism:
        console.warn(
            f"{caps.display_name} cannot scope {', '.join(no_mechanism)} for scene "
            f"{scene_name!r} at launch or persistently; "
            f"{'those remain' if len(no_mechanism) > 1 else 'that remains'} unchanged."
        )
    return None


def _activate_persistent_scene(
    *,
    scene_name: str,
    scene_cfg: SceneConfig,
    context: SceneLaunchContext,
    tool_id: AIToolID,
    installed: list[AIToolID],
    display_name: str,
    force: bool = False,
) -> SceneActivationOutcome:
    """Run and render the shared persistent lifecycle for a launch fallback.

    ``force`` applies the scene despite drift in the outgoing scene's managed
    files, as ``crossby scene use --force`` does; an isolated launch always forces.
    """
    from crossby.services.scene_activation import SceneActivationError, activate_scene

    try:
        outcome = activate_scene(
            scene_name=scene_name,
            scene=scene_cfg,
            resolved=context.resolved,
            project_root=context.project_root,
            requested_tools=[tool_id],
            installed_candidates=installed,
            force=context.isolated or force,
            concerns=context.resolved.configured_concerns if context.isolated else None,
        )
    except SceneActivationError as exc:
        for warning in exc.warnings:
            console.warn(warning)
        for result in exc.results:
            if result.message:
                console.warn(result.message)
        console.error(f"Persistent scene activation refused: {exc.message}")
        for path in exc.drifted:
            console.detail(path)
        if exc.hint:
            console.hint(exc.hint)
        console.hint("The AI tool was not started.")
        raise typer.Exit(1) from exc

    for warning in outcome.warnings:
        console.warn(warning)
    # Surface only genuinely-unsupported outcomes (a narrowing the tool has no
    # lever for, e.g. deselected MCP servers that stay enabled) and error rows.
    # Benign skips (already linked / already applied) stay quiet. Keeping this
    # rendering in the shared helper ensures a Codex profile-collision fallback
    # cannot discard a partial activation's recovery guidance.
    for result in outcome.results:
        if (result.unsupported or result.action == "error") and result.message:
            console.warn(result.message)
    if outcome.has_errors and context.isolated:
        console.error("Isolated scene activation failed; the AI tool was not started.")
        raise typer.Exit(1)
    if outcome.has_errors:
        console.warn(
            "Scene activation is partial; launching anyway. Run 'crossby scene clear' "
            "to retry recovery afterward."
        )
    extra = [tool for tool in outcome.scope if tool != tool_id]
    if extra:
        console.info(
            f"Persistent activation also affects {', '.join(str(tool) for tool in extra)} "
            "(shared skills directory)."
        )
    changed = any(
        result.action in ("created", "updated")
        or (result.action == "error" and (result.added > 0 or result.revoked > 0))
        for result in outcome.results
    )
    if changed:
        console.warn(
            f"{display_name} is using persistent scene configuration recorded by crossby; "
            "run 'crossby scene clear' when the session ends."
        )
    else:
        console.warn(
            "Crossby recorded this persistent scene fallback even though no tool "
            "configuration changed; run 'crossby scene clear' when the session ends."
        )
    removed = [
        result
        for result in outcome.results
        if result.concern.value in ("hooks", "permissions") and result.revoked > 0
    ]
    if removed:
        console.warn(
            "This fallback removed hook(s)/permission(s); 'crossby scene clear' does not "
            "restore them. Re-run 'crossby sync' after clearing the scene."
        )
    return outcome


def _warn_unsupported_scene_concerns(
    scene_cfg: SceneConfig,
    adapter: AbstractAITool,
    caps: AIToolCapabilities,
    scene_name: str,
) -> None:
    """Warn when the scene declares a concern the tool can't scope at launch.

    A tool with *some* launch lever can still lack one for a specific concern
    (e.g. Cursor scopes MCP but not agents). Rather than silently apply nothing
    for such a concern, name it and point the user at persistent ``scene use``.
    """
    from crossby.models.config import SCENE_CONCERNS

    supported = adapter.scene_launch_concerns()
    unsupported = [
        concern
        for concern in SCENE_CONCERNS
        if getattr(scene_cfg, concern) is not None and concern not in supported
    ]
    if unsupported:
        console.warn(
            f"{caps.display_name} has no session-scoped lever for "
            f"{', '.join(unsupported)}; scene {scene_name!r} scopes "
            f"{'those' if len(unsupported) > 1 else 'that'} only via persistent "
            "'crossby scene use'."
        )


def _launched_model_label(adapter: AbstractAITool, model: str, effort: EffortLevel | None) -> str:
    """Render the model the tool will actually receive, escaped for Rich.

    Cursor and Antigravity CLI bake effort into the model ID, so the adapter's
    ``resolve_effort_model`` may swap in a sibling ID at launch
    (``claude-opus-5-5-medium`` at high effort -> ``claude-opus-5-5-high``, or a
    bare Gemini model -> its default ``-medium`` tier). Showing that ID, with the
    requested one alongside, keeps the summary truthful. Warnings are left to
    the launch itself so they are not printed twice.
    """
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        launched = adapter.resolve_effort_model(model, effort)
    if not isinstance(launched, str) or not launched or launched == model:
        return escape(model)
    source = f"{model} at {effort.value} effort" if effort else f"{model} at its default effort"
    return escape(f"{launched} (from {source})")
