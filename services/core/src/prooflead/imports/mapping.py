"""Maps source columns to fields. One column goes to one field.

Positions start at 0, as in `Row.values`. A message for people counts columns from 1.
"""

import hashlib
import json
import re
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import date
from functools import cached_property
from itertools import islice
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from prooflead.fields.header_names import ASK_FIRST, HEADER_NAMES, normal
from prooflead.fields.models import FieldType, clean_text
from prooflead.imports.readers import Row, Table


@dataclass(frozen=True)
class MapField:
    key: str
    label: str
    entity: str
    type: str
    synonyms: list[str]


@dataclass(frozen=True)
class ColumnProfile:
    """The shapes show the form of the values and never a letter or a digit of a value.

    The most common shape is first. The examples are real values: do not store or log them.
    """

    position: int
    header: str
    fill_rate: float
    distinct: int
    shapes: list[str]
    examples: list[str]


@dataclass(frozen=True)
class Suggestion:
    position: int
    key: str | None
    score: int
    choices: list[str]


Action = Literal["map", "ignore", "split_name", "join", "constant", "undecided"]
Transform = Literal["none", "date_dmy", "date_mdy", "country_default", "lookup"]
_Argument = Annotated[str, StringConstraints(max_length=1000)]


class MapItem(BaseModel):
    """What to do with one column. Only a constant has no position.

    The argument is the text of a constant, the default country, the text between joined values
    (a space if it is missing), or the table of a lookup.
    """

    model_config = ConfigDict(extra="forbid")

    position: int | None
    action: Action
    key: Annotated[str, StringConstraints(max_length=48)] | None = None
    transform: Transform = "none"
    argument: _Argument | Annotated[dict[_Argument, _Argument], Field(max_length=1000)] | None = (
        None
    )
    order: int = 0

    @cached_property
    def lookup(self) -> dict[str, str]:
        """Case is not important in a lookup."""
        if not isinstance(self.argument, dict):
            return {}
        return {_clean(old).casefold(): _clean(new) for old, new in self.argument.items()}


def _clean(value: str) -> str:
    # Most values are simple, and clean_text looks at each character.
    if value.isascii() and value.isprintable():
        return value.strip()
    return clean_text(value)


# Profile

_EXAMPLES = 5
_SHAPES = 3
_FORMS = [
    ("linkedin_person", r"(https?://)?([a-z0-9-]+\.)?linkedin\.com/(in|pub)/\S+"),
    ("linkedin_company", r"(https?://)?([a-z0-9-]+\.)?linkedin\.com/(company|school)/\S+"),
    ("email", r"[^@\s]+@[^@\s]+\.[^@\s.]+"),
    ("url", r"(https?://|www\.)\S+"),
    ("date", r"\d{4}-\d\d?-\d\d?([ T][\d:.]+)?|\d\d?[/.-]\d\d?[/.-]\d{4}"),
    ("phone", r"\+[\d ().-]{7,20}|[\d ().-]*\(\d+\)[\d ().-]{5,}|0?[1-9]\d{9,12}"),
    ("phone", r"\d{2,5}([ .-]\d{2,5}){1,4}"),
    ("number", r"[+-]?[\d,]*\.?\d+"),
]
_PATTERNS = [(name, re.compile(text, re.ASCII | re.IGNORECASE)) for name, text in _FORMS]


_CONTACT = [
    pattern
    for name, pattern in _PATTERNS
    if name in ("email", "linkedin_person", "linkedin_company")
] + [re.compile(r"\+?[\d ().-]{10,20}", re.ASCII)]


def has_contact_value(headers: Iterable[str]) -> bool:
    """The first row is data and not a header, so it can have the values of a person."""
    return any(
        pattern.fullmatch(header) and (index < 3 or sum(map(str.isdigit, header)) >= 10)
        for header in headers
        for index, pattern in enumerate(_CONTACT)
    )


def _shape(value: str) -> str:
    value = value[:200]
    for name, pattern in _PATTERNS:
        if pattern.fullmatch(value):
            return name
    shape: list[str] = []
    for char in value:
        kind = unicodedata.category(char)[0]
        if kind == "N":
            shape.append("9")
        elif kind in "LM":
            letter = "A" if char.isupper() else "a"
            if not shape or shape[-1] != letter:
                shape.append(letter)
        else:
            shape.append(char if char.isascii() else "?")
    return "".join(shape)[:40]


def profile(table: Table, sample: int = 1000) -> list[ColumnProfile]:
    values: list[list[str]] = [[] for _ in table.headers]
    count = 0
    for row in islice(table.rows(), sample):
        if row.error:
            continue
        count += 1
        for column, value in zip(values, row.values, strict=False):
            if value and (text := _clean(value)):
                column.append(text)
    return [
        _column(position, header, column, count)
        for position, (header, column) in enumerate(zip(table.headers, values, strict=True))
    ]


def _column(position: int, header: str, values: list[str], count: int) -> ColumnProfile:
    distinct = dict.fromkeys(values)
    return ColumnProfile(
        position=position,
        header=header,
        fill_rate=len(values) / count if count else 0.0,
        distinct=len(distinct),
        shapes=[shape for shape, _ in Counter(map(_shape, values)).most_common(_SHAPES)],
        examples=[value[:80] for value in islice(distinct, _EXAMPLES)],
    )


# Suggestions


def _header_name(header: str) -> str:
    """Like `normal`, but letters of other scripts stay. Without them, all Hindi headers are equal.

    A header that has only marks keeps them.
    """
    if header.isascii():
        return normal(header) or header.strip()
    text = unicodedata.normalize("NFKC", header).casefold().replace("#", "number")
    return "".join(c for c in text if unicodedata.category(c)[0] in "LMN") or header.strip()


_ASK = {normal(name): choices for name, choices in ASK_FIRST.items()}
_LINKEDIN = {
    "linkedin_person": "person_linkedin_url",
    "linkedin_company": "company_linkedin_url",
}


def suggest(profiles: Sequence[ColumnProfile], fields: Sequence[MapField]) -> list[Suggestion]:
    known = {field.key: field for field in fields}
    # The names of a field, then the names that staff saved, then the common names.
    levels: list[tuple[int, dict[str, list[str]]]] = [
        (score, _owners(fields, names))
        for score, names in (
            (100, lambda field: [field.key, field.label]),
            (98, lambda field: field.synonyms),
            (95, lambda field: HEADER_NAMES.get(field.key, [])),
        )
    ]
    found = [_suggestion(column, known, levels) for column in profiles]

    best: dict[str, int] = {}
    for index, item in enumerate(found):
        if item.key:
            other = best.setdefault(item.key, index)
            rank = (item.score, profiles[index].fill_rate)
            if rank > (found[other].score, profiles[other].fill_rate):
                best[item.key] = index
    return [
        item if item.key is None or best[item.key] == index else replace(item, key=None, score=0)
        for index, item in enumerate(found)
    ]


def _owners(
    fields: Sequence[MapField], names: Callable[[MapField], Iterable[str]]
) -> dict[str, list[str]]:
    owners: dict[str, list[str]] = defaultdict(list)
    for field in fields:
        for name in {_header_name(name) for name in names(field)}:
            owners[name].append(field.key)
    return owners


def _suggestion(
    column: ColumnProfile,
    known: dict[str, MapField],
    levels: list[tuple[int, dict[str, list[str]]]],
) -> Suggestion:
    def ask(keys: Iterable[str]) -> Suggestion:
        return Suggestion(column.position, None, 0, [key for key in keys if key in known])

    def field(score: int, key: str, *others: str) -> Suggestion:
        choices = [key, *(other for other in others if other in known)]
        return Suggestion(column.position, key, score, choices)

    name = _header_name(column.header)
    if name in _ASK:
        return ask(_ASK[name])
    shape = column.shapes[0] if column.shapes else None
    by_value = _LINKEDIN.get(shape or "")
    for score, owners in levels:
        keys = owners.get(name, []) if name else []
        if len(keys) > 1:
            return ask(keys)
        if keys:
            key = keys[0]
            if by_value and key != by_value and key in _LINKEDIN.values():
                return field(60, key, by_value)
            if shape and shape != "email" and known[key].type == FieldType.email:
                return field(60, key)
            return field(score, key)
    if by_value in known:
        return field(90, by_value)
    if shape == "email" and "primary_email" in known:
        return field(70, "primary_email")
    return ask(ASK_FIRST["Phone"] if shape == "phone" else ())


# Problems

_NAME_PARTS = ("first_name", "last_name")
# One of these must come from a column. If not, no row can become a person or a company.
_IDENTITY = {
    *("full_name", "first_name", "last_name", "primary_email", "person_linkedin_url"),
    *("company_name", "legal_name", "domain", "website", "company_linkedin_url", "cin"),
}


def problems(
    items: Sequence[MapItem], headers: Sequence[str], fields: Sequence[MapField]
) -> dict[str, str]:
    """The place and the text of each open problem. An import can start only without problems.

    A place is the position of a column, the key of a field that has no column, or `identity`.
    A column without an item is not a problem: the import ignores it.
    """
    known = {field.key: field for field in fields}
    found: dict[str, str] = {}
    users: dict[str, list[MapItem]] = defaultdict(list)
    seen: set[int] = set()
    for item in items:
        place = _place(item)
        text = _item_problem(item, len(headers), known)
        if item.position is not None:
            if item.position in seen:
                text = "This column is in the mapping two times."
            seen.add(item.position)
        if text:
            found[place] = text
        for key in _targets(item):
            users[key].append(item)

    for key, group in users.items():
        if key not in known:
            continue
        label = known[key].label
        if all(item.action == "join" for item in group):
            if len(group) == 1:
                found.setdefault(_place(group[0]), "A join needs two or more columns.")
        elif len(group) > 1:
            text = _conflict(label, group)
            for item in group:
                found[_place(item)] = text

    from_columns = {
        key for key, group in users.items() if any(i.action != "constant" for i in group)
    }
    if not from_columns & _IDENTITY & set(known):
        found["identity"] = (
            "Select a column for a name, an email address, a LinkedIn URL or a company."
        )
    return found


def _place(item: MapItem) -> str:
    return str(item.position) if item.position is not None else item.key or "constant"


def _targets(item: MapItem) -> tuple[str, ...]:
    if item.action == "split_name":
        return _NAME_PARTS
    if item.action in ("map", "join", "constant") and item.key:
        return (item.key,)
    return ()


def _conflict(label: str, group: list[MapItem]) -> str:
    columns = sorted({item.position + 1 for item in group if item.position is not None})
    names = [str(number) for number in columns]
    if len(names) < 2:
        return f"A constant and a column select the same field: {label}."
    listed = f"{', '.join(names[:-1])} and {names[-1]}"
    return f"Columns {listed} select the same field: {label}."


def _item_problem(item: MapItem, width: int, known: dict[str, MapField]) -> str | None:
    if item.action == "constant":
        if item.position is not None:
            return "A constant cannot have a column."
    elif item.position is None or not 0 <= item.position < width:
        return "This column is not in the file."
    if item.action == "undecided":
        return "Select a field, or ignore this column."
    if item.action == "ignore":
        return None
    if any(key not in known for key in _targets(item) or ("",)):
        return "Select a field that exists."
    if item.action == "split_name":
        return None
    field = known[item.key or ""]
    text = item.argument if isinstance(item.argument, str) else ""
    if item.action == "constant":
        if not _clean(text):
            return "Write the text of the constant."
        # The same contact value in each row would merge all people into one.
        if field.type in (FieldType.email, FieldType.phone) or field.key in _LINKEDIN.values():
            return "This field cannot have a constant."
    if item.transform in ("date_dmy", "date_mdy") and field.type != FieldType.date:
        return "Use a date format only for a date field."
    if item.transform == "country_default" and (
        field.key not in ("country", "company_country") or not _clean(text)
    ):
        return "Write a default country, and use it only for a country field."
    if item.transform == "lookup" and not (isinstance(item.argument, dict) and item.argument):
        return "Write the values of the lookup."
    return None


def fingerprint(headers: Sequence[str]) -> str:
    """The same for files with the same columns in the same order."""
    names = [_header_name(header) for header in headers]
    return hashlib.sha256(json.dumps(names).encode()).hexdigest()


# Apply

_DATE = re.compile(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})([ T][\d:.]+)?", re.ASCII)
_ISO_DATE = re.compile(r"(\d{4}-\d{2}-\d{2})([ T][\d:.]+)?", re.ASCII)


def _date(value: str, day_first: bool) -> str:
    """A date that is not clear does not change. The cleaning step then refuses it."""
    if match := _ISO_DATE.fullmatch(value):
        return match[1]
    if match := _DATE.fullmatch(value):
        first, second, year = int(match[1]), int(match[2]), int(match[3])
        day, month = (first, second) if day_first else (second, first)
        try:
            return date(year, month, day).isoformat()
        except ValueError:
            return value
    return value


def _changed(item: MapItem, value: str) -> str:
    match item.transform:
        case "date_dmy" | "date_mdy" if value:
            return _date(value, item.transform == "date_dmy")
        case "country_default" if not value and isinstance(item.argument, str):
            return _clean(item.argument)
        case "lookup":
            # A value that is not in the table does not change.
            return item.lookup.get(value.casefold(), value)
    return value


def _split_name(value: str) -> dict[str, str]:
    before, comma, after = value.partition(",")
    if comma and after.strip() and len(before.split()) == 1 and "," not in after:
        return {"first_name": " ".join(after.split()), "last_name": before.strip()}
    *first, last = value.split()
    if not first:
        return {"first_name": last}
    return {"first_name": " ".join(first), "last_name": last}


def apply(items: Sequence[MapItem], row: Row) -> dict[str, str]:
    """The values of a row for each field. A field without a value is not in the result."""
    if row.error:
        return {}
    result: dict[str, str] = {}
    joins: dict[str, list[tuple[int, int, str, str]]] = {}
    for item in items:
        if item.action in ("ignore", "undecided"):
            continue
        if item.action == "constant":
            if item.key and isinstance(item.argument, str):
                result[item.key] = _clean(item.argument)
            continue
        position = item.position
        if position is None or not 0 <= position < len(row.values):
            continue
        value = _changed(item, _clean(row.values[position] or ""))
        if not value:
            continue
        if item.action == "split_name":
            result |= _split_name(value)
        elif item.key and item.action == "join":
            between = item.argument if isinstance(item.argument, str) else " "
            joins.setdefault(item.key, []).append((item.order, position, between, value))
        elif item.key:
            result[item.key] = value
    for key, parts in joins.items():
        parts.sort()
        # The first column gives the text between the values.
        result[key] = parts[0][2].join(part[3] for part in parts)
    return {key: value for key, value in result.items() if value}
