"""The request and response bodies of the credit routes."""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints

from prooflead.rates.models import Count, Reason, StartTime


class Source(StrEnum):
    """Where the credits of a grant come from."""

    free = "free"
    plan = "plan"
    pack = "pack"
    staff = "staff"


class CreditsOut(BaseModel):
    total: int
    held: int
    available: int
    next_expiry: datetime | None
    # The limit of this user for a calendar month in UTC, and the credits used of it.
    limit: int | None
    used: int


class LedgerRow(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    kind: str
    source: str | None
    credits: int
    balance_after: int
    user_id: str | None
    # The end of the credits that this row adds.
    ends_at: datetime | None
    created_at: datetime


class LedgerPage(BaseModel):
    rows: list[LedgerRow]
    next_before: int | None


class LimitIn(BaseModel):
    """Null removes the limit."""

    model_config = ConfigDict(extra="forbid")

    credits: Count | None


class LimitOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: str
    credits: int | None


def _not_zero(value: int) -> int:
    if value == 0:
        raise ValueError("the change is zero")
    return value


Key = Annotated[str, StringConstraints(pattern=r"^[!-~]{1,200}$")]


class ChangeIn(BaseModel):
    """A credit change of staff. A negative number takes credits away."""

    model_config = ConfigDict(extra="forbid")

    credits: Annotated[int, Field(strict=True, ge=-(10**9), le=10**9), AfterValidator(_not_zero)]
    reason: Reason
    key: Key
    # Null: the credits have no end.
    ends_at: StartTime | None = None


class ChangeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    account_id: str
    credits: int
    ends_at: datetime | None
    reason: str
    status: str
    requested_by: str
    created_at: datetime
    # Null: a second person must approve a waiting change.
    apply_after: datetime | None
    decided_by: str | None
    decided_at: datetime | None

    def audit(self) -> dict[str, Any]:
        return self.model_dump(
            mode="json", include={"id", "credits", "ends_at", "status", "apply_after"}
        )


class ChangePage(BaseModel):
    rows: list[ChangeOut]
    next_before: int | None


class HoldOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    account_id: str
    user_id: str
    credits: int
    used: int
    created_at: datetime


class HoldPage(BaseModel):
    rows: list[HoldOut]
    next_after: uuid.UUID | None


class HoldRelease(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: Reason
