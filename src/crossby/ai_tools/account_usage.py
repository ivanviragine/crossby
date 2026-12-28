"""Read account quotas via installed clients and normalize their native replies."""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from crossby.ai_tools.cursor_family import find_binary
from crossby.ai_tools.plan_process import (
    ContentLengthJsonRpcProcess,
    HeaderlessJsonRpcProcess,
    JsonRpcProcess,
    run_captured,
)
from crossby.models.ai import AIToolID
from crossby.models.usage import AccountUsage, QuotaSpend, QuotaWindow, UsageStatus

_TOOL_SOURCES = {
    AIToolID.CLAUDE: ("claude", "Claude Code", "claude /usage"),
    AIToolID.CODEX: ("codex", "Codex", "codex account/rateLimits/read"),
    AIToolID.COPILOT: ("copilot", "GitHub Copilot", "copilot account.getQuota"),
    AIToolID.ANTIGRAVITY_CLI: ("agy", "Antigravity CLI", "agy usage"),
    AIToolID.CURSOR: ("cursor-agent", "Cursor", "cursor-agent about"),
    AIToolID.GROK: ("grok", "Grok Build", "grok usage"),
}
USAGE_TOOLS = tuple(_TOOL_SOURCES)
AccountScope = tuple[AIToolID, Path | None]
_TIMEOUT_SECONDS = 15.0
_UNIX_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_CLAUDE_WINDOWS = {"five_hour": "5 hours", "seven_day": "7 days"}
_CLAUDE_USAGE_WINDOWS = (
    ("five_hour", "Current session", "5 hours"),
    ("seven_day", "Current week (all models)", "7 days"),
    ("seven_day_opus", "Current week (Opus)", "7 days"),
    ("seven_day_sonnet", "Current week (Sonnet)", "7 days"),
)
_ANTIGRAVITY_GROUP_MODELS = {
    "Gemini Models": (
        "Gemini 4 Neon",
        "Gemini 4 Carbon",
        "Gemini 4 Hydrogen",
        "Orchestrator (Neon)",
        "Orchestrator (Carbon)",
        "Orchestrator (Argon)",
    ),
    "Claude and GPT models": ("Claude Opus 5.5", "Claude Sonnet 5.5"),
}
_ANTIGRAVITY_WINDOW_MINUTES = {
    "weekly": 10080,
    "7 days": 10080,
    "5h": 300,
    "5 hours": 300,
}
_CLAUDE_USAGE_ROW = re.compile(
    r"^(Current session|Current week(?: \([^()\n]{1,60}\))?):[ \t]+"
    r"(\d{1,3}(?:\.\d{1,6})?)% used"
    r"(?:[ \t]*[·•][ \t]*resets[ \t]+([^\r\n]{1,120}))?[ \t]*$",
    re.IGNORECASE | re.MULTILINE,
)
_ANSI_ESCAPE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")


def usage_tool_name(tool: AIToolID) -> str:
    return _TOOL_SOURCES[tool][1]


def read_account_usage(tools: Sequence[AIToolID]) -> list[tuple[AIToolID, AccountUsage]]:
    """Read each selected account in parallel, preserving requested order."""
    return [
        (tool, usage) for (tool, _), usage in _read_scopes([(tool, None) for tool in tools], False)
    ]


def read_cursor_usage_file(path: Path) -> AccountUsage:
    """Read the Cursor billing response body saved by the account holder."""
    with path.open("rb") as file:
        payload = file.read(1024 * 1024 + 1)
    if len(payload) > 1024 * 1024:
        raise ValueError("The Cursor usage response is too large.")
    report = _object(json.loads(payload))
    period_start = _cursor_billing_time(report.get("billingCycleStart"))
    period_end = _cursor_billing_time(report.get("billingCycleEnd"))
    source = "Cursor billing (saved GetCurrentPeriodUsage response)"
    now = datetime.now(UTC)
    plan_usage = _object(report.get("planUsage"))
    if (
        not plan_usage
        or report.get("enabled") is False
        or period_start is None
        or period_end is None
        or not period_start <= now < period_end
    ):
        return AccountUsage(source=source, status=UsageStatus.UNAVAILABLE)

    elapsed = period_end - period_start
    if elapsed == timedelta(days=7):
        period = "weekly"
    elif timedelta(days=27) < elapsed < timedelta(days=32):
        period = "monthly"
    else:
        period = None

    used = _count(plan_usage.get("includedSpend"))
    limit = _count(plan_usage.get("limit"))
    percent = _number(plan_usage.get("totalPercentUsed"))
    if percent is None and used is not None and limit:
        percent = 100 * used / limit
    paid = _count(_object(report.get("spendLimitUsage")).get("individualUsed"))
    paid_usage = (
        (QuotaSpend(source="Cursor on-demand", used_cents=paid),) if paid is not None else ()
    )
    windows: tuple[QuotaWindow, ...] = ()
    if percent is not None or used is not None or limit is not None:
        windows = (
            QuotaWindow(
                name="Included",
                period=period,
                used_percent=percent,
                used=Decimal(used).scaleb(-2) if used is not None else None,
                limit=Decimal(limit).scaleb(-2) if limit is not None else None,
                unit="usd" if used is not None or limit is not None else None,
                resets_at=period_end,
            ),
        )
    return AccountUsage(
        source=source,
        status=UsageStatus.AVAILABLE if windows else UsageStatus.UNAVAILABLE,
        windows=windows,
        paid_usage=paid_usage,
    )


def _cursor_billing_time(raw: object) -> datetime | None:
    if isinstance(raw, str) and re.fullmatch(r"[0-9]{1,13}", raw):
        raw = int(raw)
    millis = _count(raw)
    return _reset_at(millis / 1000) if millis is not None else None


def read_capacity_usage(scopes: Sequence[AccountScope]) -> dict[AccountScope, AccountUsage]:
    """Probe native capacity scopes with identity when the tool reports it."""
    return dict(_read_scopes(scopes, True))


def _read_scopes(
    scopes: Sequence[AccountScope], identify_account: bool
) -> list[tuple[AccountScope, AccountUsage]]:
    if not scopes:
        return []
    with (
        TemporaryDirectory(prefix="crossby-usage-") as directory,
        ThreadPoolExecutor(max_workers=len(USAGE_TOOLS)) as executor,
    ):
        readings = executor.map(
            lambda scope: _read_tool_usage(scope[0], scope[1] or Path(directory), identify_account),
            scopes,
        )
        return list(zip(scopes, readings, strict=True))


def _read_tool_usage(tool: AIToolID, cwd: Path, identify_account: bool) -> AccountUsage:
    binary_name, _, source = _TOOL_SOURCES[tool]
    try:
        if tool in (AIToolID.CURSOR, AIToolID.GROK):
            binary = find_binary(tool)
        else:
            binary = shutil.which(binary_name)
        if binary is None:
            return AccountUsage(source=source, status=UsageStatus.NOT_INSTALLED)
        if tool is AIToolID.CLAUDE:
            return _claude_account_usage(binary, cwd, identify_account=identify_account)
        if tool is AIToolID.CURSOR:
            data = _object(json.loads(_command_output([binary, "about", "--format", "json"], cwd)))
            plan = _label(data.get("subscriptionTier"))
            return AccountUsage(
                source=source,
                status=UsageStatus.PARTIAL if plan else UsageStatus.UNAVAILABLE,
                observed_at=datetime.now(UTC) if plan else None,
                plan=plan,
            )
        verify_grok = identify_account and tool is AIToolID.GROK
        account = _grok_account_key(binary, cwd) if verify_grok else None
        windows, partial, paid_usage = _probe(tool, binary, cwd)
        observed_at = datetime.now(UTC)
        if account is not None:
            # Retry a transient failure after the quota read. The successful
            # before and after observations must identify the same account.
            confirmed = _grok_account_key(binary, cwd) or _grok_account_key(binary, cwd)
            if account != confirmed:
                account = None
    except _UsageError as exc:
        return AccountUsage(source=source, status=exc.status)
    except (TimeoutError, subprocess.TimeoutExpired):
        return AccountUsage(source=source, status=UsageStatus.TIMED_OUT)
    except (EOFError, OSError, subprocess.SubprocessError, ValueError, RecursionError):
        return AccountUsage(source=source, status=UsageStatus.UNAVAILABLE)
    if not windows:
        return AccountUsage(
            source=source,
            status=UsageStatus.UNAVAILABLE,
            observed_at=observed_at if paid_usage else None,
            paid_usage=paid_usage,
        )
    return AccountUsage(
        source=source,
        status=UsageStatus.PARTIAL if partial else UsageStatus.AVAILABLE,
        observed_at=observed_at,
        windows=windows,
        paid_usage=paid_usage,
        account_key=account,
    )


def _probe(
    tool: AIToolID, binary: str, cwd: Path
) -> tuple[tuple[QuotaWindow, ...], bool, tuple[QuotaSpend, ...]]:
    if tool is AIToolID.CODEX:
        with HeaderlessJsonRpcProcess(
            [binary, "app-server", "--stdio"], cwd=cwd, timeout=_TIMEOUT_SECONDS
        ) as rpc:
            _rpc_result(
                rpc,
                1,
                "initialize",
                {"clientInfo": {"name": "crossby", "title": "Crossby", "version": "usage"}},
            )
            rpc.notify("initialized")
            return _codex_windows(_rpc_result(rpc, 2, "account/rateLimits/read", {})), False, ()
    if tool is AIToolID.COPILOT:
        with ContentLengthJsonRpcProcess(
            [binary, "--headless", "--stdio"], cwd=cwd, timeout=_TIMEOUT_SECONDS
        ) as rpc:
            _rpc_result(rpc, 1, "ping", {"message": "Crossby usage"})
            return _copilot_windows(_rpc_result(rpc, 2, "account.getQuota", {})), False, ()
    data = _object(json.loads(_command_output([binary, "usage", "--json"], cwd)))
    if tool is AIToolID.ANTIGRAVITY_CLI:
        return _antigravity_windows(data), False, ()
    return _grok_windows(data), bool(data.get("partialFailure")), _grok_spend(data)


@dataclass(frozen=True, repr=False)
class _ClaudeLogin:
    email: str
    organization: str
    org_id: str
    subscription: str

    def matches(self, account: dict[str, Any], usage: dict[str, Any]) -> bool:
        return (
            account.get("apiProvider") == "firstParty"
            and not account.get("apiKeySource")
            and account.get("email") == self.email
            and account.get("organization") == self.organization
            and usage.get("subscription_type") == self.subscription
            and usage.get("rate_limits_available") is True
        )


def _claude_login(binary: str, cwd: Path, env: dict[str, str]) -> _ClaudeLogin | None:
    """Compare the native login with the account used by the restricted control process."""
    try:
        text = _command_output([binary, "auth", "status", "--json"], cwd, env=env)
        data = _object(json.loads(text))
    except (_UsageError, OSError, subprocess.SubprocessError, ValueError, RecursionError):
        return None
    if (
        data.get("loggedIn") is not True
        or data.get("authMethod") != "claude.ai"
        or data.get("apiProvider") != "firstParty"
        or data.get("apiKeySource")
    ):
        return None
    fields: list[str] = []
    for name in ("email", "orgName", "orgId", "subscriptionType"):
        value = data.get(name)
        if not isinstance(value, str) or not value.strip():
            return None
        fields.append(value)
    return _ClaudeLogin(*fields)


def _claude_account_usage(
    binary: str, cwd: Path, *, identify_account: bool = False
) -> AccountUsage:
    command = [
        binary,
        "--restricted",
        "--strict-mcp-config",
        "--tools",
        "",
        "--settings",
        '{"remoteControlAtStartup":false,"disableAllHooks":true}',
    ]
    env = {**os.environ, "DISABLE_AUTOUPDATER": "1", "NO_COLOR": "1"}
    login = _claude_login(binary, cwd, env) if identify_account else None
    windows, matched = _claude_control_windows(command, cwd, env, login)
    account_key = None
    if matched and login is not None and _claude_login(binary, cwd, env) == login:
        account_key = sha256(f"claude:{login.org_id}:{login.email}".encode()).hexdigest()
    source = "claude get_usage"
    if not windows:
        # Older CLI versions and accounts without structured readings still use /usage.
        text = _command_output([*command, "/usage"], cwd, env=env)
        windows = _claude_text_windows(text)
        if not windows:
            raise _UsageError(_failure_status(text))
        source = "claude /usage"
    return AccountUsage(
        source=source,
        status=UsageStatus.AVAILABLE,
        observed_at=datetime.now(UTC),
        windows=windows,
        account_key=account_key,
    )


def _claude_control_windows(
    command: list[str], cwd: Path, env: dict[str, str], login: _ClaudeLogin | None
) -> tuple[tuple[QuotaWindow, ...], bool]:
    # This experimental control exchange asks only for account data. It sends no turn.
    requests = (
        ("initialize", {"subtype": "initialize"}),
        ("usage", {"subtype": "get_usage", "skip_behaviors": True}),
    )
    input_text = "".join(
        json.dumps({"type": "control_request", "request_id": request_id, "request": request}) + "\n"
        for request_id, request in requests
    )
    try:
        result = run_captured(
            [
                *command,
                "--safe-mode",
                "--no-session-persistence",
                "--print",
                "--verbose",
                "--input-format",
                "stream-json",
                "--output-format",
                "stream-json",
            ],
            cwd=cwd,
            timeout=_TIMEOUT_SECONDS,
            input_text=input_text,
            env=env,
        )
    except (OSError, subprocess.SubprocessError):
        return (), False
    if result.returncode != 0:
        return (), False
    plan = None
    account: dict[str, Any] = {}
    usage: dict[str, Any] = {}
    for line in result.stdout.splitlines():
        try:
            frame = _object(json.loads(line))
        except (ValueError, RecursionError):
            continue
        response = _object(frame.get("response"))
        if frame.get("type") != "control_response" or response.get("subtype") != "success":
            continue
        data = _object(response.get("response"))
        if response.get("request_id") == "initialize":
            account = _object(data.get("account"))
            plan = _label(account.get("planTier")) or _label(account.get("subscriptionType"))
        elif response.get("request_id") == "usage":
            usage = data
    limits = _object(usage.get("rate_limits"))
    windows = _claude_structured_windows(limits, plan=plan)
    matched = login is not None and login.matches(account, usage) and _claude_limits_known(limits)
    return windows, matched


def _claude_limits_known(limits: dict[str, Any]) -> bool:
    """Unrecognized or locked limits must never silently disappear from a binding."""
    if limits.get("model_scoped") not in (None, []):
        return False
    summaries = limits.get("limits", [])
    if not isinstance(summaries, list):
        return False
    kinds = {
        "session": "five_hour",
        "weekly_all": "seven_day",
        "weekly_opus": "seven_day_opus",
        "weekly_sonnet": "seven_day_sonnet",
    }
    for item in summaries:
        summary = _object(item)
        if summary.get("scope") is not None or summary.get("locked_reason"):
            return False
        kind = summary.get("kind")
        if not isinstance(kind, str) or kind not in kinds or not limits.get(kinds[kind]):
            return False
    known = {key for key, _, _ in _CLAUDE_USAGE_WINDOWS}
    for key, value in limits.items():
        if value is None:
            continue
        if key in known:
            window = _object(value)
            if window.get("locked_reason") or _number(window.get("utilization")) is None:
                return False
        elif key.startswith(("five_hour", "seven_day")) and key != "seven_day_breakdown":
            return False
    return True


def _grok_account_key(binary: str, cwd: Path) -> str | None:
    try:
        data = _object(json.loads(_command_output([binary, "whoami", "--format", "json"], cwd)))
        raw_id = _object(data.get("userInfo")).get("userId")
        user_id = str(raw_id) if type(raw_id) is int and raw_id > 0 else _label(raw_id)
    except (_UsageError, OSError, TimeoutError, subprocess.SubprocessError, ValueError):
        return None
    if data.get("isAuthenticated") is not True or not user_id:
        return None
    return sha256(f"grok:{user_id}".encode()).hexdigest()


class _UsageError(Exception):
    def __init__(self, status: UsageStatus) -> None:
        self.status = status


def _failure_status(text: str) -> UsageStatus:
    if re.search(
        r"not (?:logged|signed) in|please (?:log|sign) in|login required|"
        r"not authenticated|authentication required|unauthorized",
        text,
        re.IGNORECASE,
    ):
        return UsageStatus.NOT_SIGNED_IN
    if re.search(
        r"\b(?:unknown|unrecognized|unsupported) (?:command|argument|option|flag|method)\b"
        r"|unexpected argument|method not found|no such command",
        text,
        re.IGNORECASE,
    ):
        return UsageStatus.UNSUPPORTED
    return UsageStatus.UNAVAILABLE


def _command_output(command: list[str], cwd: Path, *, env: dict[str, str] | None = None) -> str:
    # Default stdin is /dev/null, so account queries cannot stop at a login prompt.
    result = run_captured(command, cwd=cwd, timeout=_TIMEOUT_SECONDS, env=env)
    if result.returncode != 0:
        raise _UsageError(_failure_status(f"{result.stderr}\n{result.stdout}"))
    return result.stdout


def _rpc_result(
    rpc: JsonRpcProcess,
    request_id: int,
    method: str,
    params: dict[str, Any],
) -> dict[str, Any]:
    rpc.request(request_id, method, params)
    while True:
        response = rpc.read(timeout=_TIMEOUT_SECONDS)
        if "method" in response and "id" not in response:
            continue  # Background notifications do not belong to the quota reply.
        if "method" in response or type(response.get("id")) is not int:
            raise ValueError("Unexpected quota RPC envelope")
        if response["id"] != request_id:
            raise ValueError("Unexpected quota RPC reply ID")
        if "error" in response:
            error = _object(response["error"])
            if error.get("code") == -32601:
                raise _UsageError(UsageStatus.UNSUPPORTED)
            message = error.get("message")
            raise _UsageError(_failure_status(message if isinstance(message, str) else ""))
        result = response.get("result")
        if not isinstance(result, dict):
            raise ValueError("Invalid quota RPC result")
        return result


def _object(raw: object) -> dict[str, Any]:
    return raw if isinstance(raw, dict) else {}


def _array(raw: object) -> list[Any]:
    return raw if isinstance(raw, list) else []


def _label(raw: object) -> str | None:
    if isinstance(raw, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ._:+/()'-]{0,119}", raw):
        return raw
    return None


def _number(raw: object) -> float | None:
    if not isinstance(raw, (float, int)) or isinstance(raw, bool):
        return None
    try:
        value = float(raw)
    except OverflowError:
        return None
    return value if math.isfinite(value) and value >= 0 else None


def _count(raw: object) -> int | None:
    return raw if isinstance(raw, int) and not isinstance(raw, bool) and 0 <= raw < 2**63 else None


def _reset_at(raw: object) -> datetime | None:
    try:
        if isinstance(raw, str):
            value = datetime.fromisoformat(raw)
            # Copilot may return an ISO calendar date. Keep its precision
            # separately, rather than claiming it resets at midnight UTC.
            return value.astimezone(UTC) if value.tzinfo is not None else None
        number = _number(raw)
        if number is not None:
            return datetime.fromtimestamp(number, tz=UTC)
    except (ValueError, OSError, OverflowError):
        pass
    return None


def _claude_text_windows(text: str) -> tuple[QuotaWindow, ...]:
    windows = {}
    for match in _CLAUDE_USAGE_ROW.finditer(_ANSI_ESCAPE.sub("", text).replace("\r", "")):
        label, percent, reset = match.groups()
        period = "5 hours" if label.casefold() == "current session" else "7 days"
        windows[label] = QuotaWindow(
            name=label,
            period=period,
            used_percent=float(percent),
            reset_label=_label(reset),
            pool_id="claude-code",
            window_id=label.casefold(),
        )
    return tuple(windows.values())


def _next_utc_month_boundary(now: datetime | None = None) -> datetime:
    current = (now or datetime.now(UTC)).astimezone(UTC)
    year = current.year + (current.month == 12)
    month = 1 if current.month == 12 else current.month + 1
    return datetime(year, month, 1, tzinfo=UTC)


def _claude_structured_windows(
    limits: dict[str, Any], *, plan: str | None, now: datetime | None = None
) -> tuple[QuotaWindow, ...]:
    windows = []
    for key, label, period in _CLAUDE_USAGE_WINDOWS:
        entry = _object(limits.get(key))
        # get_usage returns percentages. Per-turn rate_limit_event uses fractions.
        percent = _number(entry.get("utilization"))
        limit = _decimal_amount(entry.get("limit_dollars"))
        used = _decimal_amount(entry.get("used_dollars")) if limit is not None else None
        if used is None and limit is not None:
            remaining = _decimal_amount(entry.get("remaining_dollars"))
            if remaining is not None and remaining <= limit:
                used = limit - remaining
        if percent is not None or limit is not None:
            windows.append(
                QuotaWindow(
                    name=label,
                    period=period,
                    used_percent=percent,
                    used=used,
                    limit=limit,
                    unit="usd" if limit is not None else None,
                    resets_at=_reset_at(entry.get("resets_at")),
                    pool_id="claude-code",
                    window_id=key,
                    plan=plan,
                )
            )
    spend = _object(limits.get("spend"))
    percent = _number(spend.get("percent"))
    if spend.get("enabled") is True and percent is not None:
        enterprise = plan is not None and plan.casefold() == "enterprise"
        resets_at = _reset_at(spend.get("resets_at"))
        windows.append(
            QuotaWindow(
                name="Spend",
                period="monthly" if enterprise else None,
                used_percent=percent,
                resets_at=resets_at or (_next_utc_month_boundary(now) if enterprise else None),
                pool_id="claude-code",
                window_id="spend",
                plan=plan,
            )
        )
    return tuple(windows)


def claude_rate_limit_usage(frame: dict[str, Any]) -> AccountUsage | None:
    """Read safe quota fields from a normal turn, without running a probe."""
    if frame.get("type") != "rate_limit_event":
        return None
    info = _object(frame.get("rate_limit_info"))
    if info.get("status") not in ("allowed", "allowed_warning", "rejected"):
        return None
    native = _object(info.get("unifiedWindows"))
    windows = []
    for key, period in _CLAUDE_WINDOWS.items():
        entry = _object(native.get(key))
        fraction = _number(entry.get("utilization"))
        if fraction is not None and fraction <= 1:
            windows.append(
                QuotaWindow(
                    name="Claude Code",
                    period=period,
                    used_percent=100 * fraction,
                    resets_at=_reset_at(entry.get("resetsAt")),
                    pool_id="claude-code",
                    window_id=key,
                )
            )
    if not windows:
        return None
    return AccountUsage(
        source="claude rate_limit_event",
        status=(
            UsageStatus.AVAILABLE if len(windows) == len(_CLAUDE_WINDOWS) else UsageStatus.PARTIAL
        ),
        observed_at=datetime.now(UTC),
        windows=tuple(windows),
    )


def _codex_windows(result: dict[str, Any]) -> tuple[QuotaWindow, ...]:
    default_bucket = _object(result.get("rateLimits"))
    buckets = _object(result.get("rateLimitsByLimitId"))
    windows = []
    default_plan = _label(default_bucket.get("planType"))
    for key, raw in (buckets or {"codex": default_bucket}).items():
        bucket = _object(raw)
        name = _label(bucket.get("limitName")) or _label(key) or "Codex"
        pool_id = _label(bucket.get("limitId")) or _label(key)
        plan = _label(bucket.get("planType")) or default_plan
        for period in ("primary", "secondary"):
            window = _object(bucket.get(period))
            used = _number(window.get("usedPercent"))
            if used is not None:
                windows.append(
                    QuotaWindow(
                        name=name,
                        period=period,
                        window_minutes=_count(window.get("windowDurationMins")) or None,
                        used_percent=used,
                        resets_at=_reset_at(window.get("resetsAt")),
                        pool_id=pool_id,
                        window_id=period,
                        plan=plan,
                    )
                )
        individual = _codex_individual_window(_object(bucket.get("individualLimit")), pool_id, plan)
        if individual is not None:
            windows.append(individual)
    if buckets and not any(window.window_id == "individualLimit" for window in windows):
        individual = _codex_individual_window(
            _object(default_bucket.get("individualLimit")),
            _label(default_bucket.get("limitId")) or "codex",
            default_plan,
        )
        if individual is not None:
            windows.append(individual)
    return tuple(windows)


def _codex_individual_window(
    entry: dict[str, Any], pool_id: str | None, plan: str | None
) -> QuotaWindow | None:
    raw_limit = entry.get("limit")
    unlimited = raw_limit == "unlimited"
    used = _decimal_amount(entry.get("used"))
    limit = _decimal_amount(raw_limit)
    remaining = _number(entry.get("remainingPercent"))
    percent = (
        100 - remaining if not unlimited and remaining is not None and remaining <= 100 else None
    )
    if not unlimited and limit is None and percent is None:
        return None
    unit = entry.get("unit", "credit")
    return QuotaWindow(
        name="Monthly credit limit" if unit == "credit" else "Monthly spend limit",
        used_percent=percent,
        used=used,
        limit=limit,
        unit="credits" if unit == "credit" else "usd" if unit == "usd" else None,
        unlimited=unlimited,
        resets_at=_reset_at(entry.get("resetsAt")),
        pool_id=pool_id,
        window_id="individualLimit",
        plan=plan,
    )


def _decimal_amount(raw: object) -> Decimal | None:
    if isinstance(raw, str) and re.fullmatch(r"[0-9]{1,40}(?:\.[0-9]{1,40})?", raw):
        return Decimal(raw)
    if _number(raw) is not None:
        return Decimal(str(raw))
    return None


def _copilot_windows(result: dict[str, Any]) -> tuple[QuotaWindow, ...]:
    windows = []
    for key, raw in _object(result.get("quotaSnapshots")).items():
        entry = _object(raw)
        name = _label(key)
        if not entry or name is None:
            continue
        entitlement = entry.get("entitlementRequests")
        remaining = _number(entry.get("remainingPercentage"))
        used = _count(entry.get("usedRequests"))
        limit = _count(entitlement)
        unlimited = entry.get("isUnlimitedEntitlement") is True or entitlement == -1
        # The account billing flag can also appear on the separate completion quota.
        credit_billed = key in ("chat", "premium_interactions") and (
            entry.get("tokenBasedBilling") is True
        )
        if credit_billed and not unlimited:
            if entry.get("hasQuota") is False and used == limit == 0:
                continue  # Copilot emits an empty bucket when the quota is absent.
            if remaining == 100 and used == 0 and (_number(entry.get("overage")) or 0) > 0:
                continue  # A placeholder quota can report a full balance alongside real overage.
            if limit and used is not None and remaining is not None and remaining <= 100:
                reported_used = limit * (1 - remaining / 100)
                # The percentage and the integer credit counters can be rounded independently.
                if abs(min(used, limit) - reported_used) > max(1, limit / 100):
                    used = limit = None
        if not unlimited and remaining is None and used is None and limit is None:
            continue
        reset = entry.get("resetDate")
        resets_at = _reset_at(reset)
        windows.append(
            QuotaWindow(
                name=name.replace("_", " "),
                used_percent=(
                    100 - remaining
                    if not unlimited and remaining is not None and remaining <= 100
                    else None
                ),
                used=used,
                limit=limit,
                unit="ai_credits" if credit_billed else "requests",
                unlimited=unlimited,
                resets_at=resets_at,
                reset_label=_label(reset) if resets_at is None else None,
                pool_id=name,
                window_id="entitlement",
            )
        )
    return tuple(windows)


def _antigravity_windows(result: dict[str, Any]) -> tuple[QuotaWindow, ...]:
    command = _object(result.get("command"))
    if command.get("name") != "usage":
        return ()
    groups = _array(_object(command.get("data")).get("groups"))
    windows = []
    for raw_group in groups:
        group = _object(raw_group)
        pool_id = _label(group.get("name"))
        models = _antigravity_models(group, pool_id)
        for raw_bucket in _array(group.get("buckets")):
            bucket = _object(raw_bucket)
            remaining = _number(bucket.get("remaining_fraction"))
            if remaining is not None and remaining <= 1:
                period = _label(bucket.get("window")) or _label(bucket.get("name"))
                minutes = _ANTIGRAVITY_WINDOW_MINUTES.get((period or "").casefold())
                reset_at = _reset_at(bucket.get("reset_time"))
                # Antigravity reports epoch zero before a reset is scheduled.
                windows.append(
                    QuotaWindow(
                        name=pool_id or "Antigravity",
                        period=period,
                        window_minutes=minutes,
                        used_percent=100 * (1 - remaining),
                        resets_at=None if reset_at == _UNIX_EPOCH else reset_at,
                        pool_id=pool_id,
                        window_id=_label(bucket.get("id")) or (str(minutes) if minutes else None),
                        models=models,
                    )
                )
    return tuple(windows)


def _antigravity_models(group: dict[str, Any], pool_id: str | None) -> tuple[str, ...]:
    description = group.get("description")
    prefix = "Models within this group: "
    if isinstance(description, str) and description.startswith(prefix):
        names = description.removeprefix(prefix).split(",")
        return tuple(label for item in names if (label := _label(item.strip())) is not None)
    if description is None:
        # Older quota replies name these pools without listing members. Only
        # reuse the exact model memberships verified in the native CLI.
        return _ANTIGRAVITY_GROUP_MODELS.get(pool_id or "", ())
    return ()


def _grok_windows(result: dict[str, Any]) -> tuple[QuotaWindow, ...]:
    used = _number(result.get("usedPercent"))
    if used is None:
        return ()
    period = _label(result.get("period"))
    plan = _label(result.get("plan"))
    status = result.get("status")
    included = period == "weekly" and (
        status == "ok" or (status is None and not result.get("partialFailure"))
    )
    return (
        QuotaWindow(
            name=plan or "Grok Build",
            period=period,
            used_percent=used,
            resets_at=_reset_at(result.get("resetsAt")),
            pool_id="included" if included else None,
            window_id=period,
            plan=plan,
        ),
    )


def _grok_spend(result: dict[str, Any]) -> tuple[QuotaSpend, ...]:
    paid = _object(result.get("payAsYouGo"))
    cents = _count(paid.get("usedCents"))
    if cents is None:
        return ()
    return (
        QuotaSpend(source="Grok Build overage", used_cents=cents, mode=_label(paid.get("mode"))),
    )
