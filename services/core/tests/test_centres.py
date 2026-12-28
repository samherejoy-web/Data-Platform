"""The mark of a global centre: an Indian company with a parent in a different country."""

import pytest
import test_index
import test_load
import test_search
from conftest import run_as
from test_delivery import GOOD
from test_filters import rule
from test_index import Index
from test_load import Kit
from test_search import Api, load

kit = test_load.kit
index = test_index.index
api = test_search.api
fresh_snapshots = test_search.fresh_snapshots


@pytest.fixture(autouse=True)
async def columns(monkeypatch: pytest.MonkeyPatch, kit: Kit) -> None:
    for header, key in (
        ("Parent domain", "parent_domain"),
        ("Industry", "industry"),
        ("Company country", "company_country"),
        ("Company city", "company_city"),
    ):
        monkeypatch.setitem(test_load.HEADERS, header, key)
    await run_as(kit.urls.superuser, "TRUNCATE core.company_moves, core.company_closure")


def firm(name: str, country: str, parent: str = "", industry: str = "Retail") -> dict[str, str]:
    row = {
        "company_name": name.title(),
        "domain": f"{name}.example",
        "company_country": country,
        "industry": industry,
        "company_city": "Pune" if country == "India" else "Boston",
    }
    return row | ({"parent_domain": f"{parent}.example"} if parent else {})


GROUPS = (
    firm("shop", "United States"),
    firm("shopindia", "India", "shop"),
    firm("shoppune", "India", "shopindia"),
    firm("soft", "United States", industry="IT Services and IT Consulting"),
    firm("softindia", "India", "soft", "Computer Software"),
    firm("local", "India"),
    firm("localpune", "India", "local"),
    firm("shopusa", "United States", "shop"),
)


async def names(api: Api, *values: str, **more: object) -> list[str]:
    body = {
        "filters": {"all": [rule("global_centre", "is", *values, **more)]},
        "columns": ["company_name"],
        "sort": [{"field": "company_name"}],
    }
    found = await api.rows(body, "/v1/search/company")
    return [row["values"]["company_name"] for row in found["rows"]]


async def test_an_indian_unit_of_a_foreign_group_is_a_centre(index: Index, api: Api) -> None:
    await load(index, *GROUPS)
    # A unit below an Indian unit of a foreign group is also a centre.
    assert await names(api, "in_house") == ["Shopindia", "Shoppune"]
    assert await names(api, "service_company") == ["Softindia"]
    assert await names(api, "in_house", "service_company") == ["Shopindia", "Shoppune", "Softindia"]


async def test_a_row_shows_the_mark(index: Index, api: Api) -> None:
    await load(index, *GROUPS, GOOD | GROUPS[4])
    body = {"filters": {}, "columns": ["company_name"], "size": 25}
    found = await api.rows(body, "/v1/search/company")
    marks = {row["values"]["company_name"]: row["centre"] for row in found["rows"]}
    assert (marks["Shopindia"], marks["Softindia"]) == ("in_house", "service_company")
    assert (marks["Local"], marks["Shop"], marks["Localpune"]) == (None, None, None)


async def test_the_people_of_a_centre(index: Index, api: Api) -> None:
    await load(index, *GROUPS[:2], GOOD | GROUPS[1])
    body = {
        "filters": {"all": [rule("global_centre", "is", "in_house")]},
        "columns": ["full_name"],
    }
    assert (await api.rows(body))["total"] == 1


async def test_a_change_of_the_parent_changes_the_mark(index: Index, api: Api, kit: Kit) -> None:
    await load(index, *GROUPS, date="2026-01-01")
    await load(index, firm("shop", "India"), date="2026-02-01")
    assert await names(api, "in_house") == []
    await load(index, firm("local", "Germany"), date="2026-02-01")
    assert await names(api, "in_house") == ["Localpune"]


async def test_the_filter_takes_only_its_values(index: Index, api: Api) -> None:
    for wrong in (rule("global_centre", "is", "x"), rule("global_centre", "known")):
        answer = await api.call("POST", "/v1/search/company", {"filters": {"all": [wrong]}})
        assert answer.status_code == 422
