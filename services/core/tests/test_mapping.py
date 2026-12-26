"""One source column goes to one field."""

from collections.abc import Iterator, Sequence

import pytest
from pydantic import ValidationError

from prooflead.fields.header_names import ASK_FIRST, HEADER_NAMES
from prooflead.fields.seed import starting_fields
from prooflead.imports.mapping import (
    ColumnProfile,
    MapField,
    MapItem,
    apply,
    fingerprint,
    problems,
    profile,
    suggest,
)
from prooflead.imports.readers import Row, Table

FIELDS = [
    MapField(field.key, field.label, field.entity, field.type, field.synonyms)
    for field in starting_fields()
]


def table(headers: list[str], rows: Sequence[list[str | None]] = ()) -> Table:
    def read() -> Iterator[Row]:
        for number, values in enumerate(rows, 2):
            yield Row(number, values)

    return Table("t", headers, read)


def column(header: str, position: int = 0, *values: str) -> ColumnProfile:
    (found,) = profile(table([header], [[value] for value in values]))
    return ColumnProfile(
        position, header, found.fill_rate, found.distinct, found.shapes, found.examples
    )


# Profile


def test_a_profile_describes_each_column() -> None:
    rows: list[list[str | None]] = [["Asha Rao", "a@acme.example"], ["Ravi", None]]
    source = table(["Name", "Mail"], rows)
    bad = Row(9, [None, None], "cell_count")
    name, mail = profile(Table("t", source.headers, lambda: iter([*source.rows(), bad])))
    assert (name.position, name.header, name.fill_rate, name.distinct) == (0, "Name", 1.0, 2)
    assert name.examples == ["Asha Rao", "Ravi"]
    assert name.shapes == ["Aa Aa", "Aa"]
    assert (mail.position, mail.fill_rate, mail.shapes) == (1, 0.5, ["email"])


def test_a_shape_never_shows_letters_or_digits() -> None:
    found = column("X", 0, "Flat 12-B, Räkna", "नाम 5", "東京").shapes
    assert set(found) == {"Aa 99-A, Aa", "a 9", "a"}


@pytest.mark.parametrize(
    ("value", "shape"),
    [
        ("https://www.linkedin.com/in/asha-rao", "linkedin_person"),
        ("in.linkedin.com/in/asha", "linkedin_person"),
        ("linkedin.com/company/acme", "linkedin_company"),
        ("https://acme.example/a?b=1", "url"),
        ("+1 (212) 555-0147", "phone"),
        ("12,00,000", "number"),
        ("2026-12-24", "date"),
        ("05/12/2026", "date"),
    ],
)
def test_a_known_form_has_a_name(value: str, shape: str) -> None:
    assert column("X", 0, value).shapes == [shape]


def test_a_profile_reads_only_the_sample() -> None:
    read = 0

    def rows() -> Iterator[Row]:
        nonlocal read
        for number in range(10_000):
            read += 1
            yield Row(number, [f"{number}" + "x" * 1000])

    (found,) = profile(Table("t", ["A"], rows), sample=50)
    assert read == 50
    assert found.distinct == 50
    assert len(found.examples) == 5
    assert max(map(len, found.examples)) <= 80


def test_a_table_without_rows_has_a_profile() -> None:
    assert profile(table(["A"])) == [ColumnProfile(0, "A", 0.0, 0, [], [])]


# Suggestions


def test_each_known_header_suggests_its_field() -> None:
    names = [(name, key) for key, names in HEADER_NAMES.items() for name in names]
    names += [(field.label, field.key) for field in FIELDS] + [(f.key, f.key) for f in FIELDS]
    unclear = {name.lower() for name in ASK_FIRST}
    for name, key in names:
        if name.replace("_", " ").lower() in unclear:
            continue
        (found,) = suggest([column(name)], FIELDS)
        assert (found.key, found.score >= 95) == (key, True), name


@pytest.mark.parametrize("header", ASK_FIRST)
def test_an_unclear_header_always_asks(header: str) -> None:
    for values in ((), ("https://linkedin.com/in/a",), ("a@acme.example",)):
        (found,) = suggest([column(f" {header.upper()}_", 0, *values)], FIELDS)
        assert found.key is None
        assert found.choices == list(ASK_FIRST[header])


def test_values_suggest_a_field_for_a_strange_header() -> None:
    def key_and_score(value: str) -> tuple[str | None, int]:
        (found,) = suggest([column("F7", 0, value)], FIELDS)
        return found.key, found.score

    assert key_and_score("https://linkedin.com/in/asha")[0] == "person_linkedin_url"
    assert key_and_score("https://linkedin.com/company/acme")[0] == "company_linkedin_url"
    key, score = key_and_score("a@acme.example")
    assert key == "primary_email"
    assert 0 < score < 90
    assert key_and_score("nothing special") == (None, 0)


def test_a_phone_column_with_a_strange_header_asks() -> None:
    (found,) = suggest([column("F7", 0, "+1 212 555 0147")], FIELDS)
    assert (found.key, found.choices) == (None, list(ASK_FIRST["Phone"]))


def test_values_that_disagree_with_the_header_need_a_decision() -> None:
    (found,) = suggest([column("LinkedIn Profile", 0, "https://linkedin.com/company/acme")], FIELDS)
    assert found.score < 90
    assert found.choices == ["person_linkedin_url", "company_linkedin_url"]
    (found,) = suggest([column("Email", 0, "Asha Rao")], FIELDS)
    assert (found.key, found.score < 90) == ("primary_email", True)


def test_only_the_better_of_two_columns_has_the_suggestion() -> None:
    columns = [
        column("Email", 0, "", "a@acme.example"),
        column("Email", 1, "b@acme.example", "a@acme.example"),
        column("F7", 2, "b@acme.example", "a@acme.example"),
    ]
    found = suggest(columns, FIELDS)
    assert [item.position for item in found] == [0, 1, 2]
    assert [item.key for item in found] == [None, "primary_email", None]
    assert [item.choices for item in found] == [["primary_email"]] * 3


def test_a_name_that_two_fields_have_needs_a_decision() -> None:
    fields = [
        MapField("budget", "Budget", "company", "text", ["Spend"]),
        MapField("spend_level", "Spend level", "company", "text", ["spend"]),
    ]
    (found,) = suggest([column("SPEND")], fields)
    assert (found.key, found.choices) == (None, ["budget", "spend_level"])


def test_only_fields_that_exist_are_suggested() -> None:
    fields = [MapField("mobile_phone", "Mobile phone", "person", "phone", [])]
    found = suggest([column("First"), column("Phone", 1), column("F7", 2, "a@b.example")], fields)
    assert [(item.key, item.choices) for item in found] == [
        (None, []),
        (None, ["mobile_phone"]),
        (None, []),
    ]


def test_a_header_in_a_different_script_is_not_a_known_name() -> None:
    assert [item.key for item in suggest([column("Émail"), column("नाम", 1)], FIELDS)] == [None] * 2


# Problems


def mapped(position: int, key: str, **more: object) -> MapItem:
    return MapItem.model_validate({"position": position, "action": "map", "key": key, **more})


def item(position: int | None, action: str, key: str | None = None, **more: object) -> MapItem:
    return MapItem.model_validate({"position": position, "action": action, "key": key, **more})


HEADERS = ["A", "B", "C", "D"]


def found(*items: MapItem) -> dict[str, str]:
    return problems([mapped(3, "company_name"), *items], HEADERS, FIELDS)


def test_a_good_mapping_has_no_problem() -> None:
    assert found(mapped(0, "primary_email"), item(1, "ignore")) == {}
    assert found(item(0, "split_name"), item(None, "constant", "country", argument="India")) == {}
    joined = [item(0, "join", "description", order=1), item(1, "join", "description")]
    assert found(*joined) == {}


def test_one_field_for_two_columns_names_both() -> None:
    result = found(mapped(0, "title"), mapped(2, "title"))
    assert set(result) == {"0", "2"}
    # People count columns from 1.
    assert all("Columns 1 and 3" in text and "Title" in text for text in result.values())


@pytest.mark.parametrize(
    ("items", "place"),
    [
        ([item(0, "undecided")], "0"),
        ([mapped(0, "no_such_field")], "0"),
        ([item(0, "map")], "0"),
        ([mapped(4, "title")], "4"),
        ([mapped(-1, "title")], "-1"),
        ([item(None, "map", "title")], "title"),
        ([mapped(0, "title"), mapped(0, "city")], "0"),
        ([mapped(0, "title"), item(0, "ignore")], "0"),
        ([item(0, "split_name"), mapped(1, "first_name")], "1"),
        ([item(0, "split_name"), item(1, "split_name")], "1"),
        ([item(0, "join", "title")], "0"),
        ([item(0, "join", "title"), item(1, "join", "title"), mapped(2, "title")], "2"),
        ([mapped(0, "title"), item(None, "constant", "title", argument="x")], "0"),
        ([item(None, "constant", "title")], "title"),
        ([item(None, "constant", "title", argument=" ")], "title"),
        ([item(0, "constant", "title", argument="x")], "0"),
        ([item(None, "constant", "primary_email", argument="a@acme.example")], "primary_email"),
        ([mapped(0, "title", transform="date_dmy")], "0"),
        ([mapped(0, "country", transform="country_default")], "0"),
        ([mapped(0, "title", transform="country_default", argument="India")], "0"),
        ([mapped(0, "title", transform="lookup", argument="x")], "0"),
        ([mapped(0, "title", transform="lookup", argument={})], "0"),
    ],
)
def test_each_problem_is_found(items: list[MapItem], place: str) -> None:
    assert place in found(*items)


def test_a_record_needs_an_identity() -> None:
    assert set(problems([mapped(0, "title")], HEADERS, FIELDS)) == {"identity"}
    fixed = item(None, "constant", "company_name", argument="Acme")
    assert set(problems([mapped(0, "title"), fixed], HEADERS, FIELDS)) == {"identity"}
    for key in ("full_name", "primary_email", "person_linkedin_url", "company_name", "domain"):
        assert problems([mapped(0, key)], HEADERS, FIELDS) == {}
    assert problems([item(0, "split_name")], HEADERS, FIELDS) == {}


def test_users_cannot_send_other_actions_or_data() -> None:
    for more in ({"action": "run"}, {"transform": "eval"}, {"code": "x"}, {"argument": "x" * 2000}):
        with pytest.raises(ValidationError):
            MapItem.model_validate({"position": 0, "action": "map", "key": "title", **more})


# Fingerprint


def test_the_fingerprint_ignores_case_spaces_and_marks() -> None:
    first = fingerprint(["First Name", "E-mail", "# Employees"])
    assert first == fingerprint([" first_name", "EMAIL", "#employees"])
    different = [
        ["E-mail", "First Name", "# Employees"],
        ["First Name", "E-mail"],
        ["First Name", "E-mail", "# Employees", ""],
        ["First NameE", "mail", "# Employees"],
        ["First Name", "E-mail", "Employees"],
    ]
    assert first not in {fingerprint(headers) for headers in different}
    # Headers without Latin letters are different too.
    assert len({fingerprint([name]) for name in ("नाम", "पता", "名前", "", "%")}) == 5


# Apply


def applied(*items: MapItem, values: list[str | None]) -> dict[str, str]:
    return apply(items, Row(2, values))


def test_apply_maps_and_cleans_values() -> None:
    items = [mapped(1, "title"), mapped(0, "city"), item(2, "ignore"), item(3, "undecided")]
    assert applied(*items, values=[" Pune\u200b ", "Head", "x", "y"]) == {
        "title": "Head",
        "city": "Pune",
    }
    assert applied(*items, values=[" ", None, "x", "y"]) == {}
    assert apply(items, Row(2, [None] * 4, "cell_count")) == {}


@pytest.mark.parametrize(
    ("transform", "raw", "value"),
    [
        ("date_dmy", "05/12/2026", "2026-12-05"),
        ("date_mdy", "05/12/2026", "2026-05-12"),
        ("date_dmy", "5-1-2026", "2026-01-05"),
        ("date_dmy", "05.12.2026 10:30", "2026-12-05"),
        ("date_dmy", "2026-12-05", "2026-12-05"),
        ("date_dmy", "2026-12-05 00:00:00", "2026-12-05"),
        # An unclear or incorrect date does not change, so the cleaning step refuses it.
        ("date_dmy", "05/12/26", "05/12/26"),
        ("date_mdy", "31/12/2026", "31/12/2026"),
        ("date_dmy", "soon", "soon"),
    ],
)
def test_apply_changes_dates(transform: str, raw: str, value: str) -> None:
    items = mapped(0, "job_change_date", transform=transform)
    assert applied(items, values=[raw]) == {"job_change_date": value}


def test_apply_country_default_lookup_and_constant() -> None:
    country = mapped(0, "country", transform="country_default", argument="India")
    assert applied(country, values=[None]) == {"country": "India"}
    assert applied(country, values=["Nepal"]) == {"country": "Nepal"}
    lookup = mapped(0, "industry", transform="lookup", argument={"it": "Software"})
    assert applied(lookup, values=[" IT "]) == {"industry": "Software"}
    assert applied(lookup, values=["Steel"]) == {"industry": "Steel"}
    fixed = item(None, "constant", "country", argument="India")
    assert applied(fixed, values=[]) == {"country": "India"}


def test_apply_join_uses_the_order() -> None:
    items = [
        item(0, "join", "company_street", order=2, argument=", "),
        item(2, "join", "company_street", order=1, argument=", "),
        item(1, "join", "company_street", order=3, argument=", "),
    ]
    assert applied(*items, values=["MG Road", "Pune", "12"]) == {
        "company_street": "12, MG Road, Pune"
    }
    assert applied(*items, values=["MG Road", None, None]) == {"company_street": "MG Road"}


@pytest.mark.parametrize(
    ("name", "result"),
    [
        ("Asha Rao", {"first_name": "Asha", "last_name": "Rao"}),
        ("R. K. Sharma", {"first_name": "R. K.", "last_name": "Sharma"}),
        ("Sharma, R K", {"first_name": "R K", "last_name": "Sharma"}),
        ("Madonna", {"first_name": "Madonna"}),
        (" ", {}),
    ],
)
def test_apply_splits_a_name(name: str, result: dict[str, str]) -> None:
    assert applied(item(0, "split_name"), values=[name]) == result
