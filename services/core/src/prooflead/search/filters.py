"""The filter tree of a search, and the check of it.

`problems` names each fault with its place. `query.to_query` needs a tree without faults.
"""

import re
import uuid
from collections.abc import Callable, Iterator, Mapping, Sequence
from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Discriminator, Field, StringConstraints, Tag

from prooflead.fields.models import FieldDef, FieldType, is_hidden

MAX_LEVELS = 3
MAX_RULES = 200
MAX_GROUPS = 100
MAX_VALUES = 10_000
# Each of these values is one part of the query, so there can be only a few.
MAX_PARTS = 100
MAX_ALL_PARTS = 500
# OpenSearch refuses a query with more than 1,024 parts. A word in one field is one part.
MAX_CLAUSES = 1000

# These are not fields of the registry.
COMPANY = "company"  # One company, without the companies below it.
TREE = "company_tree"  # A company and all companies below it.
# An Indian company with a parent in a different country, see `centres.mark`.
CENTRE = "global_centre"
CENTRES = ("in_house", "service_company")
ANYWHERE = "anywhere"  # Words in the main text fields.
ANYWHERE_FIELDS = (
    "title", "company_name", "headline", "description", "industry", "sub_industry", "niche_tags",
    "keywords", "technologies", "products_services", "skills",
)  # fmt: skip


class Op(StrEnum):
    is_ = "is"
    contains = "contains"
    phrase = "phrase"
    starts_with = "starts_with"
    known = "known"
    unknown = "unknown"
    between = "between"
    before = "before"
    after = "after"


_PRESENCE = (Op.known, Op.unknown)
_WORDS = (Op.is_, Op.contains, Op.phrase, Op.starts_with, *_PRESENCE)
_NUMBER = (Op.is_, Op.between, *_PRESENCE)
OPERATORS: dict[str, tuple[Op, ...]] = {
    FieldType.text: _WORDS,
    FieldType.keyword: _WORDS,
    FieldType.keyword_list: _WORDS,
    FieldType.url: _WORDS,
    FieldType.integer: _NUMBER,
    FieldType.decimal: _NUMBER,
    FieldType.boolean: (Op.is_, *_PRESENCE),
    FieldType.date: (Op.is_, Op.between, Op.before, Op.after, *_PRESENCE),
    # The value stays hidden, but a customer can ask for records that have one.
    FieldType.email: _PRESENCE,
    FieldType.phone: _PRESENCE,
}
_SPECIAL = {
    COMPANY: (Op.is_,),
    TREE: (Op.is_,),
    CENTRE: (Op.is_,),
    ANYWHERE: (Op.contains, Op.phrase),
}

Value = Annotated[str, StringConstraints(max_length=500)]


class Rule(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field: Annotated[str, StringConstraints(max_length=100)]
    # A text, so that `problems` can name the place of an unknown operator.
    op: Annotated[str, StringConstraints(max_length=100)]
    values: list[Value] = []
    exclude: bool = False
    match: Literal["any", "all"] = "any"


def _kind(value: Any) -> str:
    if isinstance(value, Mapping):
        return "rule" if "field" in value else "group"
    return "rule" if isinstance(value, Rule) else "group"


Node = Annotated[
    Annotated[Rule, Tag("rule")] | Annotated["Group", Tag("group")], Discriminator(_kind)
]


class Group(BaseModel):
    """All parts must match, or one part must match. An empty group matches everything."""

    model_config = ConfigDict(extra="forbid")

    all: list[Node] | None = Field(default=None)
    any: list[Node] | None = Field(default=None)


def rules(tree: Group) -> Iterator[Rule]:
    for node in [*(tree.all or []), *(tree.any or [])]:
        if isinstance(node, Rule):
            yield node
        else:
            yield from rules(node)


def _groups(tree: Group) -> int:
    nodes = [*(tree.all or []), *(tree.any or [])]
    return sum(1 + _groups(node) for node in nodes if isinstance(node, Group))


def can_filter(field: FieldDef) -> bool:
    return field.filterable or is_hidden(field.key, field.type)


def operators(field: FieldDef) -> tuple[Op, ...]:
    return _PRESENCE if is_hidden(field.key, field.type) else OPERATORS[field.type]


# The index splits a text into words. Each Chinese or Japanese character is one word there, and
# also most symbols. This count is never too low.
_WORD = re.compile(r"[\u2e80-\u30ff\u31c0-\u9fff\uf900-\ufaff\U00020000-\U0003ffff]|\w|\S")
# The vowel signs of the scripts of India and South-East Asia are a part of their word.
_LETTERS = re.compile(
    r"(?:[^\W\u2e80-\u30ff\u31c0-\u9fff\uf900-\ufaff\U00020000-\U0003ffff]"
    r"|[\u0300-\u036f\u0900-\u0963\u0966-\u0eff])+"
)


def _clauses(rule: Rule) -> int:
    """The number of parts that the rule makes in the query."""
    extra = int(rule.exclude) + int(rule.op == Op.unknown)
    if rule.op not in (Op.contains, Op.phrase):
        one = rule.op == Op.is_ and rule.match == "any"
        return extra + (1 if one else max(len(rule.values), 1))
    words = sum(len(_WORD.findall(_LETTERS.sub("a", value))) for value in rule.values)
    return extra + words * (len(ANYWHERE_FIELDS) if rule.field == ANYWHERE else 1)


def _whole(value: str) -> bool:
    return bool(re.fullmatch(r"-?[0-9]{1,18}", value))


def _decimal(value: str) -> bool:
    return bool(re.fullmatch(r"-?[0-9]{1,18}(\.[0-9]{1,18})?", value))


def _day(value: str) -> bool:
    try:
        return bool(
            re.fullmatch(r"\d{4}-\d{2}-\d{2}", value, re.ASCII) and date.fromisoformat(value)
        )
    except ValueError:
        return False


def _id(value: str) -> bool:
    try:
        return str(uuid.UUID(value)) == value.lower()
    except ValueError:
        return False


_VALID: dict[str, tuple[Callable[[str], bool], str]] = {
    FieldType.integer: (_whole, "Give a whole number."),
    FieldType.decimal: (_decimal, "Give a number."),
    FieldType.date: (_day, "Give a date as YYYY-MM-DD."),
    FieldType.boolean: (lambda value: value in ("true", "false"), "Give true or false."),
    COMPANY: (_id, "Select a company."),
    TREE: (_id, "Select a company."),
    CENTRE: (lambda value: value in CENTRES, "Select a kind of centre."),
}


def _rule_problem(rule: Rule, fields: Mapping[str, FieldDef]) -> tuple[str, str] | None:
    """The part of the rule that is not correct, and the message."""
    field = fields.get(rule.field)
    if rule.field in _SPECIAL:
        kind, allowed = rule.field, _SPECIAL[rule.field]
    elif field is None or not can_filter(field):
        return "field", "This field is not a filter."
    else:
        kind, allowed = field.type, operators(field)
    if rule.op not in allowed:
        return "op", "This field cannot use this operator."
    if rule.op in _PRESENCE:
        return ("values", "This operator takes no value.") if rule.values else None
    if rule.op == Op.between:
        if len(rule.values) != 2 or not any(rule.values):
            return "values", "Give a lowest value, a highest value or the two."
        given = [value for value in rule.values if value]
    else:
        given = rule.values
        if not given:
            return "values", "Give a minimum of one value."
        if rule.op in (Op.before, Op.after) and len(given) != 1:
            return "values", "Give one date."
        if not all(value.strip() for value in given):
            return "values", "A value is empty."
        if len(given) > MAX_PARTS and (rule.op != Op.is_ or rule.match == "all"):
            return "values", f"There can be {MAX_PARTS} values with this operator."
    valid, message = _VALID.get(kind, (None, ""))
    if valid and not all(valid(value) for value in given):
        return "values", message
    if rule.op == Op.between and len(given) == 2:
        low, high = given
        if (Decimal(low) > Decimal(high)) if kind != FieldType.date else (low > high):
            return "values", "The first value is higher than the second one."
    return None


def problems(
    tree: Group, fields: Sequence[FieldDef], place: str = "filters", level: int = 1
) -> dict[str, str]:
    """The faults of the tree. The key is the place, for example `filters.all.0.values`.

    `fields` are the active fields that the account can use.
    """
    if level == 1:
        found = list(rules(tree))
        parts = sum(len(rule.values) for rule in found if rule.op != Op.is_ or rule.match == "all")
        if len(found) > MAX_RULES:
            return {place: f"There can be {MAX_RULES} filters."}
        if _groups(tree) > MAX_GROUPS:
            return {place: f"There can be {MAX_GROUPS} groups."}
        if sum(len(rule.values) for rule in found) > MAX_VALUES:
            return {place: f"There can be {MAX_VALUES} values."}
        if parts > MAX_ALL_PARTS:
            return {place: f"There can be {MAX_ALL_PARTS} text values."}
        if _groups(tree) + sum(_clauses(rule) for rule in found) > MAX_CLAUSES:
            return {place: "The filters have too many words. Remove some words."}
    if level > MAX_LEVELS:
        return {place: f"There can be {MAX_LEVELS} levels."}
    if tree.all is not None and tree.any is not None:
        return {place: "Use all or any, not the two."}
    keys = {field.key: field for field in fields}
    result: dict[str, str] = {}
    name = "all" if tree.any is None else "any"
    for number, node in enumerate(tree.all or tree.any or []):
        here = f"{place}.{name}.{number}"
        if isinstance(node, Group):
            result |= problems(node, fields, here, level + 1)
        elif problem := _rule_problem(node, keys):
            result[f"{here}.{problem[0]}"] = problem[1]
    return result
