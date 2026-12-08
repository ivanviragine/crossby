"""Account quota snapshots, independent of session token accounting."""

from __future__ import annotations

from decimal import Decimal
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
    used: int | Decimal | None = Field(default=None, ge=0)
    limit: int | Decimal | None = Field(default=None, ge=0)
    unit: Literal["requests", "ai_credits", "credits", "usd"] | None = None
    unlimited: bool = False
    resets_at: AwareDatetime | None = None
    reset_label: str | None = None
    pool_id: str | None = None
    window_id: str | None = None
    models: tuple[str, ...] = ()
    plan: str | None = None


class QuotaSpend(BaseModel):
    """A paid usage reading outside included quota."""

    model_config = ConfigDict(frozen=True)

    source: str
    used_cents: int = Field(ge=0)
    mode: str | None = None


class QuotaCharge(BaseModel):
    """One attempt's measured consumption against a verified quota window."""

    model_config = ConfigDict(frozen=True)

    pool_key: str
    window_id: str
    unit: Literal["requests", "percentage_points"]
    quantity: float = Field(ge=0, allow_inf_nan=False)
    source: Literal["native_charge", "account_delta"]
    observed_from: AwareDatetime
    observed_to: AwareDatetime


class AccountUsage(BaseModel):
    """An account reading from a named source."""

    model_config = ConfigDict(frozen=True)

    source: str
    status: UsageStatus
    observed_at: AwareDatetime | None = None
    plan: str | None = None
    windows: tuple[QuotaWindow, ...] = ()
    paid_usage: tuple[QuotaSpend, ...] = ()
    # This value binds repeat observations. Keep it out of the ordinary usage payload.
    account_key: str | None = Field(default=None, exclude=True, repr=False)
