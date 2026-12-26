"""Sentences and the filters that they make. It needs no database."""
# ruff: noqa: E501 - one line for each sentence

import asyncio
import json
import time
from collections.abc import AsyncIterator, Callable
from typing import Any

import httpx2
import pytest

from prooflead.fields.models import Entity, FieldDef
from prooflead.fields.seed import starting_fields
from prooflead.imports.countries import country_code
from prooflead.search import sentence
from prooflead.search.filters import Op, Rule, problems, rules
from prooflead.search.sentence import Model, Parsed, ask_model, parse

FIELDS = list(starting_fields())
SHORT = {
    "normalised_title": "title", "company_country": "company country", "company_city": "company city",
    "company_state": "company state", "employee_count": "employees", "company_name": "company",
}  # fmt: skip


def usable(entity: Entity) -> list[FieldDef]:
    return [item for item in FIELDS if item.entity == entity or entity == Entity.person]


def show(rule: Rule) -> str:
    """For example `city Pune/Mumbai`, and with a minus for an excluded filter."""
    values = rule.values
    if rule.field.endswith("country"):
        values = sorted({country_code(value) or value for value in values})
    text = "..".join(values) if rule.op == Op.between else "/".join(values)
    if rule.op in (Op.known, Op.unknown):
        text = rule.op
    return f"{'-' if rule.exclude else ''}{SHORT.get(rule.field, rule.field)} {text}"


# The sentence, the filters and the words that make no filter.
PEOPLE = [
    ("CTOs of fintech companies in Pune with more than 200 employees",
     ["title Chief Technology Officer", "anywhere fintech", "company city Pune", "employees 201.."], []),
    ("Sales directors in Mumbai", ["department Sales", "seniority Director", "city Mumbai"], []),
    ("heads of marketing in Bangalore", ["seniority Head", "department Marketing", "city Bengaluru"], []),
    ("HR managers in Delhi or Gurgaon",
     ["department Human Resources", "seniority Manager", "city Delhi/Gurugram"], []),
    ("CFOs in India", ["title Chief Financial Officer", "country IN"], []),
    ("CFOs and CEOs in the United States",
     ["title Chief Financial Officer/Chief Executive Officer", "country US"], []),
    ("VPs of finance in the US", ["seniority VP", "department Finance", "country US"], []),
    ("founders of startups in Bengaluru", ["seniority Owner, Founder", "company city Bengaluru"], []),
    ("co-founders in Hyderabad with email", ["seniority Owner, Founder", "city Hyderabad", "primary_email known"], []),
    ("directors in Chennai without mobile", ["seniority Director", "city Chennai", "-mobile_phone known"], []),
    ("people in Kerala with a mobile number", ["state Kerala", "mobile_phone known"], []),
    ("managers in Pune with email and mobile", ["seniority Manager", "city Pune", "primary_email known", "mobile_phone known"], []),
    ("IT heads in Noida", ["department Information Technology", "seniority Head", "city Noida"], []),
    ("find it in Noida", ["city Noida"], ["it"]),
    ("procurement managers not in Mumbai", ["sub_department Procurement", "seniority Manager", "-city Mumbai"], []),
    ("procurement managers not in Mumbai or Delhi", ["sub_department Procurement", "seniority Manager", "-city Mumbai/Delhi"], []),
    ("sales managers in India but not Mumbai", ["department Sales", "seniority Manager", "country IN", "-city Mumbai"], []),
    ("directors in India except interns", ["seniority Director", "country IN", "-seniority Intern"], []),
    ("CISOs at banks", ["title Chief Information Security Officer"], ["banks"]),
    ("CMOs at Acme Foods", ["title Chief Marketing Officer", "company Acme Foods"], []),
    ("people who work at Tata Motors in Pune", ["company Tata Motors", "city Pune"], []),
    ("engineering heads of companies using Salesforce", ["department Engineering", "seniority Head", "technologies Salesforce"], []),
    ("CIOs of companies using AWS or Azure", ["title Chief Information Officer", "technologies AWS/Azure"], []),
    ("developers who know Python", ["sub_department Software Development", "skills Python"], []),
    ("decision makers at SaaS companies",
     ["seniority Owner, Founder/C-level/VP/Head/Director", "anywhere SaaS"], []),
    ("C-level at healthcare companies in Texas", ["seniority C-level", "anywhere healthcare", "company state Texas"], []),
    ("CEOs of companies with 50-200 employees", ["title Chief Executive Officer", "employees 50..200"], []),
    ("CEOs of companies with between 50 and 200 employees", ["title Chief Executive Officer", "employees 50..200"], []),
    ("CEOs of companies with 1,000+ employees", ["title Chief Executive Officer", "employees 1000.."], []),
    ("CEOs of companies with 5k+ people", ["title Chief Executive Officer", "employees 5000.."], []),
    ("CEOs of companies with fewer than 50 employees", ["title Chief Executive Officer", "employees ..49"], []),
    ("CEOs of companies with at least 500 staff", ["title Chief Executive Officer", "employees 500.."], []),
    ("CEOs of companies with up to 100 employees", ["title Chief Executive Officer", "employees ..100"], []),
    ("CTOs of companies founded after 2015", ["title Chief Technology Officer", "founded_year 2016.."], []),
    ("CTOs of series A startups", ["title Chief Technology Officer", "latest_funding_stage Series A"], []),
    ("talent acquisition heads at companies that are hiring",
     ["sub_department Talent Acquisition", "seniority Head", "open_jobs 1.."], []),
    ("finance directors in London, UK", ["department Finance", "seniority Director", "city London", "country GB"], []),
    ("payroll managers in Tamil Nadu", ["sub_department Payroll", "seniority Manager", "state Tamil Nadu"], []),
    ("legal counsel in New York", ["department Legal", "city New York"], []),
    ("legal heads in NYC", ["department Legal", "seniority Head", "city New York"], []),
    ("managers in New Delhi", ["seniority Manager", "city New Delhi"], []),
    ("managers in Navi Mumbai", ["seniority Manager", "city Navi Mumbai"], []),
    ("purple elephants in Pune", ["city Pune"], ["purple elephants"]),
    ("vice presidents of supply chain", ["seniority VP", "department Supply Chain"], []),
    ("owners in Surat with linkedin", ["seniority Owner, Founder", "city Surat"], ["linkedin"]),
    ("product owners in Pune", ["sub_department Product Management", "city Pune"], []),
    ("GCC heads in Hyderabad", ["gcc_unit known", "seniority Head", "city Hyderabad"], []),
    ("American CFOs", ["country US", "title Chief Financial Officer"], []),
    ("CFOs of American companies", ["title Chief Financial Officer", "company country US"], []),
    ("CFOs of Indian pharma companies", ["title Chief Financial Officer", "company country IN", "anywhere pharma"], []),
]  # fmt: skip
COMPANIES = [
    ("fintech companies in Pune", ["anywhere fintech", "company city Pune"], []),
    ("Indian companies with more than 1000 employees", ["company country IN", "employees 1001.."], []),
    ("companies in India using SAP", ["company country IN", "technologies SAP"], []),
    ("cold chain companies in Maharashtra", ["anywhere cold chain", "company state Maharashtra"], []),
    ("companies founded before 2000 in Kolkata", ["founded_year ..1999", "company city Kolkata"], []),
    ("companies with revenue over 10 million", ["revenue 10000001.."], []),
    ("companies with revenue above 5 crore", ["revenue 50000001.."], []),
    ("companies not in the US", ["-company country US"], []),
    ("companies in Chennai that are hiring", ["company city Chennai", "open_jobs 1.."], []),
    ("seed funded startups in Bengaluru", ["latest_funding_stage Seed", "company city Bengaluru"], []),
]  # fmt: skip
ALL = [(Entity.person, *item) for item in PEOPLE] + [(Entity.company, *item) for item in COMPANIES]


def test_there_are_sixty_sentences() -> None:
    assert len(ALL) >= 60


@pytest.mark.parametrize(
    ("entity", "sentence", "wanted", "rest"), ALL, ids=[item[1] for item in ALL]
)
def test_a_sentence(entity: Entity, sentence: str, wanted: list[str], rest: list[str]) -> None:
    found = parse(sentence, usable(entity), entity)
    assert sorted(map(show, rules(found.filters))) == sorted(wanted)
    assert found.rest == rest
    assert problems(found.filters, usable(entity)) == {}


@pytest.mark.parametrize(
    "sentence",
    [
        "", " ", "?" * 500, "not", "not not not in", "between 9 and 3 employees",
        "99999999999999999999 employees", "in in in or or", "companies companies companies",
        '{"match_all": {}}', "x" * 500, "नमस्ते पुणे", "with " * 100, "using , and or", "at " + "A " * 200,
    ],
)  # fmt: skip
@pytest.mark.parametrize("entity", list(Entity))
def test_a_strange_sentence_makes_no_bad_filter(sentence: str, entity: Entity) -> None:
    found = parse(sentence, usable(entity), entity)
    assert problems(found.filters, usable(entity)) == {}


def test_a_field_that_the_account_cannot_use_stays_in_the_rest() -> None:
    fields = [item for item in FIELDS if item.key not in ("city", "company_city")]
    found = parse("CFOs in Pune", fields, Entity.person)
    assert list(map(show, rules(found.filters))) == ["title Chief Financial Officer"]
    assert found.rest == ["Pune"]


# The model

GOOD = {"filters": {"all": [{"field": "city", "op": "is", "values": ["Pune"]}]}, "rest": ["x"]}


def answer(content: Any) -> httpx2.Response:
    text = content if isinstance(content, str) else json.dumps(content)
    return httpx2.Response(200, json={"choices": [{"message": {"content": text}}]})


async def ask(
    handler: Callable[[httpx2.Request], httpx2.Response], words: str = "people in Pune"
) -> Parsed | None:
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handler)) as http:
        model = Model("https://model.example/v1/", "secret-key", "some-model")
        return await ask_model(http, model, words, FIELDS)


async def test_a_good_answer_of_the_model() -> None:
    seen: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return answer(GOOD)

    found = await ask(handler)
    assert found is not None
    assert (found.by, found.rest, list(map(show, rules(found.filters)))) == (
        "model", ["x"], ["city Pune"],
    )  # fmt: skip
    assert str(seen[0].url) == "https://model.example/v1/chat/completions"
    body = json.loads(seen[0].content)
    # Only the sentence and the list of fields go out.
    assert body.keys() == {"model", "temperature", "response_format", "messages"}
    assert [message["role"] for message in body["messages"]] == ["system", "user"]
    assert body["messages"][1]["content"] == "people in Pune"
    assert "secret-key" not in repr(Model("u", "secret-key", "n"))


@pytest.mark.parametrize(
    "reply",
    [
        lambda: answer("no JSON"),
        lambda: answer([]),
        lambda: answer({"rest": []}),
        lambda: answer({"filters": {}}),
        lambda: answer({"filters": {"all": [{"field": "nope", "op": "is", "values": ["x"]}]}}),
        lambda: answer(
            {"filters": {"all": [{"field": "primary_email", "op": "is", "values": ["x"]}]}}
        ),
        lambda: httpx2.Response(200, json={}),
        lambda: httpx2.Response(429, json={}),
        lambda: httpx2.Response(500, text="x"),
    ],
)
async def test_a_bad_answer_of_the_model(reply: Callable[[], httpx2.Response]) -> None:
    assert await ask(lambda _: reply()) is None


async def test_a_slow_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sentence, "MODEL_SECONDS", 0.05)

    class Slow(httpx2.AsyncByteStream):
        """Each part comes in time, but the full answer does not."""

        async def __aiter__(self) -> AsyncIterator[bytes]:
            for _ in range(100):
                await asyncio.sleep(0.02)
                yield b" "

    start = time.monotonic()
    assert await ask(lambda _: httpx2.Response(200, stream=Slow())) is None
    assert time.monotonic() - start < 1


async def test_the_model_gets_no_contact_values() -> None:
    seen = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request.content.decode())
        return httpx2.Response(500)

    words = "asha.rao@acme.example or +91 98123 45678 or (212) 555-0123, more than 1000000 revenue"
    await ask(handler, words)
    for value in ("asha.rao", "98123", "45678", "555-0123"):
        assert value not in seen[0]
    assert "1000000" in seen[0]


@pytest.mark.parametrize(
    "words",
    [
        "companies with 1000-10000 employees", "500-10000 employees", "10000-50000 employees",
        "revenue 100 000 000", "revenue over 10000000000", "revenue over 10 000 000 000",
        "founded 2010-2020",
    ],
)  # fmt: skip
def test_a_number_is_not_a_phone(words: str) -> None:
    assert sentence._without_contacts(words) == words


@pytest.mark.parametrize(
    "phone",
    [
        "022 2345 6789",
        "020 7946 0958",
        "98 1234 5678",
        "9812345678",
        "+1 212 555 0123",
        "(212) 555-0123",
    ],
)
def test_a_phone_does_not_go_to_the_model(phone: str) -> None:
    assert (
        sentence._without_contacts(f"the CTO with {phone} in Pune")
        == "the CTO with [phone] in Pune"
    )


def test_two_limits_make_one_range() -> None:
    found = parse(
        "companies with more than 50 employees and less than 200 employees", FIELDS, Entity.company
    )
    [one] = [rule for rule in rules(found.filters) if rule.field == "employee_count"]
    assert one.values == ["51", "199"]
