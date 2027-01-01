"""The search routes with a real database and a real OpenSearch."""

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator, Callable, Iterator
from typing import Any

import httpx2
import pytest
import test_index
import test_load
from conftest import CLOSED, DatabaseUrls, claims, run_as, search_url, sign
from fastapi import FastAPI
from test_filters import rule
from test_index import RAVI, Index
from test_load import ASHA

from prooflead.app import create_app
from prooflead.config import Settings
from prooflead.control import check
from prooflead.db import Database
from prooflead.fields.models import Entity
from prooflead.search import routes, service
from prooflead.search.client import SearchClient
from prooflead.search.filters import ANYWHERE_FIELDS, MAX_ALL_PARTS, MAX_CLAUSES
from prooflead.search.sentence import Model
from prooflead.search.service import Snapshots, mask

kit = test_load.kit
index = test_index.index

URL = "/v1/search/person"


class Api:
    def __init__(self, app: FastAPI) -> None:
        self.app = app
        self.http = httpx2.AsyncClient(transport=httpx2.ASGITransport(app), base_url="http://core")

    async def call(self, method: str, path: str, body: Any = None, **who: Any) -> httpx2.Response:
        headers = {"authorization": f"Bearer {sign(claims(**who))}"}
        return await self.http.request(method, path, json=body, headers=headers)

    async def rows(self, body: dict[str, Any], path: str = URL, **who: Any) -> dict[str, Any]:
        answer = await self.call("POST", path, body, **who)
        assert answer.status_code == 200, answer.text
        result: dict[str, Any] = answer.json()
        return result

    async def faults(self, body: dict[str, Any], path: str = URL) -> list[str]:
        answer = await self.call("POST", path, body)
        assert answer.status_code == 422, answer.text
        return sorted(answer.json()["error"]["fields"])


@pytest.fixture
async def api(
    index: Index, database_urls: DatabaseUrls, make_settings: Callable[..., Settings]
) -> AsyncIterator[Api]:
    app = create_app(
        make_settings(
            database_url=database_urls.app,
            opensearch_url=search_url(),
            data_keys=f"1:{bytes(range(32)).hex()}",
            hash_key="0" * 64,
            app_url="https://app.example/",
        )
    )
    # The indexes of this test.
    app.state.search = index.client
    app.state.snapshots = Snapshots(index.client)
    found = Api(app)
    yield found
    await found.http.aclose()
    await app.state.database.dispose()


@pytest.fixture(autouse=True)
def fresh_snapshots(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(service, "SNAPSHOT_SECONDS", 0)
    yield


async def load(index: Index, *rows: dict[str, str], **options: Any) -> Any:
    batch = await index.kit.load(*rows, **options)
    await index.copy()
    await index.client.request("POST", f"/{index.client.prefix}*/_refresh")
    return batch


COLUMNS = ["full_name", "title", "company_name", "primary_email", "mobile_phone"]


async def test_a_member_finds_a_person(index: Index, api: Api) -> None:
    await load(index, ASHA, RAVI)
    found = await api.rows({"filters": {"all": [rule("city", "is", "kochi")]}, "columns": COLUMNS})
    assert (found["total"], found["exact"]) == (1, True)
    [row] = found["rows"]
    assert row["values"] == {
        "full_name": "Ravi Nair",
        "title": "CTO",
        "company_name": "Beta Ltd",
        "primary_email": "r•••@beta.example",
        "mobile_phone": "+91 •••",
    }
    for role in ("owner", "admin", "billing"):
        assert (await api.rows({}, role=role))["total"] == 2


async def test_no_answer_has_a_contact_value(index: Index, api: Api) -> None:
    await load(index, ASHA, RAVI)
    fields = (await api.call("GET", f"{URL}/fields")).json()
    columns = [field["key"] for field in fields if field["visible"]]
    text = ""
    for start in range(0, len(columns), 100):
        text += json.dumps(await api.rows({"columns": columns[start : start + 100]}))
    assert "Asha Rao" in text
    for value in ("asha.rao", "ravi@", "9812345678"):
        assert value not in text


def test_the_length_of_a_mask_is_always_the_same() -> None:
    assert mask("email", "a@acme.example") == mask("email", "anneliese.long@acme.example")
    assert mask("phone", "+919812345678") == mask("phone", "+911123456789012")
    assert mask("phone", "call me on 98123") == mask("email", "asha") == "•••"


async def test_companies(index: Index, api: Api) -> None:
    await load(index, ASHA, RAVI)
    found = await api.rows(
        {"columns": ["company_name"], "sort": [{"field": "company_name", "descending": True}]},
        "/v1/search/company",
    )
    names = [row["values"]["company_name"] for row in found["rows"]]
    assert names == ["Beta Ltd", "Acme Pvt Ltd"]
    # A company has no person fields.
    assert await api.faults({"columns": ["full_name"]}, "/v1/search/company") == ["columns.0"]


async def test_the_decision_makers_are_first(index: Index, api: Api) -> None:
    await load(index, ASHA, RAVI)
    found = await api.rows({"columns": ["full_name"]})
    assert [row["values"]["full_name"] for row in found["rows"]] == ["Ravi Nair", "Asha Rao"]


async def test_a_seniority_is_the_same_for_each_title(index: Index, api: Api) -> None:
    # "General Manager" is a director in India only.
    boss = ASHA | {"title": "General Manager", "primary_email": "x@acme.example"}
    await load(index, boss | {"full_name": "Indian Boss"})
    await load(
        index,
        boss | {"full_name": "American Boss", "country": "United States",
                "primary_email": "y@acme.example"},
    )  # fmt: skip
    found = await api.rows(
        {"filters": {"all": [rule("seniority", "is", "Director")]}, "columns": ["full_name"]}
    )
    assert [row["values"]["full_name"] for row in found["rows"]] == ["Indian Boss"]


async def test_faults_name_their_place(index: Index, api: Api) -> None:
    tree = {"all": [rule("city", "is", "x"), {"any": [rule("nope", "is", "x")]}]}
    assert await api.faults({"filters": tree}) == ["filters.all.1.any.0.field"]
    assert await api.faults({"columns": ["full_name", "nope"]}) == ["columns.1"]
    assert await api.faults({"sort": [{"field": "primary_email"}]}) == ["sort.0.field"]
    assert await api.faults({"size": 30}) == ["size"]
    assert await api.faults({"page": 101, "size": 100}) == ["page"]
    await api.rows({"page": 100, "size": 100})
    assert (await api.call("POST", "/v1/search/other", {})).status_code == 422


async def test_an_archived_field_is_not_a_filter(
    index: Index, api: Api, database_urls: DatabaseUrls
) -> None:
    await run_as(
        database_urls.superuser,
        "UPDATE core.field_defs SET status = 'archived', archived_at = now() WHERE key = 'city'",
    )
    assert await api.faults({"filters": {"all": [rule("city", "is", "Pune")]}}) == [
        "filters.all.0.field"
    ]


async def test_a_field_of_a_different_plan(
    index: Index, api: Api, database_urls: DatabaseUrls
) -> None:
    await run_as(
        database_urls.superuser,
        "UPDATE core.field_defs SET min_plan = 'starter' WHERE key = 'city'",
        "INSERT INTO core.account_settings (account_id, plan)"
        " VALUES ('low', 'free'), ('same', 'starter'), ('rich', 'growth')",
    )
    body = {"filters": {"all": [rule("city", "is", "Pune")]}, "columns": ["city"]}
    assert await api.faults(body) == ["columns.0", "filters.all.0.field"]
    fields = (await api.call("GET", f"{URL}/fields")).json()
    assert "city" not in {field["key"] for field in fields}
    assert (await api.call("POST", URL, body, acc="low")).status_code == 422
    # A higher plan has the fields of the lower plans.
    await api.rows(body, acc="same")
    await api.rows(body, acc="rich")
    # Staff can read the settings of all accounts, but only their own account counts.
    staff = {"staff": "support", "mfa": True}
    assert (await api.call("POST", URL, body, acc="low", **staff)).status_code == 422


async def test_pages_do_not_move(index: Index, api: Api) -> None:
    def person(number: int) -> dict[str, str]:
        return ASHA | {
            "full_name": f"Person {number:03}",
            "primary_email": f"p{number}@acme.example",
        }

    await load(index, *(person(number) for number in range(0, 120, 2)))
    body = {"columns": ["full_name"], "sort": [{"field": "full_name"}]}
    pages = [await api.rows(body)]
    await load(index, *(person(number) for number in range(1, 120, 2)))
    for page in (2, 3):
        pages.append(await api.rows(body | {"page": page, "cursor": pages[0]["cursor"]}))
    names = [row["values"]["full_name"] for page in pages for row in page["rows"]]
    assert names == [f"Person {number:03}" for number in range(0, 120, 2)]
    assert (await api.rows(body))["total"] == 120


async def test_a_removed_record_does_not_come_from_an_old_snapshot(index: Index, api: Api) -> None:
    await load(index, ASHA)
    batch = await load(index, RAVI)
    first = await api.rows({"columns": ["full_name"]})
    assert len(first["rows"]) == 2
    await index.kit.undo(batch)
    again = await api.rows({"columns": ["full_name"], "cursor": first["cursor"]})
    assert [row["values"]["full_name"] for row in again["rows"]] == ["Asha Rao"]


async def test_a_cursor_belongs_to_one_account(index: Index, api: Api) -> None:
    cursor = (await api.rows({}))["cursor"]
    await api.rows({"cursor": cursor})
    changed = cursor[:-1] + ("A" if cursor[-1] != "A" else "B")
    for body, who in (
        ({"cursor": changed}, {}),
        ({"cursor": "é"}, {}),
        ({"cursor": cursor}, {"acc": "b"}),
    ):
        answer = await api.call("POST", URL, body, **who)
        assert (answer.status_code, answer.json()["error"]["code"]) == (400, "invalid_cursor")
    answer = await api.call("POST", "/v1/search/company", {"cursor": cursor})
    assert answer.status_code == 400


async def test_an_old_snapshot_gives_a_clear_answer(index: Index, api: Api) -> None:
    cursor = (await api.rows({}))["cursor"]
    body = {"pit_id": [cursor.split(".", 2)[2]]}
    await index.client.request("DELETE", "/_search/point_in_time", body)
    answer = await api.call("POST", URL, {"cursor": cursor})
    assert (answer.status_code, answer.json()["error"]["code"]) == (410, "search_expired")


async def test_the_exact_total(index: Index, api: Api) -> None:
    await load(index, ASHA, RAVI)
    body = {"filters": {"all": [rule("country", "is", "India")]}}
    assert (await api.call("POST", f"{URL}/total", body)).json() == {"total": 2}


async def test_counts(index: Index, api: Api) -> None:
    people = [
        ASHA | {"full_name": f"P {n}", "primary_email": f"p{n}@acme.example", "city": city}
        for n, city in enumerate(["Pune", "Pune", "PUNE", "Mumbai", "Panaji"])
    ]
    await load(index, *people)
    chosen = {"all": [rule("city", "is", "Mumbai"), rule("country", "is", "India")]}
    body = {"filters": chosen, "fields": [{"field": "city"}, {"field": "company_name"}]}
    found = (await api.call("POST", f"{URL}/counts", body)).json()
    # The selected cities do not limit the list of cities, but they limit the other lists.
    assert [(item["value"], item["count"]) for item in found["city"]] == [
        ("Pune", 3), ("Mumbai", 1), ("Panaji", 1),
    ]  # fmt: skip
    assert [(item["value"], item["count"]) for item in found["company_name"]] == [
        ("Acme Pvt Ltd", 1)
    ]
    for text, wanted in (("P", 2), ("pu", 1), (".*", 0), ("p|m", 0)):
        body = {"fields": [{"field": "city", "starts_with": text}]}
        found = (await api.call("POST", f"{URL}/counts", body)).json()
        assert len(found["city"]) == wanted, text
    for key in ("primary_email", "nope", "created_date"):
        assert await api.faults({"fields": [{"field": key}]}, f"{URL}/counts") == ["fields.0.field"]


@pytest.mark.parametrize(
    ("word", "folded"),
    [("Łódź", "lodz"), ("Straße", "strasse"), ("Malmø", "malmo"), ("São Paulo", "sao paulo"),
     ("Æther", "aether"), ("चेन्नई", "चेन्नई"), ("சென்னை", "சென்னை"), ("Москва", "москва")],
)  # fmt: skip
async def test_a_word_folds_as_in_the_index(index: Index, word: str, folded: str) -> None:
    assert service._folded(word) == folded
    name = f"/{index.client.prefix}people/_analyze"
    answer = await index.client.request("POST", name, {"normalizer": "folded", "text": word})
    assert answer["tokens"][0]["token"] == folded


async def test_a_long_filter_is_one_time_in_the_request(
    index: Index, api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent = []
    client = api.app.state.search
    request = client.request

    async def look(method: str, path: str, body: Any = None) -> Any:
        sent.append(json.dumps(body))
        return await request(method, path, body)

    await load(index, ASHA, RAVI)
    monkeypatch.setattr(client, "request", look)
    keys = ("title", "company_name", "industry", "state")
    body = {
        "filters": {"all": [rule("city", "is", "Pune", "Rare Place")]},
        "fields": [{"field": key} for key in keys],
    }
    found = (await api.call("POST", f"{URL}/counts", body)).json()
    assert found.keys() == set(keys)
    assert [item["value"] for item in found["company_name"]] == ["Acme Pvt Ltd"]
    assert sum(one.count("rare place") + one.count("Rare Place") for one in sent) == 1


def test_a_large_count_is_round() -> None:
    assert [service._rounded(n) for n in (9_999, 10_000, 10_999, 1_234_567)] == [
        9_999, 10_000, 10_000, 1_200_000,
    ]  # fmt: skip


async def test_a_word_search_shows_the_field(index: Index, api: Api) -> None:
    await load(index, ASHA, RAVI)
    found = await api.rows({"filters": {"all": [rule("anywhere", "contains", "acme")]}})
    assert [row["matched"] for row in found["rows"]] == [["company_name"]]


async def test_opensearch_is_down(index: Index, api: Api) -> None:
    api.app.state.search = SearchClient(f"http://{CLOSED}")
    api.app.state.snapshots = Snapshots(api.app.state.search)
    for path in (URL, f"{URL}/total"):
        answer = await api.call("POST", path, {})
        assert (answer.status_code, answer.json()["error"]["code"]) == (503, "search_unavailable")
    await api.app.state.search.close()
    api.app.state.search = None
    assert (await api.call("POST", URL, {})).status_code == 503


async def test_a_fault_of_the_last_check_gives_no_rows(
    index: Index, api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    await load(index, ASHA)

    async def broken(*args: Any) -> Any:
        raise ConnectionError

    monkeypatch.setattr(check, "allowed", broken)
    answer = await api.call("POST", URL, {})
    assert answer.status_code == 500
    assert "rows" not in answer.text


async def test_who_can_search(api: Api) -> None:
    assert (await api.http.post(URL, json={})).status_code == 401
    answer = await api.call("POST", URL, {}, acc=None, role=None)
    assert answer.status_code == 403


async def test_the_log_has_no_search_text(
    index: Index, api: Api, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    await api.rows({"filters": {"all": [rule("full_name", "is", "Asha Rao")]}})
    [line] = [record for record in caplog.records if record.message == "search"]
    assert (vars(line)["filters"], vars(line)["found"]) == (1, 0)
    assert "Asha" not in caplog.text + str([vars(record) for record in caplog.records])


async def test_searches_share_a_snapshot(
    index: Index, api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service, "SNAPSHOT_SECONDS", 20)
    start = time.monotonic()
    found = await asyncio.gather(*(api.rows({}) for _ in range(5)))
    found.append(await api.rows({}))
    assert time.monotonic() - start < 20
    assert len({item["cursor"] for item in found}) == 1


async def test_a_sentence_gives_filters(index: Index, api: Api) -> None:
    await load(index, ASHA, RAVI)
    answer = await api.call("POST", f"{URL}/sentence", {"sentence": "CTOs in Kochi, purple"})
    found = answer.json()
    assert (answer.status_code, found["rest"], found["by"]) == (200, ["purple"], "rules")
    rows = await api.rows({"filters": found["filters"], "columns": ["full_name"]})
    assert [row["values"]["full_name"] for row in rows["rows"]] == ["Ravi Nair"]
    assert (await api.call("POST", f"{URL}/sentence", {"sentence": " "})).status_code == 422
    assert (await api.call("POST", f"{URL}/sentence", {"sentence": "x" * 501})).status_code == 422


async def test_the_rules_take_over_from_the_model(index: Index, api: Api) -> None:
    content = json.dumps({"filters": {"all": [rule("city", "is", "Agra")]}})
    replies = [
        httpx2.Response(500),
        httpx2.Response(200, json={"choices": [{"message": {"content": content}}]}),
    ]
    api.app.state.model_http = httpx2.AsyncClient(
        transport=httpx2.MockTransport(lambda _: replies.pop(0))
    )
    api.app.state.model = Model("https://model.example", "k", "n")
    seen = [
        (await api.call("POST", f"{URL}/sentence", {"sentence": "CTOs"})).json() for _ in range(2)
    ]
    await api.app.state.model_http.aclose()
    assert [item["by"] for item in seen] == ["rules", "model"]
    assert seen[1]["filters"]["all"][0]["values"] == ["Agra"]


async def test_a_search_needs_one_connection(
    index: Index, api: Api, database_urls: DatabaseUrls
) -> None:
    await load(index, ASHA, RAVI)
    first = api.app.state.database
    api.app.state.database = Database(
        database_urls.app, pool_size=1, max_overflow=0, pool_timeout=0.5
    )
    try:
        assert (await api.rows({}))["total"] == 2
        body = {"fields": [{"field": "city"}]}
        assert (await api.call("POST", f"{URL}/counts", body)).status_code == 200
    finally:
        await api.app.state.database.dispose()
        api.app.state.database = first


async def test_an_extension_is_a_contact_value(index: Index, api: Api) -> None:
    await index.kit.load(ASHA, RAVI)
    await test_index._add_extension(index)
    await load(index)
    key = "mobile_phone_extension"
    found = await api.rows(
        {"filters": {"all": [rule(key, "known")]}, "columns": ["full_name", key]}
    )
    assert [row["values"] for row in found["rows"]] == [{"full_name": "Ravi Nair", key: "•••"}]
    for op in ("is", "starts_with", "contains"):
        assert await api.faults({"filters": {"all": [rule(key, op, "7788")]}}) == [
            "filters.all.0.op"
        ]
    assert await api.faults({"sort": [{"field": key}]}) == ["sort.0.field"]
    assert await api.faults({"fields": [{"field": key}]}, f"{URL}/counts") == ["fields.0.field"]
    fields = {item["key"]: item for item in (await api.call("GET", f"{URL}/fields")).json()}
    assert (fields[key]["operators"], fields[key]["sortable"]) == (["known", "unknown"], False)


async def test_a_field_that_is_not_visible_has_no_counts(
    index: Index, api: Api, database_urls: DatabaseUrls
) -> None:
    await run_as(
        database_urls.superuser,
        "UPDATE core.field_defs SET visible = false WHERE key = 'city'",
    )
    assert await api.faults({"fields": [{"field": "city"}]}, f"{URL}/counts") == ["fields.0.field"]


async def test_an_old_cursor_does_not_remove_the_shared_snapshot(
    index: Index, api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service, "SNAPSHOT_SECONDS", 0)
    old = (await api.rows({}))["cursor"]
    body = {"pit_id": [old.split(".", 2)[2]]}
    monkeypatch.setattr(service, "SNAPSHOT_SECONDS", 20)
    api.app.state.snapshots.forget(Entity.person, old.split(".", 2)[2])
    shared = (await api.rows({}))["cursor"]
    assert shared != old
    await index.client.request("DELETE", "/_search/point_in_time", body)
    assert (await api.call("POST", URL, {"cursor": old})).status_code == 410
    assert (await api.rows({}))["cursor"] == shared


async def test_a_cursor_has_a_maximum_age(
    index: Index, api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    cursor = (await api.rows({}))["cursor"]
    # A later page does not make the cursor younger.
    assert (await api.rows({"cursor": cursor, "page": 2}))["cursor"] == cursor
    monkeypatch.setattr(service, "CURSOR_SECONDS", -1)
    answer = await api.call("POST", URL, {"cursor": cursor})
    assert (answer.status_code, answer.json()["error"]["code"]) == (410, "search_expired")


async def test_a_first_page_does_not_need_the_old_index(
    index: Index, api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service, "SNAPSHOT_SECONDS", 20)
    cursor = (await api.rows({}))["cursor"]
    body = {"pit_id": [cursor.split(".", 2)[2]]}
    await index.client.request("DELETE", "/_search/point_in_time", body)
    assert (await api.rows({}))["cursor"] != cursor


async def test_the_largest_word_filter_works(index: Index, api: Api) -> None:
    await load(index, ASHA)
    words = [f"w{number}" for number in range(100)]
    fields = (await api.call("GET", f"{URL}/fields")).json()
    places = len({item["key"] for item in fields} & set(ANYWHERE_FIELDS))
    most = MAX_CLAUSES // places
    for tree in (
        {"all": [rule("anywhere", "contains", " ".join(words[:most]))]},
        {"all": [rule("anywhere", "contains", *words[:most])]},
        {"all": [rule("title", "contains", " ".join(words)) for _ in range(MAX_CLAUSES // 100)]},
        {"all": [rule("title", "phrase", *words[:50]) for _ in range(MAX_ALL_PARTS // 50)]},
    ):
        await api.rows({"filters": tree})
    too_many = {"all": [rule("anywhere", "contains", *words)]}
    assert await api.faults({"filters": too_many}) == ["filters"]


async def test_a_search_has_a_time_limit(
    index: Index, api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def hang(*args: Any) -> Any:
        await asyncio.sleep(30)

    monkeypatch.setattr(routes, "SEARCH_SECONDS", 0.3)
    monkeypatch.setattr(index.client, "request", hang)
    start = time.monotonic()
    answers = await asyncio.gather(*(api.call("POST", URL, {}) for _ in range(3)))
    assert [answer.status_code for answer in answers] == [503] * 3
    assert time.monotonic() - start < 5
    monkeypatch.undo()


# The IDs for an export


async def test_the_fields_say_what_the_plan_can_export(index: Index, api: Api) -> None:
    """The free plan shows that a phone number exists, and it cannot get the number."""
    await load(index, ASHA)
    fields = (await api.call("GET", f"{URL}/fields")).json()
    assert {item["type"] for item in fields if not item["can_reveal"]} >= {"phone"}
    everything = {item["key"] for item in fields if item["visible"]}
    good = {item["key"] for item in fields if item["can_export"]}
    assert {"full_name", "primary_email"} <= good < everything
    body = {"entity": "person", "filters": {"all": []}, "count": 1}
    for number, key in enumerate(sorted(everything)):
        price = await api.call("POST", "/v1/exports/price", body | {"columns": [key]})
        assert (price.status_code == 200) == (key in good), (number, key, price.text)


async def test_an_export_takes_the_first_results(
    index: Index, api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service, "_IDS_AT_ONCE", 2)
    names = [f"Person {number}" for number in range(7)]
    await load(
        index,
        *(
            ASHA | {"full_name": name, "primary_email": f"p{n}@acme.example", "city": "Pune"}
            for n, name in enumerate(names)
        ),
        ASHA | {"full_name": "Other", "primary_email": "other@acme.example", "city": "Kochi"},
    )
    await run_as(
        index.kit.urls.superuser,
        "INSERT INTO core.billing_accounts (account_id, country) VALUES ('a', 'US')",
    )
    body = {
        "entity": "person",
        "filters": {"all": [rule("city", "is", "Pune")]},
        "sort": [{"field": "full_name", "descending": True}],
        "count": 5,
        "columns": ["full_name", "primary_email"],
    }
    price = await api.call("POST", "/v1/exports/price", body)
    assert price.json() == {"records": 5, "max_credits": 5, "available": 25}
    order = body | {"format": "csv", "key": "export-key-1", "max_credits": 5}
    made = await api.call("POST", "/v1/exports", order)
    assert (made.status_code, made.json()["total"]) == (201, 5), made.text
    rows = await index.kit.all(
        "SELECT p.full_name FROM core.export_rows r JOIN core.people p ON p.id = r.record_id"
        " ORDER BY r.position"
    )
    assert [row["full_name"] for row in rows] == names[:1:-1]

    # More than the search has.
    price = await api.call("POST", "/v1/exports/price", body | {"count": 100})
    assert price.json()["records"] == 7
    nobody = {"filters": {"all": [rule("city", "is", "Nowhere")]}}
    empty = await api.call("POST", "/v1/exports/price", body | nobody)
    assert (empty.status_code, empty.json()["error"]["code"]) == (422, "no_records")
    wrong = {"filters": {"all": [rule("nothing", "is", "x")]}}
    assert (await api.call("POST", "/v1/exports/price", body | wrong)).status_code == 422
