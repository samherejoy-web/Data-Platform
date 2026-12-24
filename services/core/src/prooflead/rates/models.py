"""The rate_versions table, the rate card and the request and response bodies."""

from datetime import UTC, datetime
from typing import Annotated, Any

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import BigInteger, DateTime, FetchedValue
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from prooflead.db import Base


class RateVersion(Base):
    __tablename__ = "rate_versions"
    # Read the values that the database sets as part of the INSERT.
    __mapper_args__ = {"eager_defaults": True}  # noqa: RUF012 - SQLAlchemy reads it

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, server_default=FetchedValue())
    # Without a value, the database sets the time of the transaction.
    starts_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=FetchedValue()
    )
    card: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_by: Mapped[str]
    reason: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=FetchedValue()
    )


# Strict: a decimal, a text or a boolean is not an amount.
Amount = Annotated[int, Field(strict=True, ge=0, le=100_000)]
PerCredit = Annotated[int, Field(strict=True, ge=1, le=100_000)]
PlanName = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_-]{0,39}$")]


class PartialRateCard(BaseModel):
    """The values of one plan. A value that is missing or null comes from the card."""

    model_config = ConfigDict(extra="forbid")

    email_record: Amount | None = None
    mobile_phone: Amount | None = None
    other_phone: Amount | None = None
    companies_per_credit: PerCredit | None = None
    repeat_free_months: Amount | None = None
    bounce_days: Amount | None = None
    free_plan_credits: Amount | None = None
    approval_over_records: Amount | None = None
    daily_export_limit: Amount | None = None
    rollover_months: Amount | None = None
    pack_expiry_months: Amount | None = None
    grace_days: Amount | None = None


class RateCard(BaseModel):
    """All values are necessary, so that a change cannot reset a price by accident."""

    model_config = ConfigDict(extra="forbid")

    email_record: Amount
    mobile_phone: Amount
    other_phone: Amount
    companies_per_credit: PerCredit
    repeat_free_months: Amount
    bounce_days: Amount
    free_plan_credits: Amount
    approval_over_records: Amount
    daily_export_limit: Amount
    rollover_months: Amount
    pack_expiry_months: Amount
    grace_days: Amount
    plans: dict[PlanName, PartialRateCard]

    def stored(self) -> dict[str, Any]:
        """The JSON form. A plan keeps only the values that it sets."""
        return self.model_dump(exclude_none=True)


# The values of the first version. The migration holds the same values.
DEFAULT_CARD = RateCard(
    email_record=1,
    mobile_phone=5,
    other_phone=2,
    companies_per_credit=5,
    repeat_free_months=12,
    bounce_days=14,
    free_plan_credits=25,
    approval_over_records=25,
    daily_export_limit=10_000,
    rollover_months=1,
    pack_expiry_months=12,
    grace_days=3,
    plans={},
)

# PostgreSQL cannot store a zero character.
Reason = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=5, max_length=500, pattern=r"^[^\x00]*$"),
]
# The database cannot store a time after the year 9999 in UTC.
StartTime = Annotated[AwareDatetime, Field(lt=datetime(9999, 1, 1, tzinfo=UTC))]
Count = Annotated[int, Field(strict=True, ge=0, le=10**9)]


class VersionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    card: RateCard
    reason: Reason
    # Null means now.
    starts_at: StartTime | None = None


class VersionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    starts_at: datetime
    card: dict[str, Any]
    created_by: str
    reason: str
    created_at: datetime


class PreviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    card: RateCard
    plan: PlanName = "free"
    emails: Count
    mobiles: Count
    other_phones: Count
    companies: Count


class PreviewOut(BaseModel):
    active_credits: int
    new_credits: int
