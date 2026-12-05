"""Account quota snapshots, independent of session token accounting."""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field


class UsageStatus(StrEnum):
    """Whether the selected account yielded a usage snapshot."""

    AVAILABLE = "available"
    PARTIAL = "partial"
    NOT_INSTALLED = "not_installed"
    NOT_SIGNED_IN = "not_signed_in"
    UNSUPPORTED = "unsupported"
    UNAVAILABLE = "unavailable"
    TIMED_OUT = "timed_out"


class QuotaWindow(BaseModel):
    """One provider bucket and its quota window."""

    model_config = ConfigDict(frozen=True)

    name: str
    period: str | None = None
    window_minutes: int | None = Field(default=None, gt=0)
    used_percent: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    used: int | None = Field(default=None, ge=0)
    limit: int | None = Field(default=None, ge=0)
    unit: Literal["requests"] | None = None
    unlimited: bool = False
    resets_at: AwareDatetime | None = None
    reset_label: str | None = None


class AccountUsage(BaseModel):
    """A fresh or in-session reading from a named native source."""

    model_config = ConfigDict(frozen=True)

    source: str
    status: UsageStatus
    observed_at: AwareDatetime | None = None
    windows: tuple[QuotaWindow, ...] = ()
