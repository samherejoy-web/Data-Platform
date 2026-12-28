"""The field_defs table and the request and response bodies."""

import re
import unicodedata
import uuid
from datetime import datetime
from enum import StrEnum
from typing import Annotated

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
)
from sqlalchemy import DateTime, FetchedValue, String
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from prooflead.db import Base, Version


class Entity(StrEnum):
    person = "person"
    company = "company"


class FieldType(StrEnum):
    text = "text"
    keyword = "keyword"
    keyword_list = "keyword_list"
    integer = "integer"
    decimal = "decimal"
    boolean = "boolean"
    date = "date"
    url = "url"
    email = "email"
    phone = "phone"


# A filter or a sort on these types would show contact values without payment.
CONTACT_TYPES = frozenset({FieldType.email, FieldType.phone})


def is_hidden(key: str, field_type: str) -> bool:
    """True if a customer sees only a mask. The search index never holds such a value."""
    return field_type in CONTACT_TYPES or key.endswith("_phone_extension")


class FieldStatus(StrEnum):
    active = "active"
    archived = "archived"
    purged = "purged"


class Storage(StrEnum):
    column = "column"
    attributes = "attributes"


class FieldDef(Base):
    __tablename__ = "field_defs"
    # Read the values that the database sets as part of the INSERT and UPDATE.
    __mapper_args__ = {"eager_defaults": True}  # noqa: RUF012 - SQLAlchemy reads it

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=FetchedValue())
    key: Mapped[str]
    label: Mapped[str]
    entity: Mapped[str]
    type: Mapped[str]
    group_name: Mapped[str]
    synonyms: Mapped[list[str]] = mapped_column(ARRAY(String))
    position: Mapped[int]
    status: Mapped[str] = mapped_column(server_default=FetchedValue())
    storage: Mapped[str]
    filterable: Mapped[bool]
    sortable: Mapped[bool]
    visible: Mapped[bool]
    exportable: Mapped[bool]
    personal_data: Mapped[bool]
    min_plan: Mapped[str | None]
    version: Mapped[int] = mapped_column(server_default=FetchedValue())
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


_ZERO_WIDTH = frozenset("\u180e\u200b\u2060\ufeff")
# The zero-width non-joiner and joiner. In some scripts they are part of the spelling.
_JOINERS = frozenset("\u200c\u200d")
_JOINER_SCRIPTS = (
    ("\u0600", "\u06ff"),  # Arabic, also for Urdu
    ("\u0750", "\u077f"),  # Arabic Supplement
    ("\u0870", "\u08ff"),  # Arabic Extended
    ("\u0900", "\u0dff"),  # Devanagari to Sinhala: all major Indian scripts
    ("\u1cd0", "\u1cff"),  # Vedic Extensions
    ("\ua8e0", "\ua8ff"),  # Devanagari Extended
    ("\uabc0", "\uabff"),  # Meetei Mayek
    ("\ufb50", "\ufdff"),  # Arabic Presentation Forms-A
    ("\ufe70", "\ufefc"),  # Arabic Presentation Forms-B
)


def _takes_joiner(char: str) -> bool:
    """A letter or a mark of a script that uses joiners."""
    return unicodedata.category(char)[0] in "LM" and any(
        first <= char <= last for first, last in _JOINER_SCRIPTS
    )


def clean_text(value: str) -> str:
    """Removes control characters, zero-width characters and lone surrogates.

    A joiner stays only directly after a letter or a mark that can take it.
    A line break or a tab becomes a space, so that words stay apart.
    """
    kept: list[str] = []
    for char in re.sub(r"[\t\n\v\f\r]+", " ", value):
        if char in _JOINERS:
            if kept and _takes_joiner(kept[-1]):
                kept.append(char)
        elif char not in _ZERO_WIDTH and unicodedata.category(char) not in ("Cc", "Cs"):
            kept.append(char)
    return "".join(kept).strip()


# The characters that Unicode marks as Default_Ignorable. Many of them are not in category Cf.
# Marks that a reader can see, for example of Indian scripts, are not in this list.
_IGNORABLE = re.compile(
    "[\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180b-\u180f\u200b-\u200f\u202a-\u202e"
    "\u2060-\u206f\u3164\ufe00-\ufe0f\ufeff\uffa0\ufff0-\ufff8"
    "\U0001bca0-\U0001bca3\U0001d173-\U0001d17a\U000e0000-\U000e0fff]"
)


def _no_invisible(value: str) -> str:
    # An invisible character can hide a word that is not allowed.
    if _IGNORABLE.search(value) or any(unicodedata.category(char) == "Cf" for char in value):
        raise ValueError("invisible characters are not allowed")
    return value


def _customer_text(value: str) -> str:
    # Product rule: customer text never says that contact data is checked as true.
    if re.search("verif(y|ied|ies|ication)", value, re.IGNORECASE):
        raise ValueError("this word is not allowed")
    return value


Key = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{1,47}$")]
Label = Annotated[
    str,
    AfterValidator(_no_invisible),
    AfterValidator(clean_text),
    AfterValidator(_customer_text),
    StringConstraints(min_length=1, max_length=80),
]
Synonym = Annotated[str, AfterValidator(clean_text), StringConstraints(min_length=1, max_length=80)]
Synonyms = Annotated[list[Synonym], Field(max_length=100)]
Plan = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,49}$")]
Reason = Annotated[str, AfterValidator(clean_text), StringConstraints(min_length=5, max_length=500)]


# The search index uses these names itself.
RESERVED_KEYS = frozenset(
    {
        "id",
        "known",
        "company_id",
        "company_tree",
        "anywhere",
        "hidden_for",
        "market_codes",
        "market_size",
    }
)


def _not_reserved(value: str) -> str:
    if value in RESERVED_KEYS:
        raise ValueError("this key is reserved")
    return value


class FieldCreate(BaseModel):
    """A new field from staff. Its values go in the attributes column."""

    model_config = ConfigDict(extra="forbid")

    key: Annotated[Key, AfterValidator(_not_reserved)]
    label: Label
    entity: Entity
    type: FieldType
    group_name: Label
    synonyms: Synonyms = []
    filterable: bool = False
    sortable: bool = False
    visible: bool = True
    exportable: bool = True
    personal_data: bool = False
    min_plan: Plan | None = None


class FieldUpdate(BaseModel):
    """A value that is missing or null does not change. A null min_plan removes the plan.

    The key, entity, type and storage are not here, so a request to change them fails.
    """

    model_config = ConfigDict(extra="forbid")

    label: Label | None = None
    group_name: Label | None = None
    synonyms: Synonyms | None = None
    filterable: bool | None = None
    sortable: bool | None = None
    visible: bool | None = None
    exportable: bool | None = None
    personal_data: bool | None = None
    min_plan: Plan | None = None


class FieldPatch(FieldUpdate):
    version: Version


class FieldRestore(BaseModel):
    version: Version


class FieldArchive(BaseModel):
    version: Version
    reason: Reason


class FieldOrder(BaseModel):
    entity: Entity
    ids: list[uuid.UUID] = Field(max_length=500)


class FieldOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    key: str
    label: str
    entity: Entity
    type: FieldType
    group_name: str
    synonyms: list[str]
    position: int
    status: FieldStatus
    storage: Storage
    filterable: bool
    sortable: bool
    visible: bool
    exportable: bool
    personal_data: bool
    min_plan: str | None
    version: int
    archived_at: datetime | None
