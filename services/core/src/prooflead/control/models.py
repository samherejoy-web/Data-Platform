"""The bodies of the suppression routes and of the market gates, and the table of the gates."""

import re
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any, Self

from phonenumbers import SUPPORTED_REGIONS
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import BigInteger, DateTime, FetchedValue
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from prooflead.control.keys import Key, Kind
from prooflead.db import Base
from prooflead.rates.models import PlanName, Reason

_CONTACT = re.compile(r"@|\d(?:[\s().-]*\d){8}")


def _no_contact(value: str) -> str:
    # Staff and the audit log can read a reason, so it must not name the person.
    if _CONTACT.search(value):
        raise ValueError("a reason has no email address and no phone number")
    return value


SafeReason = Annotated[Reason, AfterValidator(_no_contact)]


class Source(StrEnum):
    """Where a request comes from. The same value from two sources makes two entries."""

    opt_out = "opt_out"
    support = "support"
    legal = "legal"
    buyer = "buyer"
    state_list = "state_list"


class SuppressIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    keys: list[Key] = Field(min_length=1, max_length=1000)
    source: Source
    reason: SafeReason


class AccountKeys(BaseModel):
    model_config = ConfigDict(extra="forbid")

    keys: list[Key] = Field(min_length=1, max_length=10_000)


class Added(BaseModel):
    added: int
    # These values were in the list before, or two times in the request.
    already: int


class FileAdded(Added):
    refused: int
    # The first 100 lines without a correct value. The answer does not repeat the value.
    refused_lines: list[int]


class EntryOut(BaseModel):
    """Nobody can read the value. Use `find` to look for one."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    kind: Kind
    source: Source
    reason: str
    created_by: str
    created_at: datetime
    reversed: bool


class EntryPage(BaseModel):
    rows: list[EntryOut]
    next_before: int | None


class AccountEntryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    kind: Kind
    created_by: str
    created_at: datetime


class AccountEntryPage(BaseModel):
    rows: list[AccountEntryOut]
    next_before: int | None


class ReverseIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: SafeReason


class ReversalOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    entry_id: int
    reason: str
    status: str
    requested_by: str
    created_at: datetime
    # Null: a second person must approve a waiting reversal.
    apply_after: datetime | None
    decided_by: str | None
    decided_at: datetime | None


class ReversalPage(BaseModel):
    rows: list[ReversalOut]
    next_before: int | None


# The market gates


class GateVersion(Base):
    __tablename__ = "gate_versions"
    # Read the values that the database sets as part of the INSERT.
    __mapper_args__ = {"eager_defaults": True}  # noqa: RUF012 - SQLAlchemy reads it

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, server_default=FetchedValue())
    gates: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_by: Mapped[str]
    reason: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=FetchedValue()
    )


def _is_country(value: str) -> str:
    if value not in SUPPORTED_REGIONS:
        raise ValueError("this is not an ISO code of a country")
    return value


Country = Annotated[str, AfterValidator(_is_country)]


class FieldClass(StrEnum):
    """`all` is the emails and the phone numbers."""

    all = "all"
    email = "email"
    phone = "phone"


class Gate(BaseModel):
    """An open market. A country without a gate is closed for persons."""

    model_config = ConfigDict(extra="forbid")

    country: Country
    field_class: FieldClass = FieldClass.all
    # Null means each plan.
    plans: Annotated[list[PlanName], Field(min_length=1, max_length=50)] | None = None


class Gates(BaseModel):
    model_config = ConfigDict(extra="forbid")

    open: list[Gate] = Field(max_length=1000)
    # An account with a billing country in this list gets no records.
    refused_buyers: list[Country] = Field(default=[], max_length=300)

    @model_validator(mode="after")
    def _one_gate_for_each_class(self) -> Self:
        found = [(gate.country, gate.field_class) for gate in self.open]
        if len(found) != len(set(found)):
            raise ValueError("a country has two gates for the same class")
        return self


class FullGates(Gates):
    """All values are necessary, so that a change cannot empty a list by accident."""

    refused_buyers: list[Country] = Field(max_length=300)


class GatesIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    gates: FullGates
    # The version that the staff member saw.
    version: int = Field(ge=1, le=2**63 - 1)
    reason: SafeReason


class GateVersionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    gates: dict[str, Any]
    created_by: str
    reason: str
    created_at: datetime


class GateVersionPage(BaseModel):
    # The first row of the first page is the active version.
    rows: list[GateVersionOut]
    next_before: int | None


class Signals(BaseModel):
    """What a record says about its country. It has no contact value."""

    market: str
    country: str | None
    company_country: str | None
    phone_countries: list[str]


class SignalsOut(Signals):
    # The plans that can get this person now. A suppression is not in this answer.
    open_plans: list[str]
