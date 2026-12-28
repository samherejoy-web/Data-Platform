"""Reads the file of a list and counts its faults. Nothing here uses the database."""

import math
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import islice
from pathlib import Path
from typing import Any

from prooflead.control.gates import market_of
from prooflead.fields.models import FieldType, clean_text
from prooflead.imports.mapping import MapField, has_contact_value, profile, suggest
from prooflead.imports.normalise import clean_record, own_domain
from prooflead.imports.readers import BadFile, Limits, Table, open_tables
from prooflead.listaudit.models import (
    ColumnIn,
    ColumnOut,
    Emails,
    Estimate,
    Phones,
    Share,
    SmallCount,
)

MAX_ROWS = 5000
SAMPLE = 300
SMALLEST_SAMPLE = 50
SMALLEST_COUNT = 5
KINDS = (".csv", ".tsv", ".txt", ".xlsx")
_LIMITS = Limits(columns=100, cell_chars=5000, total_bytes=100 * 2**20)

EMAIL = "primary_email"
_PHONES = ("mobile_phone", "work_phone")
_FIELDS = {
    EMAIL: ("person", FieldType.email),
    "full_name": ("person", FieldType.keyword),
    "first_name": ("person", FieldType.keyword),
    "last_name": ("person", FieldType.keyword),
    "title": ("person", FieldType.keyword),
    "country": ("person", FieldType.keyword),
    "mobile_phone": ("person", FieldType.phone),
    "work_phone": ("person", FieldType.phone),
    "company_name": ("company", FieldType.keyword),
    "domain": ("company", FieldType.keyword),
    "website": ("company", FieldType.url),
    "company_country": ("company", FieldType.keyword),
}
FIELD_KEYS = frozenset(_FIELDS)
_TYPES = {key: (entity, str(kind)) for key, (entity, kind) in _FIELDS.items()}
_DAMAGED = re.compile(r"\+?[0-9](?:[.,][0-9]+)?E\+?[0-9]{1,3}", re.IGNORECASE)
# Full words, so that "Healthcare company" and "Business card" are not sensitive.
_SENSITIVE = re.compile(
    r"\b(?:passport|aadhaar|aadhar|ssn|social security|national id|pan (?:no|number|card)"
    r"|(?:credit|debit|payment) card|card (?:no|number)|cvv|cvc|iban|bank account"
    r"|account (?:no|number)|password|medical|diagnosis|disease|patient|health (?:condition|status"
    r"|record)|blood group|disability|religion|caste|ethnicity|race|sexual orientation"
    r"|political|biometric)\b"
)


def is_sensitive(header: str) -> bool:
    spaced = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", header)
    return bool(_SENSITIVE.search(" ".join(re.findall(r"[a-z0-9]+", spaced.lower()))))


# The file


def _table(path: Path, kind: str) -> Table:
    if kind not in KINDS:
        raise BadFile("unreadable")
    tables = [table for table in open_tables(path, f"list{kind}", _LIMITS) if table.headers]
    if not tables:
        raise BadFile("empty")
    if len(tables) > 1:
        raise BadFile("several_tables")
    return tables[0]


def read_columns(path: Path, kind: str, fields: Sequence[MapField]) -> list[ColumnOut]:
    """Checks the full file, and suggests a field for each column."""
    table = _table(path, kind)
    if has_contact_value(table.headers):
        raise BadFile("no_header")
    if any(map(is_sensitive, table.headers)):
        raise BadFile("sensitive")
    count = sum(1 for _ in islice(table.rows(), MAX_ROWS + 1))
    if not count:
        raise BadFile("empty")
    if count > MAX_ROWS:
        raise BadFile("too_many_rows")
    columns = profile(table)
    return [
        ColumnOut(
            position=column.position,
            header=column.header[:200],
            fill_rate=column.fill_rate,
            suggested=guess.key,
            choices=guess.choices,
        )
        for column, guess in zip(columns, suggest(columns, fields), strict=True)
    ]


# The rows


@dataclass
class Contact:
    """One row of an open market, for the slow checks."""

    # None: the row has no address that can work.
    email: str | None
    # The address has a fault that the simple checks found.
    fault: bool
    # The match keys of the company, as the import makes them.
    company: list[tuple[str, str]] = field(default_factory=list)
    role: tuple[str, str] | None = None

    @property
    def domain(self) -> str | None:
        return self.email.rpartition("@")[2] if self.email else None


@dataclass
class Counted:
    rows: int = 0
    unreadable_rows: int = 0
    emails: Emails = field(default_factory=Emails)
    phones: Phones = field(default_factory=Phones)
    # The market and the row. The caller decides which markets are open.
    contacts: list[tuple[str, Contact]] = field(default_factory=list)


def count_rows(path: Path, kind: str, columns: Iterable[ColumnIn], country: str | None) -> Counted:
    """The simple counts of all rows, and what the slow checks need."""
    places = [(one.position, one.key) for one in columns]
    found, seen = Counted(), set[str]()
    for row in _table(path, kind).rows():
        found.rows += 1
        if row.error:
            found.unreadable_rows += 1
            continue
        values = {key: value for place, key in places if (value := row.values[place])}
        found.contacts.append(_count(found, seen, values, country))
    return found


def _count(
    found: Counted, seen: set[str], values: dict[str, str], country: str | None
) -> tuple[str, Contact]:
    emails, phones = found.emails, found.phones
    for key in _PHONES:
        if key in values:
            phones.given += 1
            if _DAMAGED.fullmatch(clean_text(values[key]).strip()):
                # The other digits are lost, so do not read it as a number.
                phones.damaged += 1
                del values[key]
    if country and not ("country" in values or "company_country" in values):
        values |= {"country": country, "company_country": country}
    given = EMAIL in values
    clean = clean_record(values, _TYPES, keep=True)
    flags = set(clean.flags)
    phones.bad_form += sum(f"invalid:{key}" in flags for key in _PHONES)

    email = str(clean.person[EMAIL]).lower() if EMAIL in clean.person else None
    emails.given += given
    emails.missing += not given
    emails.bad_form += f"invalid:{EMAIL}" in flags
    emails.filler += f"junk:{EMAIL}" in flags
    role, free, disposable = (
        f"{flag}:{EMAIL}" in flags for flag in ("role_account", "free_domain", "disposable_domain")
    )
    emails.role += role
    emails.free += free
    emails.disposable += disposable
    if email is not None:
        emails.duplicates += email in seen
        seen.add(email)

    numbers = [str(clean.person[key]) for key in _PHONES if key in clean.person]
    market = market_of(clean.person, clean.company or None, numbers)
    contact = Contact(email, email is None or role or free or disposable)
    contact.company = [(key.kind, key.value) for key in clean.keys if key.entity == "company"]
    if email and not free and not disposable and (domain := own_domain(email.rpartition("@")[2])):
        contact.company.append(("domain", domain))
    department, seniority = (clean.person.get(key) for key in ("department", "seniority"))
    if department and seniority:
        contact.role = (str(department), str(seniority))
    return market, contact


# The numbers of the report


def share(part: int, sample: int, population: int) -> Share:
    """The Wilson interval for 95%, with the correction for a population that is not large.

    It also gives a range if the sample has none of the faults.
    """
    rate = part / sample
    if sample >= population:
        percent = round(100 * rate, 1)
        return Share(percent=percent, low=percent, high=percent)
    size = sample * (population - 1) / (population - sample)
    square = 1.96**2
    middle = (rate + square / (2 * size)) / (1 + square / size)
    half = (
        1.96
        * math.sqrt(rate * (1 - rate) / size + square / (4 * size * size))
        / (1 + square / size)
    )
    low, high = max(0.0, min(rate, middle - half)), min(1.0, max(rate, middle + half))
    return Share(percent=round(100 * rate, 1), low=round(100 * low, 1), high=round(100 * high, 1))


def estimate(counts: Mapping[str, int], sample: int, population: int) -> Estimate:
    names: Any = Estimate.model_fields
    return Estimate(**{one: share(counts.get(one, 0), sample, population) for one in names})


def small(count: int) -> SmallCount:
    hidden = 0 < count < SMALLEST_COUNT
    return SmallCount(count=None if hidden else count, under_five=hidden)
