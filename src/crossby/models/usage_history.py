"""Versioned, metadata-only records for usage across projects."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator

from crossby.models.ai import AIToolID, EffortLevel
from crossby.models.usage import QuotaCharge
from crossby.models.usage_detail import UsageDetails

_Count = Annotated[int, Field(ge=0)]
_Amount = Annotated[float, Field(ge=0, allow_inf_nan=False)]
_Label = Annotated[str, Field(min_length=1)]


class RunUsage(BaseModel):
    """Provider-reported usage, with explicit provenance and accounting scope."""

    model_config = ConfigDict(frozen=True)

    scope: Literal["invocation", "session"]
    source: _Label
    input_tokens: _Count | None = None
    output_tokens: _Count | None = None
    cached_tokens: _Count | None = None
    total_tokens: _Count | None = None
    premium_requests: _Count | None = None
    reported_cost_usd: _Amount | None = None
    tool_steps: _Count | None = None
    details: UsageDetails | None = Field(None, exclude_if=lambda v: v is None)


class UsageAttempt(BaseModel):
    """A completed attempt, including partial usage from failed invocations.

    The originating app assigns a globally unique attempt ID before launch.
    Other observers and importers reuse that ID. A retry gets a fresh ID, even
    when it resumes the same native session. Report paths refer to the project
    and working directory; prompts, transcripts, and raw output stay with the
    originating app.
    """

    model_config = ConfigDict(frozen=True)

    schema_version: Literal[1] = 1
    attempt_id: _Label
    app: _Label
    workflow: _Label
    project: Path
    working_dir: Path | None = None
    tool: AIToolID
    model: _Label | None = None
    effort: EffortLevel | None = None
    started_at: AwareDatetime
    finished_at: AwareDatetime
    outcome: Literal["succeeded", "failed", "cancelled", "timed_out", "invalid_output"]
    usage: RunUsage | None = None
    quota_charges: tuple[QuotaCharge, ...] = ()
    diff_lines: _Count | None = None
    file_count: _Count | None = None

    @field_validator("project", "working_dir")
    @classmethod
    def _absolute_paths(cls, value: Path | None) -> Path | None:
        if value is not None and not value.is_absolute():
            raise ValueError("Usage history paths must be absolute")
        return value

    @field_validator("started_at", "finished_at")
    @classmethod
    def _in_utc(cls, value: datetime) -> datetime:
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def _ordered_times(self) -> UsageAttempt:
        if self.finished_at < self.started_at:
            raise ValueError("An attempt cannot finish before it starts")
        windows = {(charge.pool_key, charge.window_id) for charge in self.quota_charges}
        if len(windows) != len(self.quota_charges):
            raise ValueError("Record only one charge per quota window and attempt")
        if any(
            not charge.observed_from <= self.started_at <= self.finished_at <= charge.observed_to
            for charge in self.quota_charges
        ):
            raise ValueError("Quota observations must bound the attempt")
        return self


class UsageHistoryReport(BaseModel):
    """Matching attempts and the number of invalid rows omitted from the result."""

    model_config = ConfigDict(frozen=True)

    schema_version: Literal[1] = 1
    attempts: tuple[UsageAttempt, ...] = ()
    skipped_records: _Count = 0
