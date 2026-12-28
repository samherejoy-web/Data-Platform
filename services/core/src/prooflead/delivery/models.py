"""The request and response bodies of the price and the reveal."""

import uuid
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from prooflead.credits.models import Key
from prooflead.fields.models import Entity
from prooflead.rates.models import Count

REVEAL_LIMIT = 100


class Why(StrEnum):
    """What the price did with a field of a record."""

    charged = "charged"
    paid_before = "paid_before"
    empty = "empty"
    undeliverable = "undeliverable"
    # The next two are in a delivery only if the caller selects them.
    unknown = "unknown"
    catch_all = "catch_all"


GIVEN = frozenset({Why.charged, Why.paid_before})
FieldKey = Annotated[str, StringConstraints(max_length=100)]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entity: Entity
    ids: list[uuid.UUID] = Field(min_length=1, max_length=REVEAL_LIMIT)
    fields: list[FieldKey] = Field(min_length=1, max_length=100)
    # Also take an email with the status Unknown, or of a domain that accepts each address.
    allow_unknown: bool = False


class PriceIn(_Body):
    # The price of a reveal has the same rules as the reveal: only email and phone fields. An
    # export can have all fields, and a person without contact fields then has a price.
    purpose: Literal["reveal", "export"] = "reveal"
    # A price does not use the key. It is here so that both requests can have the same body.
    key: Key | None = None


class RevealIn(_Body):
    key: Key
    # The reveal is refused if its price is higher. Null: each price is good.
    max_credits: Count | None = None


class PriceRow(BaseModel):
    id: uuid.UUID
    # A record that became a part of a different record has the ID of that record in `id`.
    requested_ids: list[uuid.UUID]
    credits: int
    reasons: dict[str, Why]


class PriceOut(BaseModel):
    """A record that no customer can get is not in the rows."""

    rows: list[PriceRow]
    credits: int


class Contact(BaseModel):
    """A detail is null if there is no value, or if the account cannot use its field."""

    value: str
    # For an email.
    status: str | None = None
    catch_all: bool | None = None
    last_checked_date: str | None = None
    # For a phone number.
    extension: str | None = None
    line_type: str | None = None
    do_not_call: bool | None = None


class RevealRow(PriceRow):
    contacts: dict[str, Contact]


class RevealOut(BaseModel):
    rows: list[RevealRow]
    charged: int
    # The available credits after this reveal.
    balance: int
