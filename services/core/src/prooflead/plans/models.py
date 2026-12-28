"""The plan_versions table, the catalog of plans and packs, and the settings of an account."""

from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from sqlalchemy import BigInteger, DateTime, FetchedValue
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from prooflead.db import Base
from prooflead.rates.models import Count, Reason, StartTime

# The first plan of each version. An account without settings has it.
FREE = "free"


class PlanVersion(Base):
    __tablename__ = "plan_versions"
    # Read the values that the database sets as part of the INSERT.
    __mapper_args__ = {"eager_defaults": True}  # noqa: RUF012 - SQLAlchemy reads it

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, server_default=FetchedValue())
    # Without a value, the database sets the time of the transaction.
    starts_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=FetchedValue()
    )
    catalog: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_by: Mapped[str]
    reason: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=FetchedValue()
    )


# A field uses the same form for `min_plan`, and it has no hyphen.
PlanKey = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,39}$")]
Name = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=80, pattern=r"^[^\x00]*$"),
]


class Price(BaseModel):
    """An amount in the smallest unit: paisa and cents."""

    model_config = ConfigDict(extra="forbid")

    inr: Count
    usd: Count

    def is_paid(self) -> bool:
        return self.inr > 0 and self.usd > 0


class Plan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: PlanKey
    name: Name
    monthly_credits: Count
    # The price of one month, and of one year.
    month: Price
    year: Price
    # A plan stays in all later versions, because accounts and fields use its key.
    for_sale: Annotated[bool, Field(strict=True)] = True


class Pack(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: PlanKey
    name: Name
    credits: Annotated[Count, Field(ge=1)]
    price: Price


class Catalog(BaseModel):
    """The plans from the lowest to the highest, and the packs."""

    model_config = ConfigDict(extra="forbid")

    plans: list[Plan] = Field(min_length=1, max_length=20)
    packs: list[Pack] = Field(max_length=20)

    @model_validator(mode="after")
    def check(self) -> Self:
        for items in (self.plans, self.packs):
            if len({item.key for item in items}) < len(items):
                raise ValueError("two items have the same key")
        free, *paid = self.plans
        if free.key != FREE or any((free.month.inr, free.month.usd, free.year.inr, free.year.usd)):
            raise ValueError("the first plan must be the free plan")
        prices = [price for plan in paid for price in (plan.month, plan.year)]
        if not all(price.is_paid() for price in prices + [pack.price for pack in self.packs]):
            raise ValueError("a price is missing")
        return self


class PlanVersionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    catalog: Catalog
    reason: Reason
    # Null means now.
    starts_at: StartTime | None = None


class PlanVersionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    starts_at: datetime
    catalog: Catalog
    created_by: str
    reason: str
    created_at: datetime


class PlanVersionPage(BaseModel):
    rows: list[PlanVersionOut]
    next_before: int | None


class AccountStatus(StrEnum):
    pending = "pending"
    approved = "approved"
    suspended = "suspended"


class AccountPatch(BaseModel):
    """A value that is missing does not change. A null daily_export_limit removes the limit."""

    model_config = ConfigDict(extra="forbid")

    status: AccountStatus | None = None
    plan: PlanKey | None = None
    daily_export_limit: Count | None = None
    reason: Reason


class AccountOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    account_id: str
    status: AccountStatus
    approved_at: datetime | None
    plan: str
    # Null: the limit of the rate card applies.
    daily_export_limit: int | None
