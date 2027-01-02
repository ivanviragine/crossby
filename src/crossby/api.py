"""crossby's public Python API.

Everything exported here is the supported contract for programs that use
crossby as a library; every other module is internal and may change in any
release. The exports of ``crossby.ai_tools``, ``crossby.prerequisites`` (setup checks)
and ``crossby.hooks`` (the hook runtime that a guard script imports) stay supported as well.

Before 1.0, patch releases keep this module compatible. A minor release may
change it only with a migration note in its release notes, so pin a minor
series (``crossby>=0.46,<0.47``). Serialized results carry their own
``schema_version``, versioned independently of the package.

Asking one agent one question::

    from pathlib import Path
    from crossby.api import AskRequest, CliBackend, ProjectWorkspace, RestrictionChannel, ask

    result = ask(
        AskRequest(
            backend=CliBackend(tool="claude"),
            prompt="What would make you reject this pricing page?",
            workspace=ProjectWorkspace(path=Path("personas/cto"), instructions=persona_text),
            require_blocked=frozenset({RestrictionChannel.FILE_EDITS, RestrictionChannel.HOOKS}),
        )
    )
    if result.succeeded:
        print(result.text)

Each ask is a fresh, unattended session running under the tool's verified
read-only profile; the agent answers from ``workspace.path`` and never changes
it. A persona folder (:func:`provision`) holds one tool's own instruction and
skill files instead of an instructions envelope::

    folder = provision(
        OwnedWorkspaceSpec(path=Path("personas/cto-claude"), tool="claude",
                           instructions=persona_text, skills=(Path("skills/voice"),))
    )
    result = ask(AskRequest(backend=CliBackend(tool="claude"), prompt=q, workspace=folder))
    cleanup(folder)
 Calls are independent and safe to run in parallel threads: each session
gets its own process, environment and cancellation.
"""

from __future__ import annotations

import threading

from crossby.ai_tools import AbstractAITool
from crossby.ai_tools.launch_usage import InteractiveUsage, record_codex_start
from crossby.data import icons_script
from crossby.models.ai import (
    AIToolID,
    EffortLevel,
    Restriction,
    RestrictionChannel,
    RestrictionState,
)
from crossby.models.ai import (
    HeadlessFailureReason as FailureReason,
)
from crossby.models.capacity import (
    CapacityEstimate,
    CapacityPreview,
    CapacityTarget,
    CapacityWindow,
)
from crossby.models.config import MCPServerConfig
from crossby.models.usage import QuotaCharge, QuotaSpend, QuotaWindow, UsageStatus
from crossby.models.usage_detail import ModelUsage, UsageDetails
from crossby.models.usage_history import RunUsage, UsageAttempt, UsageHistoryReport
from crossby.routes import COMPANIES, Route, RouteError, company_name, family_of, route
from crossby.services.ask import (
    ENVELOPE_VERSION,
    SCHEMA_VERSION,
    AskError,
    AskPreflightError,
    AskRequest,
    AskRequestError,
    AskResult,
    AskStatus,
    AskUnsupportedError,
    CliBackend,
    CliProvenance,
    JsonOutput,
    NestedAskError,
    Output,
    PreflightReport,
    ProjectHooksError,
    ProjectWorkspace,
    RequirementNotMetError,
    TextOutput,
    UsageReport,
    Workspace,
    WorkspaceChangedError,
    describe_session_status,
    failure_hint,
    has_search_tool,
    read_grants,
    render_envelope,
    run_ask,
    run_cancellable,
    run_preflight,
)
from crossby.services.capacity import measure_capacity_charges, preview_capacity
from crossby.services.reads import Inspection, inspection_servers, prepare_ask
from crossby.services.terminal import TerminalSession, open_terminal, terminal_url
from crossby.services.usage_history import (
    UsageHistoryError,
    query_usage_attempts,
    record_usage_attempt,
    resolve_usage_project,
)
from crossby.services.usage_insights import cost_coverage, usage_insights
from crossby.services.workspaces import (
    OwnedWorkspace,
    OwnedWorkspaceSpec,
    WorkspaceConflictError,
    WorkspaceDriftError,
    WorkspaceError,
    cleanup,
    provision,
)
from crossby.services.workspaces import verify as verify_workspace
from crossby.utils.agent_process import (
    AgentProcess,
    agent_ancestors,
    nearest_agent,
    parent_program,
    under_agent,
)
from crossby.utils.project_files import project_files, write_project_inventory
from crossby.utils.pty_support import pty_supported

__all__ = [
    "COMPANIES",
    "ENVELOPE_VERSION",
    "SCHEMA_VERSION",
    "AIToolID",
    "AgentProcess",
    "AskError",
    "AskPreflightError",
    "AskRequest",
    "AskRequestError",
    "AskResult",
    "AskStatus",
    "AskUnsupportedError",
    "CapacityEstimate",
    "CapacityPreview",
    "CapacityTarget",
    "CapacityWindow",
    "CliBackend",
    "CliProvenance",
    "EffortLevel",
    "FailureReason",
    "Inspection",
    "InteractiveUsage",
    "JsonOutput",
    "MCPServerConfig",
    "ModelUsage",
    "NestedAskError",
    "Output",
    "OwnedWorkspace",
    "OwnedWorkspaceSpec",
    "PreflightReport",
    "ProjectHooksError",
    "ProjectWorkspace",
    "QuotaCharge",
    "QuotaSpend",
    "QuotaWindow",
    "RequirementNotMetError",
    "Restriction",
    "RestrictionChannel",
    "RestrictionState",
    "Route",
    "RouteError",
    "RunUsage",
    "TerminalSession",
    "TextOutput",
    "UsageAttempt",
    "UsageDetails",
    "UsageHistoryError",
    "UsageHistoryReport",
    "UsageReport",
    "UsageStatus",
    "Workspace",
    "WorkspaceChangedError",
    "WorkspaceConflictError",
    "WorkspaceDriftError",
    "WorkspaceError",
    "agent_ancestors",
    "ask",
    "cleanup",
    "company_name",
    "cost_coverage",
    "describe_session_status",
    "failure_hint",
    "family_of",
    "has_search_tool",
    "icons_script",
    "inspection_servers",
    "measure_capacity_charges",
    "model_efforts",
    "nearest_agent",
    "open_terminal",
    "parent_program",
    "preflight",
    "prepare_ask",
    "preview_capacity",
    "project_files",
    "provision",
    "pty_supported",
    "query_usage_attempts",
    "read_grants",
    "record_codex_start",
    "record_usage_attempt",
    "render_envelope",
    "resolve_usage_project",
    "route",
    "run_cancellable",
    "terminal_url",
    "tool_display_name",
    "under_agent",
    "usage_insights",
    "verify_workspace",
    "write_project_inventory",
]


def model_efforts(tool: AIToolID, model: str) -> tuple[EffortLevel, ...]:
    """Static unattended effort candidates. No CLI, account or model availability check."""
    from pathlib import Path

    from crossby.ai_tools.headless import HeadlessRequestError
    from crossby.models.ai import HeadlessSessionRequest

    if not model.strip():
        return ()
    adapter = AbstractAITool.for_metadata(tool)
    caps = adapter.capabilities()
    if not caps.supports_effort or not caps.supports_managed_headless_session:
        return ()
    request = HeadlessSessionRequest(
        prompt="preflight", working_dir=Path(__file__).parent, model=model
    )
    accepted = []
    for effort in caps.supported_efforts:
        try:
            adapter._validate_headless_requirements(request.model_copy(update={"effort": effort}))
        except HeadlessRequestError:
            continue
        accepted.append(effort)
    return tuple(accepted)


def tool_display_name(tool: AIToolID) -> str:
    """The adapter's display name for a tool, even when its program is missing."""
    return AbstractAITool.get(tool).capabilities().display_name


def ask(request: AskRequest, *, cancel: threading.Event | None = None) -> AskResult:
    """Ask one agent one question in a fresh read-only session.

    Raises :class:`AskError` (a subclass of it) when the ask is refused before
    any agent starts: an invalid request, a tool or build that cannot run it,
    an unmet ``require_blocked`` channel, or a call from inside an agent that
    crossby started. Once the agent has started, the outcome is always an
    :class:`AskResult`, including timeouts, cancellation and failures, with
    whatever usage and native IDs the run produced.

    Setting ``cancel`` stops the session and tears down the tool's processes;
    the result's status is then ``CANCELLED``.
    """
    return run_ask(request, cancel=cancel)


def preflight(request: AskRequest, *, resumed: bool = False) -> PreflightReport:
    """Report what ``ask(request)`` would run with, without starting the agent.

    It probes the installed CLI build and resolves every channel's
    restriction state for the read-only profile that build would use, and
    lists the required channels that would make the ask be refused. Checks
    only a real run can make, such as authentication, are listed as deferred.

    With ``resumed=True``, the request is checked as a turn in an existing
    session. A build whose unattended resume was not verified raises
    :class:`AskUnsupportedError`.
    """
    return run_preflight(request, resumed=resumed)
