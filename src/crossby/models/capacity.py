"""Typed inputs and evidence for non-inference quota previews."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

from crossby.models.ai import AIToolID, EffortLevel
from crossby.models.usage import QuotaSpend, QuotaWindow, UsageStatus


class CapacityTarget(BaseModel):
    """A concrete candidate for a fresh managed launch.

    Pass the actual native launch directory. Use `custom` for a command with
    authentication, provider, profile, environment, or model-routing overrides.
    A resumed session may use a binding that differs from the requested model.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    tool: AIToolID
    model: str = Field(min_length=1)
    effort: EffortLevel | None = None
    working_dir: Path
    launch: Literal["managed", "custom", "resume"] = "managed"
    workflow: str | None = None
    diff_lines: int | None = Field(default=None, ge=0)

    @field_validator("working_dir")
    @classmethod
    def _resolve_directory(cls, value: Path) -> Path:
        try:
            return value.resolve()
        except (OSError, RuntimeError) as exc:
            raise ValueError("The native launch directory could not be resolved") from exc


class CapacityEstimate(BaseModel):
    """A conservative estimate in the same unit as a specific quota window."""

    model_config = ConfigDict(frozen=True)

    quantity: float = Field(ge=0, allow_inf_nan=False)
    unit: Literal["requests", "percentage_points"]
    sample_count: int = Field(gt=0)
    source: Literal["native_charge", "account_delta", "mixed"]
    confidence: Literal["low", "medium"]


class CapacityWindow(BaseModel):
    model_config = ConfigDict(frozen=True)

    reading: QuotaWindow
    pool_key: str
    window_id: str
    account_verified: bool
    stable_pool: bool
    can_measure_account_delta: bool
    remaining_percent: float | None = None
    remaining_requests: int | None = None
    estimate: CapacityEstimate | None = None
    estimated_runs_left: int | None = Field(default=None, ge=0)
    fit: Literal["fits", "exceeds", "unknown"] = "unknown"


class CapacityPreview(BaseModel):
    """Bound quota windows and separate paid usage for one target."""

    model_config = ConfigDict(frozen=True)

    schema_version: Literal[1] = 1
    target: CapacityTarget
    status: Literal["available", "partial", "unknown", "stale"]
    reason: str | None = None
    source: str | None = None
    observed_at: AwareDatetime | None = None
    usage_status: UsageStatus | None = None
    history_status: Literal["not_requested", "available", "unavailable"] = "not_requested"
    history_skipped_records: int | None = Field(default=None, ge=0)
    windows: tuple[CapacityWindow, ...] = ()
    unbound_windows: tuple[QuotaWindow, ...] = ()
    limiting_window: CapacityWindow | None = None
    estimated_runs_left: int | None = Field(default=None, ge=0)
    paid_usage: tuple[QuotaSpend, ...] = ()
