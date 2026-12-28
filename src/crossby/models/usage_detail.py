"""Optional native counters. A breakdown explains a total and never augments it."""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

Count = Annotated[int, Field(strict=True, ge=0)]
Label = Annotated[str, Field(min_length=1, max_length=192, pattern=r"^[a-zA-Z0-9_.:/+@-]+$")]


ModelLabel = Annotated[
    str,
    Field(
        min_length=1,
        max_length=192,
        pattern=r"^[a-zA-Z0-9_.:/+@-]+(\[[a-zA-Z0-9_.:+@-]+=[a-zA-Z0-9_.:+@-]+(,[a-zA-Z0-9_.:+@-]+=[a-zA-Z0-9_.:+@-]+)*\])?$",
    ),
]


class ModelUsage(BaseModel):
    model_config = ConfigDict(frozen=True)
    model: ModelLabel
    provider: Label | None = None
    cost_basis: Label | None = None
    reported_cost_usd: float | None = Field(None, ge=0, allow_inf_nan=False)
    input_tokens: Count | None = None
    output_tokens: Count | None = None
    cached_tokens: Count | None = None
    cache_creation_tokens: Count | None = None
    reasoning_tokens: Count | None = None


class UsageDetails(BaseModel):
    model_config = ConfigDict(frozen=True)
    models: tuple[ModelUsage, ...] = ()
    installed_version: str | None = None
    requested_model: ModelLabel | None = None
    route_companies: tuple[Label, ...] = ()
    cache_creation_tokens: Count | None = None
    reasoning_tokens: Count | None = None
    cost_basis: Label | None = None
    provider: Label | None = None
