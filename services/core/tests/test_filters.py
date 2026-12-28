"""The check of a filter tree. It needs no database."""

from typing import Any

import pytest
from pydantic import ValidationError

from prooflead.fields.models import RESERVED_KEYS, FieldCreate, FieldDef, FieldType
from prooflead.search.filters import MAX_VALUES, OPERATORS, Group, Op, problems
from prooflead.search.query import to_query


def field(key: str, kind: str, *, filterable: bool = True, entity: str = "person") -> FieldDef:
    return FieldDef(key=key, type=kind, entity=entity, filterable=filterable, sortable=False)


FIELDS = [
    field("title", "text"),
    field("city", "keyword"),
    field("skills", "keyword_list"),
    field("employee_count", "integer", entity="company"),
    field("growth", "decimal", entity="company"),
    field("founder", "boolean"),
    field("job_change_date", "date"),
    field("primary_email", "email", filterable=False),
    field("mobile_phone", "phone", filterable=False),
    field("headline", "text", filterable=False),
]


def rule(name: str, op: str, *values: str, **more: Any) -> dict[str, Any]:
    return {"field": name, "op": op, "values": list(values), **more}


def check(*rules: Any, how: str = "all") -> dict[str, str]:
    return problems(Group.model_validate({how: list(rules)}), FIELDS)


@pytest.mark.parametrize(
    "good",
    [
        rule("title", "contains", "sales head"),
        rule("city", "is", "Pune", "Mumbai", exclude=True),
        rule("skills", "is", "SQL", "Python", match="all"),
        rule("employee_count", "between", "200", ""),
        rule("employee_count", "between", "", "500"),
        rule("employee_count", "is", "10"),
        rule("growth", "between", "-0.5", "1.25"),
        rule("founder", "is", "true"),
        rule("job_change_date", "after", "2026-01-01"),
        rule("primary_email", "known"),
        rule("mobile_phone", "unknown"),
        rule("anywhere", "contains", "fintech"),
        rule("company_tree", "is", "0e3f1d1c-9a53-4c55-8f0e-1a2b3c4d5e6f"),
    ],
)
def test_a_good_rule(good: dict[str, Any]) -> None:
    assert check(good) == {}
    to_query(Group.model_validate({"all": [good]}), FIELDS)


@pytest.mark.parametrize(
    ("bad", "part"),
    [
        (rule("archived_field", "is", "x"), "field"),
        (rule("headline", "is", "x"), "field"),
        (rule("known", "is", "x"), "field"),
        (rule("title.raw", "is", "x"), "field"),
        (rule("title", "matches", "x"), "op"),
        (rule("title", "between", "a", "b"), "op"),
        (rule("primary_email", "is", "asha@acme.example"), "op"),
        (rule("mobile_phone", "starts_with", "+91"), "op"),
        (rule("employee_count", "contains", "1"), "op"),
        (rule("title", "is"), "values"),
        (rule("title", "is", " "), "values"),
        (rule("title", "known", "x"), "values"),
        (rule("employee_count", "is", "ten"), "values"),
        (rule("employee_count", "is", "\u0661\u0660"), "values"),
        (rule("employee_count", "is", "9" * 30), "values"),
        (rule("employee_count", "between", "5"), "values"),
        (rule("employee_count", "between", "", ""), "values"),
        (rule("employee_count", "between", "500", "200"), "values"),
        (rule("growth", "is", "NaN"), "values"),
        (rule("growth", "is", "1_000"), "values"),
        (rule("growth", "is", " 5 "), "values"),
        (rule("growth", "is", "1e400"), "values"),
        (rule("founder", "is", "yes"), "values"),
        (rule("job_change_date", "after", "2026-02-30"), "values"),
        (rule("job_change_date", "after", "2026-01-01", "2026-01-02"), "values"),
        (rule("job_change_date", "before", "now-1d"), "values"),
        (rule("company_tree", "is", "Acme"), "values"),
        (rule("title", "contains", *["x"] * 101), "values"),
    ],
)
def test_a_bad_rule_names_its_place(bad: dict[str, Any], part: str) -> None:
    assert list(check(rule("city", "is", "Pune"), bad)) == [f"filters.all.1.{part}"]


def test_the_number_of_values() -> None:
    values = [f"{number}.example" for number in range(MAX_VALUES)]
    assert check(rule("city", "is", *values)) == {}
    assert list(check(rule("city", "is", *values, "x"))) == ["filters"]
    many = [rule("title", "contains", *["x"] * 100) for _ in range(6)]
    assert list(check(*many)) == ["filters"]
    assert list(check(*[rule("city", "is", "x")] * 201)) == ["filters"]


def test_the_number_of_words() -> None:
    assert check(rule("anywhere", "contains", "word " * 90)) == {}
    assert list(check(rule("anywhere", "contains", "word " * 95))) == ["filters"]
    # Each of these characters is a word for the index.
    assert list(check(rule("anywhere", "contains", "\u8edf" * 95))) == ["filters"]
    # A long list of whole values is one part.
    assert check(rule("title", "is", *["a b c d"] * 5000)) == {}


def test_an_excluded_filter_is_one_more_part() -> None:
    many = [rule("title", "contains", "a b c d e", exclude=True) for _ in range(180)]
    assert list(check(*many)) == ["filters"]


def test_a_hindi_word_is_one_word() -> None:
    assert check(rule("anywhere", "contains", "\u0915\u0940\u092e\u0924 " * 85)) == {}


def test_the_number_of_groups() -> None:
    assert check(*[{"any": []}] * 100) == {}
    assert list(check(*[{"any": []}] * 101)) == ["filters"]


def test_the_number_of_levels() -> None:
    one = rule("city", "is", "Pune")
    assert check({"any": [{"all": [one]}]}) == {}
    assert list(check({"any": [{"all": [{"any": [one]}]}]})) == ["filters.all.0.any.0.all.0"]


def test_a_place_in_a_deep_group() -> None:
    assert list(check(rule("city", "is", "x"), {"any": [rule("nope", "is", "x")]})) == [
        "filters.all.1.any.0.field"
    ]


def test_a_group_has_one_kind() -> None:
    tree = Group.model_validate({"all": [], "any": []})
    assert list(problems(tree, FIELDS)) == ["filters"]
    with pytest.raises(ValidationError):
        Group.model_validate({"all": [], "script": "x"})
    with pytest.raises(ValidationError):
        Group.model_validate({"all": [rule("city", "is", "x", boost=2)]})


def test_an_empty_tree_finds_all() -> None:
    assert problems(Group(), FIELDS) == {}
    assert to_query(Group(), FIELDS) == {"match_all": {}}


def test_each_type_has_operators() -> None:
    assert OPERATORS.keys() == set(FieldType)
    assert all(Op.known in found for found in OPERATORS.values())


@pytest.mark.parametrize("key", sorted(RESERVED_KEYS))
def test_a_new_field_cannot_have_a_name_of_the_index(key: str) -> None:
    with pytest.raises(ValidationError):
        FieldCreate.model_validate(
            {"key": key, "label": "X", "entity": "person", "type": "keyword", "group_name": "X"}
        )
