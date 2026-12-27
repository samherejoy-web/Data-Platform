"""The request and response bodies of the suppression routes."""

import re
from datetime import datetime
from enum import StrEnum
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from prooflead.control.keys import Key, Kind
from prooflead.rates.models import Reason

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
