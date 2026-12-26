"""The queries of the filters against a real OpenSearch."""

import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import pytest
from conftest import search_url
from test_filters import FIELDS, rule

from prooflead.fields.models import Entity
from prooflead.search.client import SearchClient
from prooflead.search.filters import Group, problems
from prooflead.search.mapping import index_body
from prooflead.search.query import MATCHED, to_query

TOP, UNIT, OTHER = (str(uuid.UUID(int=number)) for number in (1, 2, 3))
PEOPLE: dict[str, dict[str, Any]] = {
    "asha": {
        "title": "Senior Sales Manager", "city": "Pune", "skills": ["SQL", "Python"],
        "employee_count": 200, "growth": 0.5, "founder": False, "job_change_date": "2026-01-01",
        "known": ["title", "city", "primary_email"], "company_tree": [TOP],
    },
    "ravi": {
        "title": "Head of Sales", "city": "PUNE", "skills": ["Python"], "employee_count": 5000,
        "growth": -1.5, "founder": True, "job_change_date": "2026-06-01",
        "known": ["title", "city", "mobile_phone"], "company_tree": [TOP, UNIT],
    },
    "zoe": {
        "title": "Ingénieur * Réseau", "city": "São Paulo", "skills": ["SQL"],
        "known": ["title", "city"], "company_tree": [OTHER],
    },
    "none": {"known": [], "company_tree": []},
}  # fmt: skip
Find = Callable[..., Awaitable[set[str]]]


@pytest.fixture(scope="module")
def name() -> str:
    return f"test_{uuid.uuid4().hex[:12]}_query"


@pytest.fixture
async def find(name: str) -> AsyncIterator[Find]:
    client = SearchClient(search_url())
    lines: list[dict[str, Any]] = []
    for key, values in PEOPLE.items():
        lines += [{"index": {"_index": name, "_id": key}}, values | {"id": key}]
    await client.request("PUT", f"/{name}", index_body(FIELDS, Entity.person))
    results = await client.bulk(lines)
    assert all(result["status"] == 201 for result in results), results
    await client.request("POST", f"/{name}/_refresh")

    async def run(*rules: Any, how: str = "all") -> set[str]:
        tree = Group.model_validate({how: list(rules)})
        assert problems(tree, FIELDS) == {}
        body = {"query": to_query(tree, FIELDS), "size": 100}
        found = await client.request("POST", f"/{name}/_search", body)
        run.hits = found["hits"]["hits"]  # type: ignore[attr-defined]
        return {hit["_id"] for hit in found["hits"]["hits"]}

    yield run
    await client.request("DELETE", f"/{name}")
    await client.close()


async def test_each_operator(find: Find) -> None:
    for wanted, given in [
        ({"asha", "ravi"}, rule("city", "is", "pune")),
        ({"zoe"}, rule("city", "is", "Sao Paulo")),
        ({"asha", "ravi", "zoe"}, rule("city", "is", "Pune", "são paulo")),
        ({"asha"}, rule("title", "contains", "manager SALES")),
        ({"asha", "zoe"}, rule("title", "contains", "manager", "reseau")),
        ({"asha"}, rule("title", "phrase", "sales manager")),
        (set(), rule("title", "phrase", "manager sales")),
        ({"ravi"}, rule("title", "starts_with", "head OF")),
        ({"asha"}, rule("skills", "is", "sql", "python", match="all")),
        ({"asha", "ravi", "zoe"}, rule("skills", "is", "sql", "python")),
        ({"asha"}, rule("employee_count", "is", "200")),
        ({"asha", "ravi"}, rule("employee_count", "between", "200", "")),
        ({"asha"}, rule("employee_count", "between", "", "200")),
        ({"asha"}, rule("employee_count", "between", "200", "4999")),
        ({"ravi"}, rule("growth", "between", "-2", "0")),
        ({"ravi"}, rule("founder", "is", "true")),
        ({"ravi"}, rule("job_change_date", "after", "2026-01-01")),
        ({"asha"}, rule("job_change_date", "before", "2026-06-01")),
        ({"asha"}, rule("job_change_date", "is", "2026-01-01")),
        ({"asha"}, rule("primary_email", "known")),
        ({"asha", "zoe", "none"}, rule("mobile_phone", "unknown")),
        ({"none"}, rule("city", "unknown")),
        ({"zoe", "none"}, rule("city", "is", "Pune", exclude=True)),
        ({"ravi", "zoe", "none"}, rule("primary_email", "known", exclude=True)),
        ({"asha", "ravi"}, rule("company_tree", "is", TOP)),
        ({"ravi"}, rule("company_tree", "is", UNIT)),
        ({"asha", "ravi"}, rule("anywhere", "contains", "sales")),
    ]:
        assert await find(given) == wanted, given


async def test_groups(find: Find) -> None:
    sales, pune = rule("title", "contains", "sales"), rule("city", "is", "Pune")
    founder = rule("founder", "is", "true")
    assert await find() == PEOPLE.keys()
    assert await find(sales, founder) == {"ravi"}
    assert await find(founder, rule("city", "is", "são paulo"), how="any") == {"ravi", "zoe"}
    assert await find(pune, {"any": [founder, rule("skills", "is", "SQL")]}) == {"asha", "ravi"}


async def test_a_word_search_names_its_field(find: Find) -> None:
    assert await find(rule("anywhere", "contains", "python")) == {"asha", "ravi"}
    for hit in find.hits:  # type: ignore[attr-defined]
        assert hit["matched_queries"] == [f"{MATCHED}skills"]


@pytest.mark.parametrize("op", ["is", "contains", "phrase", "starts_with"])
@pytest.mark.parametrize(
    "value",
    ["*", "?", "[a-z]", '{"match_all":{}}', "title:*", "pu* OR *", "\\", "/.*/", "x" * 500],
)
async def test_a_value_is_only_a_value(find: Find, op: str, value: str) -> None:
    assert await find(rule("title", op, value)) == set()


async def test_ten_thousand_values(find: Find) -> None:
    values = [f"City {number}" for number in range(9_999)]
    assert await find(rule("city", "is", *values, "Pune")) == {"asha", "ravi"}
